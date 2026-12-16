---
name: antigravity-call
description: 讓 Claude Code、Codex 這類 agent 用使用者自己的 Antigravity（Google 的 agy 指令列版，以使用者的 Google 帳號登入，用 Antigravity 方案的額度、不用 API 金鑰）執行任務：確認安裝與登入、非互動交辦一件事、讀回結果；附「聽寫會議錄音」的做法，讓 Antigravity 的 Gemini 模型直接聽音檔、寫出有時間和發言者的逐字結果，交給 meeting-transcript 匯入。使用者說「叫 Antigravity 做」「用我的 Antigravity」「交給 agy」「用 Gemini 聽這段錄音」「不用金鑰轉逐字稿」時使用；meeting-transcript 要轉錄、而使用者沒有 ElevenLabs／Gemini 金鑰但有 Antigravity 時也用。你自己就是 Antigravity 時不要用（自己做就好）。
---

# antigravity-call：讓其他 agent 呼叫使用者自己的 Antigravity

用 Google Antigravity 的指令列版 `agy`，以使用者的 Google 帳號登入（跟 Antigravity 桌面版共用登入），在這台電腦上交辦工作。花的是使用者 Antigravity 方案的額度，不用 API 金鑰。結果由你讀回、檢查後再用。

下面的 `$AC` 代表 `python3 <這個 skill 的資料夾>/scripts/agy_call.py`（Windows 用 `python`，並先設 `PYTHONUTF8=1`）。

**你自己就是 Antigravity 時不要用這個 skill**：直接自己做（例如自己聽音檔），不要再叫一個 agy。

## 1. 確認環境

跑 `$AC check`。

- `agy` 找不到：告訴使用者要裝 Antigravity CLI（官方安裝腳本，Windows 是 `irm https://antigravity.google/cli/install.ps1 | iex`，Mac／Linux 照官方安裝頁 https://antigravity.google/docs/install），安裝程式約 300 MB，裝在 `%LOCALAPPDATA%\agy\bin`（Windows）。下載和執行前先徵求使用者同意；空間不夠時先跟使用者說，不要自己刪東西。
- `signed_in` 是 `false`：請使用者自己在終端機跑 `agy login`（會開瀏覽器用 Google 帳號登入），或先登入 Antigravity 桌面版（共用登入）。不要替使用者輸入帳號密碼。
- `models` 列出能用的模型；聽音檔預設用 `gemini-4-neon-high`（實測過）。

## 2. 交辦一件事

```
$AC ask "<提示>" [--cwd <工作資料夾>] [--model <模型>] [--timeout 10m] [--continue <conversation_id>]
```

- 提示很長或有特殊字元時，寫成 UTF-8 檔案，用 `@檔案路徑` 傳。
- `--cwd` 是 Antigravity 工作的資料夾，它只該讀寫這裡；用 scratchpad 或專案裡的專用資料夾，不要用使用者的整個家目錄。
- 回傳 `status`（`SUCCESS` 才算成功）、`response`、`conversation_id`（接續同一段對話用 `--continue`）、用量。
- 這些對話會出現在 Antigravity 桌面版的對話列表裡，使用者可以點進去看過程。
- 不要用 `--dangerously-skip-permissions`。被 Antigravity 的沙箱擋下時，把 `stderr_tail` 的說明轉告使用者，由使用者決定。

## 3. 聽寫會議錄音（給 meeting-transcript）

```
$AC listen <音檔> --out <會議庫>/imports/<日期>_<標題> [--model gemini-4-neon-high] [--part-minutes 5]
```

- Antigravity 會一次聽完整場（同一個人整場用同一個代號），每 5 分鐘寫一個 `partNN.json`；程式檢查每個檔案（JSON 對不對、時間是不是落在那個時段），缺的或有問題的會在同一段對話裡請它重寫（最多 2 次），最後合併成 `words.json`（meeting-transcript 的匯入格式）。
- 中途斷掉可以再跑同一個指令：已經好的檔案會留著，只補缺的。
- 回報 `ok`、段數、發言者代號、涵蓋時間、結尾差幾秒、時間有沒有往回跳、還缺的檔案、花了幾分鐘、Antigravity 自己說沒把握的地方（`agy_reply`）。`ok` 是 `false` 時把 `missing_parts` 告訴使用者，不要拿不完整的結果去轉。
- 接著照 meeting-transcript 的做法：`$MT transcribe <原始音檔> --date <日期> --title <標題> --words <out>/words.json`。
- 錄音會由使用者的 Antigravity（Google）處理，適用 Antigravity 的資料條款；開始前跟使用者講一句。
- 實測（2026-12-16，12/03 那場 27 分鐘）：見 meeting-transcript 的「平台自己聽寫」，字跟 ElevenLabs 約九成相同、時間差中位數約 0.3 秒。沒有「每個字有沒有把握」的分數。

## 4. 注意

- `agy` 會在背景自動更新，更新檔先下載到 C 槽（`%LOCALAPPDATA%\antigravity\staging`，約 300 MB）；C 槽太滿時自動更新會失敗。
- 不要印出或轉述使用者的帳號資訊（`check` 只回報「已登入」）。
- 額度用完時 `status` 會是 `ERROR`，把 `error` 轉告使用者；可以請使用者在終端機跑 `agy usage` 看剩多少。
