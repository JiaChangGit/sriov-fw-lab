# SR-IOV Controller Firmware & Platform Lab

One PCIe device can appear as several devices, so that several programs or virtual machines each get their own. That feature is called SR-IOV.
This lab builds such a device in QEMU, writes the Linux driver for it, and gives four programs one virtual device each.
It then checks the hard part: one program must not reach another's memory, and work left over from before a reset must not touch anything new.
No SR-IOV hardware is needed. This README explains the idea for newcomers in Traditional Chinese; the [key-points report](docs/key-points.md) is the short technical version.

---

一個裝置分給好幾個人用，要怎麼保證**誰都碰不到別人的資料**？其中一個人的部分重新啟動時，又怎麼不影響其他人？這個專案用 QEMU（以軟體模擬一台電腦的工具）做出一個這樣的裝置，寫好它的 Linux 驅動程式，再故意讓它出錯來檢查。不需要特別的硬體。

想直接看設計決定和驗證結果，讀[重點報告](docs/key-points.md)。

## 先想像一間分租的倉庫

一間倉庫隔成幾個隔間，每個租戶一間。搬貨的工人進出時，門禁會看他是哪一間叫來的，只讓他進那一間。管理員負責分配隔間和收回隔間，但不碰貨物。

```mermaid
flowchart TB
    P["① PF（管理員）<br/>分配隔間、收回隔間"] --> A["② VF A<br/>租戶 A 的入口"]
    P --> B["② VF B<br/>租戶 B 的入口"]
    A --> I["③ IOMMU（門禁）<br/>看是誰，只放行自己的範圍"]
    B --> I
    I --> MA["④ A 的記憶體"]
    I --> MB["④ B 的記憶體"]
```

1. 真正的裝置有一個管理用的入口，叫 PF。它決定要開幾個隔間、每間分到多少資源。
2. 每個租戶拿到一個 VF，看起來就像自己專用的一個裝置。
3. 裝置會自己去讀寫記憶體，不經過處理器。每次讀寫都要先過 IOMMU 這道門禁。
4. 門禁按照「是哪個 VF 來的」決定能碰哪些記憶體。兩個租戶用同一個位址，也會走到各自的地方。

最麻煩的是換租戶的時候：**前一位叫的搬家工人可能還在路上**。隔間收回、重新出租之後他才到，不能讓他把東西搬進新租戶的隔間。所以每次重新啟動都要換一個新的編號，拿舊編號來的一律擋下。

## 自己跑一次

需要 Ubuntu 26.04（WSL2 也可以）和 16 GB 記憶體的電腦。分成輕的和重的兩段，建議先做輕的。

**輕的：只跑裝置裡的管理邏輯，不開虛擬機。** 先下載，再安裝套件（約一分鐘，會問你的密碼；裝了哪些寫在 [`tools/install_deps.py`](tools/install_deps.py) 開頭）：

```sh
git clone https://github.com/JiaChangGit/sriov-fw-lab.git
cd sriov-fw-lab
sudo python3 tools/install_deps.py
```

裝好之後執行：

```sh
make env-check
make build-core
./build/core/native/unit
```

`make env-check` 應該印出 `"status": "PASS"`，不是的話 `blockers` 會寫缺什麼。最後一行跑單元測試，結尾是 `CORE_UNIT_RESULT=PASS`。在作者的電腦上三個加起來不到 10 秒。

**重的：建出整台機器，在裡面真的分配裝置。** 要下載並編譯 QEMU、兩份 Linux 和開機韌體，至少留 60 GiB 磁碟空間。在作者的電腦上，下載約 10 分鐘，建置加上全部測試約 50 分鐘；較慢的電腦請多留時間。命令和每一步的成功條件在下面的「建置」。

## 最容易弄錯的三件事

**分成很多個，不等於已經隔開。** SR-IOV 只給每個 VF 自己的身分。能不能碰到別人的記憶體，要看門禁有沒有設對。

**叫停不等於已經停下。** 裝置手上可能還有做到一半的工作。要先關門、確認門真的關了、再清掉剩下的工作，最後才能收回記憶體。

**通知不等於完成。** 裝置會發中斷說「有新進度」，但好幾次可能合併成一次。真正完成了哪些，要去看完成紀錄。

## 名詞

| 名詞 | 白話 |
|---|---|
| PCIe | 電腦裡連接顯示卡、網卡、硬碟的介面 |
| SR-IOV | 讓一個 PCIe 裝置分身成好幾個的功能 |
| PF、VF | 管理用的本尊、分給別人用的分身 |
| DMA | 裝置自己讀寫記憶體，不用處理器一筆一筆搬 |
| IOMMU | 檢查裝置讀寫哪裡的門禁，也負責轉換位址 |
| VFIO | Linux 讓一般程式直接使用裝置的介面 |
| 佇列（queue） | 排隊的地方：一條放要求，一條放完成紀錄 |
| reset | 把裝置或其中一個 VF 恢復到初始狀態 |

