"""Change one thing in a real run's record; the checker must refuse it."""
import copy
import gzip
import json
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
from validate_take_back import validate_take_back

REAL = json.loads(gzip.decompress((Path(__file__).parent / "fixtures/take_back.json.gz").read_bytes()))


class TakeBack(unittest.TestCase):
    def check(self, data):
        return validate_take_back(data["cases"], data["events"], data["device"], data["kernel"])

    def refuse(self, change):
        data = copy.deepcopy(REAL)
        change(data)
        self.assertNotEqual(data, REAL, "the change did nothing")
        with self.assertRaises(RuntimeError):
            self.check(data)

    @staticmethod
    def row(data, event, index=0):
        return [r for r in data["events"] if r.get("event") == event][index]

    def test_real_run(self):
        self.assertEqual(self.check(copy.deepcopy(REAL))["status"], "PASS")

    def test_changed_value(self):
        for event, index, field, value in (
                ("TAKE_BACK_CLEAR", 3, "zero_registers", 15),   # 下一個人看到舊設定
                ("TAKE_BACK_CLEAR", 4, "epoch", 5),             # 世代沒有前進
                ("TAKE_BACK_START", 0, "registered", 0),
                ("TAKE_BACK_CLOSED", 0, "container_detached_by", "nobody"),
                ("TAKE_BACK_DONE", 1, "signal", 0),
                ("TAKE_BACK_DONE", 1, "flags", 28),             # 收回時門沒有關
                ("TAKE_BACK_DONE", 0, "outstanding", 1),
                ("TAKE_BACK_WAITING", 0, "process_state", "D"),
                ("TAKE_BACK_WAITING", 1, "process_state", "S"),
                ("TAKE_BACK_WAITING", 1, "registered", 1),
                ("TAKE_BACK_WAITING", 0, "at_ms", 0),           # 沒有真的等
                ("TAKE_BACK_HEALTHY_CHECK", 4, "epoch", 9),
                ("TAKE_BACK_FINAL", 2, "lease", 1),
                ("M3_CASE", 0, "event", "gone")):
            with self.subTest(event=event, field=field):
                if event == "M3_CASE":
                    self.refuse(lambda d: d["cases"].clear())
                else:
                    self.refuse(lambda d: self.row(d, event, index).update({field: value}))

    def test_stubborn_owner_must_keep_working(self):
        def stop(data):
            pid = self.row(data, "M3_PEER_VERIFIED", 2)["pid"]
            mine = [r for r in data["events"] if r.get("event") == "TAKE_BACK_PROGRESS" and r["pid"] == pid]
            mine[2]["completed"] = mine[1]["completed"]
        self.refuse(stop)

    def test_wrong_data_for_the_next_owner(self):
        def corrupt(data):
            pid = self.row(data, "M3_PEER_VERIFIED", 4)["pid"]
            next(r for r in data["events"] if r.get("event") == "OWNER_WORKLOAD" and r["pid"] == pid)["payload_crc"] ^= 1
        self.refuse(corrupt)

    def test_order(self):
        def move(data, event, before):
            row = self.row(data, event)
            data["events"].remove(row)
            data["events"].insert(data["events"].index(self.row(data, before)), row)
        self.refuse(lambda d: move(d, "TAKE_BACK_REQUEST", "TAKE_BACK_START"))   # 還沒收回就先走
        self.refuse(lambda d: move(d, "TAKE_BACK_KILL", "TAKE_BACK_WAITING"))    # 先結束程式才關門

    def test_device_and_kernel_records(self):
        first, second = [line for line in REAL["device"].splitlines() if line.startswith("TOY_FLR vf=2")][:2]
        for name, change in {
                "a reset at the take-back itself": lambda d: d.update(device=d["device"].replace(second, first + "\n" + second)),
                "a missing reset at the next open": lambda d: d.update(device=d["device"].replace(second, "")),
                "work from the old owner after the gate closed": lambda d: d.update(device=d["device"] +
                    "\nTOY_DMA_OK vf=2 rid=0103 role=cq addr=200000 length=32 write=1 epoch=5\n"),
                "no message about the silent owner": lambda d: d.update(kernel=d["kernel"].replace("No device request channel", "")),
                "the polite owner was not registered either": lambda d: d.update(kernel=d["kernel"] +
                    "\nvfio-pci 0000:01:00.1: No device request channel registered, blocked until released by user"),
                "no message after the signal": lambda d: d.update(kernel=d["kernel"].replace("is currently in use", ""))}.items():
            with self.subTest(name):
                self.refuse(change)


if __name__ == "__main__":
    unittest.main()
