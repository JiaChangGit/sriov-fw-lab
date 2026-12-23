"""Check, from outside the guest, that two VFs still in use were really taken back."""
import re
from validate_t06 import buffers

FENCED, CONFIG_VALID = 1, 16
PHASES = ["started", "after_polite", "while_waiting", "after_forced", "after_next_owners"]


def validate_take_back(cases, events, device, kernel):
    def need(condition, reason):
        if not condition:
            raise RuntimeError("Take-back validation: " + reason)
    order = {id(row): index for index, row in enumerate(events)}
    at = lambda row: order[id(row)]
    rows = lambda name, **want: [r for r in events if r.get("event") == name and
                                 all(r.get(k) == v for k, v in want.items())]

    case = cases.get("TAKE_BACK", {})
    need(case.get("status") == "PASS" and case.get("taken_back") == 2 and case.get("all_free") is True, "case result")
    need(not re.search(r"TOY_CORE event=vf_transition vf=\d+ value=6\b|TOY_DMA_ERROR|TOY_FAULT", device), "no fault or FAILED state")

    peers = rows("M3_PEER_VERIFIED")
    need([p.get("vf") for p in peers] == [0, 1, 2, 0, 2], "three owners, then a new owner for each VF taken back")
    pids = [p.get("pid") for p in peers]
    need(len(set(pids)) == 5 and all(type(p) is int and p > 0 for p in pids), "five different processes")
    a, b, c, next_a, next_c = pids
    clears = rows("TAKE_BACK_CLEAR")
    need([r.get("pid") for r in clears] == pids and
         all(r.get("cause") == "open" and r.get("zero_registers") == 16 and r.get("flags", 0) & FENCED and
             not r["flags"] & CONFIG_VALID for r in clears), "every owner starts with an empty queue setup")
    epoch = {r["pid"]: r["epoch"] for r in clears}

    starts, dones = rows("TAKE_BACK_START"), rows("TAKE_BACK_DONE")
    need([r.get("vf") for r in starts] == [r.get("vf") for r in dones] == [0, 2] and
         all(r.get("registered") == 1 for r in starts) and all(r.get("registered") == 0 for r in dones), "two unbinds, both finished")
    need([r.get("signal") for r in dones] == [0, 15], "first unbind returns normally, second ends on its pending signal")
    need(at(starts[0]) < at(dones[0]) < at(starts[1]) < at(dones[1]), "one take-back at a time")

    # 一、登記過通知的人收得到，而且是在收回開始之後、完成之前。
    asked = rows("TAKE_BACK_REQUEST")
    need(len(asked) == 1 and asked[0].get("pid") == a and asked[0].get("count", 0) >= 1 and
         at(starts[0]) < at(asked[0]) < at(dones[0]), "only the registered owner is asked, while the unbind waits")
    unmaps, exits = rows("OWNER_UNMAP", pid=a), rows("OWNER_EXIT", pid=a)
    fence_a = rows("M3_CONTROL", vf=0, command=5)[:1]
    need(len(unmaps) == 3 and len(exits) == len(fence_a) == 1 and
         all(exits[0].get(k) == 0 for k in ("fds", "maps", "eventfds", "buffers")) and
         at(asked[0]) < at(fence_a[0]) < at(unmaps[0]) < at(exits[0]) < at(dones[0]), "ask, fence, unmap, close, then the unbind returns")

    closed = rows("TAKE_BACK_CLOSED")
    need(len(closed) == 1 and closed[0].get("pid") == a and closed[0].get("container_detached_by") in ("kernel", "owner"),
         "container detached once, by whoever came first")

    # 二、沒登記的人不知道有人在等：等的人先可被訊號叫醒，送過訊號後反而叫不醒，工作仍然繼續。
    waiting = rows("TAKE_BACK_WAITING")
    need([r.get("phase") for r in waiting] == ["ignored", "signalled"] and all(r.get("vf") == 2 for r in waiting) and
         [r.get("process_state") for r in waiting] == ["S", "D"] and all(r.get("registered") == 0 for r in waiting) and
         waiting[0].get("pid") == waiting[1].get("pid") not in pids, "unbind still blocked, before and after the signal")
    need(waiting[0]["at_ms"] - starts[1]["at_ms"] >= 3000 and waiting[1]["at_ms"] - waiting[0]["at_ms"] >= 2000, "real waiting time")
    stubborn = rows("TAKE_BACK_PROGRESS", pid=c)
    need(len(stubborn) == 3 and at(stubborn[0]) < at(starts[1]) < at(waiting[0]) < at(stubborn[1]) < at(waiting[1]) < at(stubborn[2]) and
         0 < stubborn[0]["completed"] < stubborn[1]["completed"] < stubborn[2]["completed"], "the owner keeps finishing I/O while the unbind waits")
    kills, fence_c = rows("TAKE_BACK_KILL"), rows("M3_CONTROL", vf=2, command=5)[:1]
    need(len(kills) == len(fence_c) == 1 and kills[0].get("pid") == c and
         at(stubborn[2]) < at(fence_c[0]) < at(kills[0]) < at(dones[1]) and fence_c[0].get("errno") == 0 and
         fence_c[0].get("flags", 0) & FENCED and fence_c[0].get("outstanding") == 0, "gate closed before the process is ended")
    need(not rows("OWNER_EXIT", pid=c) and not rows("OWNER_UNMAP", pid=c), "the ended process never cleaned up by itself")

    # 三、收回當下沒有重置，靠的是門關著；下一個人打開時才重置，拿到更新的世代。
    for done, old, new in ((dones[0], a, next_a), (dones[1], c, next_c)):
        need(done.get("flags", 0) & FENCED and done.get("outstanding") == 0 and
             epoch[old] < done.get("epoch", 0) < epoch[new], "fenced after take-back, newer generation for the next owner")
        work = rows("OWNER_WORKLOAD", pid=new)
        need(len(work) == 1 and work[0].get("completed") == work[0].get("sq_tail") == work[0].get("cq_head") == 4096 and
             work[0].get("payload_crc") == buffers(4096, 4096, 1, 0 if new == next_a else 98)[2], "next owner's data is correct")
        need(len(rows("OWNER_EXIT", pid=new)) == 1, "next owner closes cleanly")
    flrs = [(int(v), int(e), int(s)) for v, e, s in re.findall(r"TOY_FLR vf=(\d+) epoch=(\d+) status=(\d+)", device)]
    by_vf = {vf: [e for v, e, s in flrs if v == vf] for vf in range(8)}
    need(all(s == 0 for v, e, s in flrs) and [len(by_vf[vf]) for vf in range(8)] == [3, 2, 3, 0, 0, 0, 0, 0], "reset count per VF")
    for vf, old, new in ((0, a, next_a), (2, c, next_c)):
        need(by_vf[vf][:2] == [epoch[old], epoch[new]] and by_vf[vf][2] > epoch[new],
             "no reset between the take-back and the next open")

    need(all(r.get("epoch") == epoch.get(r.get("pid")) and r.get("state") == 2 and r.get("flags") == 28
             for r in rows("TAKE_BACK_HEALTHY_CHECK")), "every running owner stays in its own generation")
    healthy, progress = rows("TAKE_BACK_HEALTHY_CHECK", pid=b), rows("TAKE_BACK_PROGRESS", pid=b)
    need([r.get("phase") for r in healthy] == PHASES and len(progress) == len(PHASES) and
         all(p.get("epoch") == h.get("epoch") == epoch[b] and h.get("state") == 2 and h.get("flags") == p.get("flags") == 28
             for p, h in zip(progress, healthy)) and
         all(x["completed"] < y["completed"] for x, y in zip(progress, progress[1:])), "the other VF keeps working in the same generation")
    need(at(healthy[1]) > at(dones[0]) and at(waiting[1]) < at(healthy[2]) < at(kills[0]) and at(healthy[3]) > at(dones[1]), "healthy checks span both take-backs")

    dma = {(int(v), int(e)) for v, e in re.findall(r"TOY_DMA_OK vf=(\d+) rid=[0-9a-f]+ role=\w+ addr=[0-9a-f]+ length=\d+ write=\d+ epoch=(\d+)", device)}
    need(dma == {(p["vf"], epoch[p["pid"]]) for p in peers}, "memory was only reached in the five owners' generations")

    silent = re.findall(r"vfio-pci (\S+): No device request channel registered, blocked until released by user", kernel)
    blocked = re.findall(r'(\S+): Device is currently in use, task "(\S+)" \((\d+)\) blocked until device is released', kernel)
    need(silent == ["0000:01:00.3"], "kernel reports exactly the owner that never registered")
    need(blocked == [("0000:01:00.3", "labd", str(waiting[0]["pid"]))], "kernel reports the waiting process after its signal")

    final = rows("TAKE_BACK_FINAL")
    need(len(final) == 8 and {r.get("vf") for r in final} == set(range(8)) and
         all(r.get("flags") == 1 and all(r.get(k) == 0 for k in ("state", "reserve", "outstanding", "lease")) for r in final), "all slots free")
    return {"status": "PASS", "scope": "take_back_in_use_vf",
            "polite_ms": dones[0]["at_ms"] - starts[0]["at_ms"],
            "ignored_ms": kills[0]["at_ms"] - starts[1]["at_ms"],
            "after_kill_ms": dones[1]["at_ms"] - kills[0]["at_ms"],
            "ignored_completions": stubborn[2]["completed"] - stubborn[0]["completed"],
            "config_kept_until_next_open": [bool(d["flags"] & CONFIG_VALID) for d in dones],
            "container_detached_by": closed[0]["container_detached_by"],
            "evidence": {"take-back.json": starts + asked + closed + waiting + kills + dones + clears + final}}