更完整的列表在[閱讀路線的速查表](docs/LEARNING_PATH_ZH.md#1-前置知識與補讀位置)。

## 接著讀什麼

**[從這裡開始：閱讀路線與實作練習](docs/LEARNING_PATH_ZH.md)**，或依目的挑一章：

| 閱讀目的 | 章節 |
|---|---|
| 取得來源、安裝套件、逐階段建置與判斷結果 | [從零建置](docs/BUILD_TUTORIAL_ZH.md) |
| 理解 compiler/linker、Kbuild、initramfs、TCG 與 VFIO | [工具與技術深入](docs/TOOLS_DEEP_DIVE_ZH.md) |
| 分析所有權、資料流、控制流與狀態轉移 | [系統分析](docs/SYSTEM_ANALYSIS_ZH.md) · [系統指南](docs/SYSTEM_GUIDE_ZH.md) |
| 閱讀 probe、UAPI、IRQ、鎖及資源回收 | [Kernel 導讀](docs/KERNEL_WALKTHROUGH_ZH.md) |
| 沿一筆請求逐函式追蹤、檢查錯誤分支與 reset | [程式追蹤](docs/TRACE_CODE_ZH.md) |
| 手算 ring、執行 GDB 練習並核對狀態 | [追蹤練習與圖解](docs/TRACE_PRACTICE_ZH.md) |
| 依症狀定位、建立可反證假說、修正與回歸 | [除錯方法](docs/DEBUGGING_ZH.md) · [真實 BUG 紀錄](docs/BUG_LOG.md) |
| 裝置還有人在用，怎麼把它收回來 | [收回使用中的 VF](docs/TAKE_BACK_ZH.md) |
| 執行展示、查驗要求與實測限制 | [DEMO](docs/DEMO_ZH.md) · [驗證紀錄](docs/VALIDATION.md) |

[離線完整教材](docs/handbook.html)請下載後用瀏覽器開啟；GitHub 檔案頁面會顯示 HTML 原始碼。
離線版本包含預先產生的 SVG，不需連線載入圖表套件。圖表維護見 [DIAGRAMS](docs/DIAGRAMS.md)。

以下是要建出整台機器、或要查驗證紀錄時才需要的資料。

專案範圍是 **M0–M3／T01–T10**：portable C core、QEMU 裝置、Linux PF driver、VFIO tenant、
UEFI handoff，以及隔離與 reset 測試。使用 TCG，不需要實體 SR-IOV 卡。
2026-11-05 曾從空 build 完成一輪驗證；受測輸入與限制見驗證紀錄。驗收要求見 [REQUIREMENTS](docs/REQUIREMENTS.md)，
受測版本、建置方式與本機紀錄索引見 [VALIDATION](docs/VALIDATION.md)。

## 建置

先在 PowerShell 執行 `wsl -d Ubuntu-26.04`；首次套件安裝見 [教學](docs/BUILD_TUTORIAL_ZH.md)。
之後在 WSL：

```sh
cd /path/to/sriov-fw-lab  # 含 Makefile 的專案根目錄
make env-check
make fetch-sources
make verify-project JOBS=2
make build-handbook
```

完整入口會串行建立 core、QEMU、stress/KASAN kernels、initramfs、EDK2，再執行 M0–M3 與 validators。
固定使用 TCG，檢查 `artifacts/project-latest.json` 及其指向結果，不能只 grep PASS。
已有完整 build 後，`make verify-m3` 可重跑整合回歸。

## 執行範例

完成完整驗收後：

```sh
make demo         # M1：四 VF、獨立 VFIO domains、100 次 enable/disable
make demo-reset   # T07：outstanding work reset、健康 VF 進度
make take-back    # 收回還在使用的 VF，約 25 秒
```

Demo 不取代完整驗收。從「誰擁有資源、誰可以 DMA、舊工作如何失效」介紹，
再沿 tenant → SQ → VF requester → IOMMU → payload → CQ → eventfd trace。

Portable C core 管理 VF 的 FSM、ledger 與 mailbox 協定；PF driver 另管理 host 交易及 lease 狀態。
Guest 真正使用 Linux PCI、VFIO TYPE1、IOMMU、MSI-X/eventfd；PCIe device 由 QEMU 模擬。
T05 strict WRITE-only 需要明列的 toy-only guest kernel patch，不是 stock Linux 保證。
不包含實體 passthrough、硬體效能、刷寫或 secure update；測試通過不等於證明零 BUG。

`downloads/` 保存 pinned sources；`build/` 保存產物；`artifacts/` 保存原始結果。
PF driver 只載入 L2 guest；JOBS=2，一次一個大型 build／guest。
`make clean-build` 保留 sources 與測試紀錄。

[繁體中文摘要](docs/README_ZH.md) · [English summary](docs/README_EN.md)

## 公開版本與授權

公開原始碼包附有 [驗證摘要](docs/verification-summary.json)，包含受測來源的 SHA256。
原始 logs、主機環境資訊與編譯產物留在本機，不在公開包內；文件中的 artifacts 路徑用於重跑後查找結果。
摘要保留當次結果與增量建置限制，不取代自行執行驗收。

本專案自有內容採 **GPL-2.0-only**；[授權範圍](LICENSING.md) 與
[第三方聲明](THIRD_PARTY_NOTICES.md) 說明上游補丁及引用片段的例外。
