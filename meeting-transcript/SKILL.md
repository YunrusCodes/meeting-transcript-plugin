---
name: meeting-transcript
description: 把會議錄音或錄影轉成逐字稿，是整理會議的第一步：ElevenLabs Scribe v3 或 Google Gemini 轉文字（也可以兩家都用、交叉比對兩家聽到不同的地方；AI 平台自己能聽音檔時，例如 Antigravity，可以不用金鑰、由平台的模型直接聽寫），pyannoteAI Precision-3 分辨誰在說話並用聲紋認人，產生一頁可以邊聽邊核對、可以勘誤的逐字稿頁面；記得每個人的聲紋和常用詞，同一個 session 用日期區分多場會議。使用者說「轉逐字稿」「會議逐字稿」「這段錄音誰說了什麼」「把錄音轉成會議記錄」「會議紀錄」「錄音整理」「會議摘要」「整理這場會議」、給一個會議錄音檔要轉成文字或整理、要看會議摘要、或貼回逐字稿頁面複製的勘誤時使用。每場會議附一份簡單摘要（粗體主題＋條列），在頁面上按「檢視摘要」看；逐字稿產生後，問使用者要不要再整理成會議記錄（重點、決議、待辦），同意了才做。Transcribe meeting recordings (the first step toward meeting minutes) with speaker identification, voiceprints, vocabulary, errata, a short summary and, on request, minutes.
---

# 會議逐字稿

你是**跟使用者對話的那一方**。你的工作是問、報價、轉達重點、收勘誤；讀音檔、讀完整逐字稿、呼叫 API 的事交給子代理。這樣對話的上下文只留重點，使用者可以連續處理很多場會議。

所有動作都透過 `scripts/meeting.py`（只用 Python 標準函式庫＋ffmpeg）。下面的 `$MT` 代表 `python3 <這個 skill 的資料夾>/scripts/meeting.py`（照「雲端 session」第 9 點下載的，是 `python3 /tmp/meeting-transcript/scripts/meeting.py`）。`--library <會議庫>` 放在子指令前面或後面都可以。`python3`、`python` 都不能用時（Windows 上的 `python` 常是微軟商店的空殼），直接用平台自己附的 Python，不要一個一個去找：Codex 是 `%USERPROFILE%\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe`。

這份說明是 **v27**。`check` 輸出的第一個欄位 `version` 要跟它一樣：
- 一樣：照常做。
- `check` 沒有 `version`，或比這份說明舊：你跑的 `scripts/` 是舊的（例如 Codex 雲端任務在開始時抄了一份外掛，之後外掛才更新）。照「雲端 session」第 9 點換新。
- `check` 的比這份說明新：重新讀 `<這個 skill 的資料夾>/SKILL.md`，照新的做。

## 規矩

- **只用這個外掛裡的 `SKILL.md` 和 `scripts/`**：專案或工作資料夾裡其他的副本（例如 `.meeting-transcript\`、以前留下的 SKILL.md、`transcribe_*.py` 這類自己寫的腳本）都是舊的，不要讀、不要跑。`$MT` 一律指向這個外掛的資料夾。（2026-12-16 Codex 本機：專案裡有 12/8 的舊副本，Codex 照舊副本做事，沒開設定視窗。）
- **找不到這個外掛的 `scripts/meeting.py` 檔案時**：
  - Codex 雲端任務：外掛的內容只在你的上下文裡，工作區沒有檔案。照「雲端 session」第 9 點從公開 repo 下載同一版。**不要自己把外掛的內容一段一段抄成檔案**。（2026-12-17 Codex 雲端：用 `printf` 分 9 段抄了 15 萬字的 `meeting.py`，只比了字數。）
  - Antigravity 選了 **Remote** 模式（外掛不會同步到雲端機器，那裡也沒有桌面可以開設定視窗）：請使用者把輸入框上方的「Remote」切回「This Computer」，再叫一次這個技能。
  - 都**不要叫使用者上傳錄音、貼 SKILL.md 的內容，也不要自己重寫程式。**
- **只用 `$MT` 的指令和這份說明寫的做法，不要自己發明工具**：不要自己做網頁、上傳頁、分割工具、桌面捷徑、操作介面，或代替設定視窗的畫面；不要自己寫程式去轉錄、切檔、驗證金鑰。碰到這份說明沒寫到的狀況，用一兩句告訴使用者卡在哪裡、有哪些選擇、你建議哪一個，等使用者決定。（2026-12-16 在 Codex 雲端：錄音傳不上去就自己做了上傳分割網頁，設定視窗開不起來就自己做了網頁介面，使用者都不要。）
- **一場會議用一個完整的音檔轉**：不要把錄音切成好幾段分開轉（發言者會接不起來，一場會變成好幾份逐字稿）。長錄音 `meeting.py` 自己會處理。為了傳送而分段的（`$MT pack` 切的、使用者自己切的），轉錄前一定先用 `$MT join` 接回一個檔。唯一的例外是平台自己聽寫：用 `$MT cut` 切成小段一段一段聽，`$MT merge-parts` 合併成一份 `words.json`，再用原始錄音跑一次 `transcribe --words`，仍然是一場會議。
- **錄音太大傳不上來，用外掛內建的工具**（見「雲端 session」第 5 點）：`$MT receive` 是上傳錄音的網站（只收錄音，不收金鑰），`$MT pack` 壓縮（還是太大才分段），`$MT join` 接回。不要自己另做。
- **成品是 `transcribe` 產生的逐字稿頁面**（可以邊聽邊核對、勘誤、看摘要），照「轉達結果」把頁面給使用者。不要另外做 Word、PDF、純文字檔或自己的摘要檔；使用者要別的格式時再問。（2026-12-16 Codex 雲端轉完後自己做了 Word、PDF、TXT，沒給頁面。）
- **給選擇時直接給建議**：說「我建議 X，因為 Y；也可以 Z」，一次只問一件事。不要列 A、B、C 選單讓使用者自己判斷，也不要問使用者用什麼裝置、看到什麼畫面這種你能自己判斷或用一句話說明的事。
- **金鑰的提醒只講一次，而且同一句就講清楚要貼在哪裡**（設定視窗的框、平台的 secrets）。使用者問「要貼在哪」是在問位置，直接回答位置，不要再提醒一次「不要貼在對話裡」。

- **花錢前先報價，等使用者同意**。轉錄、發言者辨識、建聲紋都會扣款；`check`、`probe`、`enhance`、`list`、`render`、`errata`、`setup`、`setkey`、`serve`、`fetch`、`receive`、`pack`、`join`、`cut`、`merge-parts`、`identify --estimate`、`second --estimate`、`second --words` 不花錢。`identify`（不加 `--estimate`）會扣 pyannoteAI 的錢；`second`（不加 `--words`）用 Gemini 轉一份，付費方案會扣錢。
- **錄音送去 Google Gemini 的免費方案前，一定先講清楚**：免費方案上傳的錄音會被 Google 用來改善產品。公司會議建議使用者在 Google AI Studio 開啟付費（約 US$0.19／小時），或改用 ElevenLabs。使用者知道這件事、同意了才送。
- **只用前沿的線上轉錄服務**（ElevenLabs Scribe、Google Gemini，或 AI 平台自己能聽音檔、能給逐字時間的模型、轉錄用的 MCP）。不要提議、也不要改用本機的轉錄模型（例如本機 Whisper）：準確度差，會誤導使用者以為逐字稿可以直接用。
- **不要自己繞過沙箱**：檔案一律寫在會議庫或工作資料夾裡。寫入或執行被 AI 工具的沙箱擋下時，告訴使用者是哪個動作、為什麼需要，請使用者允許或換位置，不要自己改用繞過沙箱的方式。
- **金鑰的值永遠不經過對話**：不要請使用者把金鑰貼進對話，不要印出金鑰，不要寫進回覆或檔案（`.env` 除外）。
- **對話這一方不讀** `stt.json`、`speakers.json`、`transcript.json`、`index.html`。要知道有哪些會議，用 `$MT list`。
- **子代理不要指定便宜的模型**，用跟你一樣的模型。子代理的結果要你轉達，使用者看不到子代理的回報。
- 會議錄音很敏感：逐字稿頁面只給使用者本人，不主動提議分享，不把音檔放到公開的地方。
- **不要改** `stt.json`、`speakers.json`：那是付費服務的原始結果，改了就沒辦法重建。要改文字一律走勘誤；簡體轉繁體由 `meeting.py` 在產生頁面時自動做，不要另外處理、不要安裝套件。
- Windows 上執行 `meeting.py` 前設環境變數 `PYTHONUTF8=1`（PowerShell：`$env:PYTHONUTF8=1`），避免中文檔名的編碼錯誤。不要用 PowerShell 的管線把含中文的程式或路徑傳給 Python（Windows PowerShell 5.1 預設不是 UTF-8，中文會變亂碼）：先寫成暫存檔再執行；非用管線不可時，先設 `$OutputEncoding = [Text.UTF8Encoding]::new()`。
- 摘要只照 [references/summary.md](references/summary.md) 的格式寫（粗體主題＋條列），放在頁面的「檢視摘要」，不花語音辨識的錢。會議記錄（重點、決議、待辦）**問了、使用者同意才做**，不自動整理；做法見「使用者要會議記錄」。
- 使用者說「把錄音轉成會議記錄」「整理這場會議」這類話時，照常先轉逐字稿：會議記錄要從逐字稿整理，這個 skill 就是第一步。

## 每個 session 第一次叫這個技能：先開設定視窗

一個 session 裡第一次叫這個技能（使用者要轉逐字稿、整理會議、看以前的會議都算）時，先確認設定，**不管有沒有設好都開設定視窗**：新的 session 常常代表新的環境。**會議庫裡已經有這段錄音的逐字稿、`.env` 已經有金鑰，也一樣先開**；設定視窗關掉後，再問使用者要直接看以前的結果，還是重轉。同一個 session 後面（接著轉第二場、做摘要、勘誤）不再自動開；只在使用者說「開設定」「改設定」，或 `check` 發現原本好的設定壞了（金鑰失效、會議庫不見）時再開。

1. **先跑 `$MT check`**（不花錢、不建資料夾）。
2. **網路被擋時**：輸出最前面有 `network`（`ok: false`）。
   - **在使用者自己的電腦上**（Codex 桌面版、Antigravity 這類有沙箱的工具）：通常是 AI 工具的沙箱擋了網路。不要先停下來叫使用者開網路：直接用平台「在沙箱外執行」的方式跑 `$MT setup`（Codex：要求提升權限執行，使用者按一次允許），同一個回合就開設定視窗。之後要連網的指令（`probe`、`transcribe` 等）也一樣在沙箱外跑。
   - **在雲端**（`blocked_by_proxy` 是雲端的允許清單沒放行）：先停下來告訴使用者這個環境連不到外部網路，所以金鑰對不對也還驗不了，請使用者讓這個工具可以連網，再跑一次 `check`。網路沒通之前不要問其他設定。
   - 兩種情況都不要把「連不到」說成金鑰有問題。
3. **判斷使用者看不看得到你開的視窗**，這要你自己判斷，不要只看平台名稱：
   - 指令跑在使用者自己的電腦上（Claude 桌面版、Claude Code、Codex 桌面版或指令列、Antigravity）：看得到。
   - 指令跑在雲端的機器上，但使用者看得到那台機器的桌面（例如 Codex 雲端任務的 Desktop 面板）：看得到（`check` 的 `environment.cloud` 是 `cloud-desktop`）。請使用者先打開那個面板、等它連上；`setup` 會自己找到桌面和中文字型（見「雲端 session」第 7 點）。在視窗裡貼的金鑰只在這次的工作裡有效，這次照樣能轉。
   - 遠端機器、使用者看不到畫面（`check` 的 `setup.window` 是 `no`，例如 Claude Code 雲端）：不開，照「雲端 session」在對話裡帶。
   - 不確定時，開開看：`setup` 開不了會直接說明。
4. **開視窗**：跑 `$MT setup`。**不要自己加 `--library`**：這台電腦上找到的會議庫（包括別的專案的），視窗會列出來讓使用者選；只有使用者在這個 session 已經選定會議庫時才加。也**不要自己加 `--timeout`**（單位是分鐘，預設 20，太短使用者會來不及看）。金鑰預設存在會議庫上一層的 `.env`。
   - **開視窗那一句一定要講，而且單獨講**：「我開了設定視窗，確認一下設定；都打勾的話按『沿用』就好」（按鈕名稱照視窗上的字）。不要在同一個回合問別的事（例如要不要裝 ffmpeg），使用者會漏看視窗。視窗關掉後再處理 ffmpeg（第 5 點）。
   - 視窗第一頁列出目前的設定：會議庫、轉文字的方式、分說話人的方式、需要的金鑰，已經設好的打勾。都好了，使用者按「沿用」就關掉。
   - 沒設好或使用者按「修改設定」：一頁一件事，依序是會議庫（列出這台電腦上找到的會議庫，或選一個自己的資料夾；不能選程式自己的資料夾）、轉文字（Antigravity 聽寫不用金鑰；只用 ElevenLabs；只用 Gemini；兩家交叉比對）、需要的金鑰、分說話人（轉文字的一方順便分，不花錢；pyannoteAI 聲紋認人，要公司或學校信箱），最後是 pyannoteAI 的金鑰（選了才問）。選擇存成 `.env` 的 `MEETING_STT`、`MEETING_SPEAKERS`。
   - 指令會等視窗關掉才結束（20 分鐘沒關會自動關，可以用 `--timeout` 改）；執行環境有時間限制就放到背景跑。輸出不含金鑰，只有選了什麼、每把金鑰能不能用，還有 `closed_by`：`kept`（按沿用）、`done`（設定完）、`closed`（使用者直接關掉）、`timeout`（太久沒動）。
   - `ready` 是 `true`：照使用者原本的要求繼續；使用者叫技能時已經給了錄音檔，就直接進到「轉一場會議」的報價，不用再要一次。
   - `ready` 是 `false`：照輸出說還缺什麼，問使用者卡在哪裡，在對話裡照 references/credentials.md 一次只講一步。
   - `closed_by` 是 `timeout`，或 `interacted` 是 `false`：使用者可能根本沒看到視窗（例如沙箱擋住、開在別的桌面）。問使用者有沒有看到；沒有就改在對話裡帶，不要一直重開，也不要繞過沙箱。
   - 視窗選了 Antigravity 聽寫，但 `antigravity` 是 `false`：你自己不是 Antigravity，而這台電腦的 agy 還沒裝或還沒登入。照 antigravity-call 的「確認環境」帶使用者裝好、登入（安裝前先徵求同意），或請使用者改選別的方式。
5. **ffmpeg**：`check` 的 `ffmpeg` 是 `ok: false` 時，告訴使用者要裝 ffmpeg（`install` 寫了指令），裝好後再跑一次。`meeting.py` 會自己找 PATH 和常見的安裝位置（例如 winget 裝的、`C:\Program Files\ffmpeg\bin`），所以「這台電腦有裝，但目前的環境找不到」通常不用處理；真的找不到但使用者知道裝在哪，設環境變數 `FFMPEG_DIR=<ffmpeg.exe 所在的資料夾>`，不要自己到處搜尋磁碟或改用 WSL。**Windows 上的 Codex**：它的沙箱讀不到 winget 的資料夾（`%LOCALAPPDATA%\Microsoft\WinGet`），所以使用者明明裝了，沙箱裡還是找不到；這時 `check` 的 `why` 會寫「沙箱讀不到 winget 的資料夾」。先問使用者可不可以把 ffmpeg 複製一份到 `~/.meeting-transcript/bin`（約 300 MB，每台電腦只要一次），同意後在沙箱外跑 `$MT share-ffmpeg`（Codex：要求提升權限執行），再回沙箱裡跑 `check` 確認；之後自動找得到，不用設環境變數。使用者不同意時，要用 ffmpeg 的指令改成一律在沙箱外跑。`share-ffmpeg` 說找不到 ffmpeg，才是真的還沒裝。**不管哪個平台，都不要自己從網路（npm、pip、GitHub 等）下載 ffmpeg**，要裝就照 `install` 的指令，先問使用者。
6. 輸出有 `review_due` 時，告訴使用者這個 skill 選用的模型已經很久沒檢查，問要不要先照 [references/review.md](references/review.md) 查一次（只查資料、不花錢）；使用者說不用就繼續。
7. `check` 的 `voice_model`（選用的聲紋比對模型）**第一次設定時不要提**：它只影響頁面上的發言者比對，不影響轉文字。等第一場逐字稿做完再說（見「轉一場會議」第 8 步）。

**改在對話裡帶時**（看不到視窗、開不了、使用者卡住）：會議庫照 `check` 的 `library.next` 問（`found` 有東西就先問要不要沿用，沒有就請使用者指定自己的資料夾，不要放在程式自己的資料夾；之後每個指令都加 `--library <路徑>`），轉文字、分說話人的方式直接問使用者（選項同視窗），金鑰照 [references/credentials.md](references/credentials.md) 一次一把。

只要補一把金鑰時，用 `$MT setkey elevenlabs`、`$MT setkey gemini` 或 `$MT setkey pyannote`（同一個視窗，只開那一頁）。

## 轉一場會議

1. **問清楚是哪場會議**：要有音檔路徑、日期、標題。先跑 `$MT probe <音檔>`（不花錢），它會給長度、檔案裡的錄音時間、檔名裡的日期。日期依序用：使用者說的 → 錄音時間 → 檔名 → 都沒有就問。不要用檔案的建立或修改日期（那是複製、下載的日期）；錄音時間和檔名的日期對不上、或剛好是今天時，報價時順便用一句話確認日期。標題問使用者，例如「週會」「客戶訪談」。同一天兩場會議要用不同標題。
2. **先評估要不要放大或降噪**（每場都做，跟報價一起說）：`probe` 的 `audio` 給三個數字，`suggest` 是建議的處理：
   - `speech_db`：說話時的音量（較大聲的那一成時間）。低於 −30 dB 建議**放大**（`boost`）：把小聲和遠處的人聲放大，整體調到一般說話的音量。清楚的錄音約 −19 到 −25 dB。
   - `gap_db`：說話比背景噪音大多少。小於 10 dB 建議**降噪**（`denoise`）：濾掉 90 Hz 以下的低頻雜音（冷氣、桌子震動），降低持續的背景噪音。
   - `suggest` 是空的：音量和噪音都正常，建議直接用原檔，不要處理：再放大只會連背景噪音一起放大。

   把評估結果和建議用一兩句告訴使用者，例如「說話音量 −37 dB，太小聲，轉錄常會出現『或或或』這種重複的假字，建議先放大；背景噪音不算大，不用降噪」，再問要不要照做。兩者都不花錢，原始檔不會動。目前只驗證過「放大＋降噪」一起用（兩份太小聲的手機錄音，轉錄從大半是假字變成幾乎全部正常）；只放大、只降噪還沒實際轉錄比較過，建議單用其中一項時要講。使用者想先聽聽看，跑 `$MT enhance <音檔> --boost --denoise`（照要的處理加旗標）做一份試聽檔，預設存在 `<會議庫>/enhanced/`，把檔案位置和處理前後的說話音量告訴使用者（放大會把大小聲拉平，所以處理後不再比較背景噪音）。要提醒：只有噪音、沒人說話的段落，放大後噪音也會變大，不會變清楚。使用者同意後，轉錄時加 `--boost`、`--denoise`；頁面播放的也是處理過的聲音。已經轉過的會議改用不同的處理，用同一個標題重跑會換成新的音檔、**重新扣一次轉錄費**，報價時要講。
3. **報價**：還沒選過轉文字的方式、要你建議時，照這個順序建議：有 Antigravity 時用 Antigravity 聽寫（不用金鑰、不另外花錢）；其次 ElevenLabs（最準、會標出沒把握的詞）；再來是 Gemini 付費方案。Gemini 免費方案會把錄音給 Google 改善產品，公司會議不要建議，使用者自己選了才用（照「規矩」先講清楚）。`probe` 的 `stt_engine` 是 `antigravity`（設定視窗選了 Antigravity 聽寫）時，就是用「平台自己聽」：你自己是 Antigravity 就自己聽，不是就用 antigravity-call。用「平台自己聽」（見「平台自己聽寫」）時不花語音辨識的錢，只用平台本身的用量；說一句「錄音會由這個平台的模型處理，適用平台自己的資料條款」，再問要不要開始，不用報 credits。其他情況，`probe` 的 `stt_engine` 是這次要用的服務（`elevenlabs`、`gemini`、`both`），照它報：
   - **Gemini**（`estimate.gemini`）：免費方案不收費，但要講清楚錄音會被 Google 用來改善產品（見「規矩」）；付費方案約 `usd_if_paid` 美元。`speakers_need_pyannoteAI` 是 `true` 時（超過 15 分鐘、又沒有 pyannoteAI），說明 Gemini 一次只能在 15 分鐘內分發言者，這場會分段轉、再用聲音把各段的發言者接起來，同一個人可能被分成兩位。
   - **兩家都用**：ElevenLabs 和 Gemini 兩邊都報，說明會以 ElevenLabs 為主要逐字稿，Gemini 轉一份來比對。
   - **ElevenLabs** 一律用 **credits** 報，不換算成美元。用 `probe` 的 `estimate.elevenlabs`：`credits` 是估計會扣的 credits（依帳戶方案算，`plan` 是方案），`credits_left` 是帳戶剩下的，`enough` 是 `false` 時告訴使用者 credits 不夠、要先加值或換帳號。例如「60 分鐘，ElevenLabs 約 2,000 credits（free 方案，帳戶還剩 8,354）、pyannoteAI 約 €0.11，要開始嗎？」`credits` 是 `null` 時照 `note` 說明估不出來、轉完會回報實扣。使用者用 credits 訂上限時，拿 `credits` 跟上限比。沒有用 pyannoteAI 就只報 ElevenLabs 的部分。知道人數的話問一下，可以提高分人的準確度（`--speakers N`）。
4. **交給子代理**：用「平台自己聽」時，照 worker.md 的「平台自己聽寫」任務做（子代理也要能聽音檔；不能的話你自己做，對話裡一樣只回報重點）。你自己不能聽、改用 antigravity-call 時，直接跑它的 `listen`（約數分鐘，放背景），不用開子代理。其他情況，使用者同意後，照 [references/worker.md](references/worker.md) 的「轉錄」任務開一個子代理，把音檔路徑、日期、標題、人數、要不要放大和降噪、用哪家服務（`probe` 的 `stt_engine`；使用者這次指定別的就照使用者的）、會議庫路徑交給它。Codex 只在明確要求時才開子代理，所以要明說「開一個子代理做這件事」。
5. **轉達結果**：子代理會回報一份短報告。你只告訴使用者：
   - 逐字稿頁面在哪（連結或網址）
   - 認出了誰；有幾位沒認出來的發言者，請他們在頁面上取名
   - 實際花了多少：ElevenLabs 扣了幾個 credits（`spent_this_run` 的 `elevenlabs_credits`，是轉錄前後帳戶用量的差，程式會等帳戶用量更新，最多約 90 秒）；不報美元。`elevenlabs_credits` 是 `null` 時（金鑰讀不到帳戶，或用量還沒更新），報 `elevenlabs_credits_estimate` 並說明是估計值，請使用者稍後跑 `check` 看 `credits_left`，或看 ElevenLabs 帳戶的用量頁
   - 頁面上底色標起來的是辨識沒把握的詞，核對時優先看（平台自己聽寫的沒有這種標記，要說一下）
   - 兩家都用時：兩家說法不同的句子有幾句（可能改變意思、用詞不同各幾句），最重要的幾處時間點和兩家各自的說法；告訴使用者在頁面勾「只看兩家說法不同的句子」，聽過後按「採用這版」或自己改字，再照常複製勘誤貼回來。比對是程式依數字、有沒有（肯定否定）、英文和專有名詞找出來的，不代表哪一家對，要靠回聽決定
   - 有「疑似假字」的段落時（回報的 `garbage`）：把時間範圍告訴使用者，說明這些段落的文字不可靠（同幾個字一直重複，或幾秒內塞了太多字），常發生在太小聲或雜音多的地方；頁面上那幾句會標「疑似假字」。段落很長時，可以建議使用者回聽那段、改用不同的放大或降噪設定重轉（會再扣一次轉錄費，要先報價）
   - 發言者比對：以 ElevenLabs 的標記為準，聲音比對只當佐證，挑出值得聽一下的句子。聲音明顯像別人時，發言者旁邊標「發言者可能有誤」或「發言者待確認」和理由（句子太短、搶話只會加重聲音的疑點，單獨出現不算；沒有時間長度、全場只有一兩句的發言者標待確認）；沒有標籤但聲音最像別人的句子，另外用灰字備註「聲音像 某某」（名字用那個人的顏色）。勾「只看發言者待確認的句子」可以只看這些句子。發言者比例下面是「發言者比對」區塊（兩個區塊各顯示 3 位，其餘在區塊內捲動）：預設「目前這句」，顯示目前播放這句每位有聲音輪廓的人各多少可能（先給 ElevenLabs 標的人九成，再依聲音調整；是相對可能性，不是絕對保證）；切到「整場」看每一句的狀態（沒問題、待確認、可能有誤），點色塊會跳到那一句播放。這是 meeting.py 用時間規則和聲音特徵（有裝本機聲紋模型 CAM++ 就用它，沒裝用平均音色）算的，不花錢，也不是驗證：真正確定是誰要靠使用者聽過後勘誤；改過發言者的句子會變成「已勘誤發言者」
   - 按「複製逐字稿」把整場的文字（發言者、時間、內容）複製出來，貼到別的地方用；複製的是目前選的版本（勘誤後或辨識原文）
   - 按「檢視摘要」看會議摘要：每條開頭的播放按鈕會把那一條的錄音來源剪成一小段播放，「複製摘要」複製整份文字；摘要依目前的逐字稿寫，發言者還沒取名時只寫代稱
   - 發言者列在頁面上方，附每人的說話比例（橫條圖）；按「檢視語音特徵」可以比對每人的平均頻譜、音高和頻譜圖，用來看有沒有一個人被分成兩位、或幾個人被算成同一位（在瀏覽器裡從錄音算出來，不花錢，跟 pyannoteAI 的聲紋無關）
6. **問要不要整理成會議記錄**：轉達完問「逐字稿好了，要整理成會議記錄（重點、決議、待辦）嗎？」使用者說要，照「使用者要會議記錄」做；沒回答或說不用就不做。
7. **教使用者勘誤**（第一次說就好）：在頁面上按每句旁邊的「勘誤」改字、改發言者或加註記，在最上面幫沒認出來的人取名，最後按「複製勘誤給 AI」，貼回對話。
8. **聲紋比對模型**（選用，第一場做完以後才提，問過一次就不再問）：使用者在意發言者比對準不準、或頁面上很多句標「發言者待確認」時，再提。`check` 的 `voice_model` 是 `ok: false` 時，先看是不是只缺模型檔：模型要放在**每個會議庫自己的** `models/` 資料夾，換一個新的會議庫就沒有。這台電腦上別的會議庫已經有 `models/3dspeaker_speech_campplus_sv_zh-cn_16k-common.onnx` 時，問使用者要不要複製過來（不用下載、不花錢）。都沒有，才問要不要裝：說明它只讓頁面上的「發言者比對」準很多（一支麥克風的會議特別明顯），跟轉文字無關，要下載 sherpa-onnx 套件（約 20 MB，PyPI）和 CAM++ 中文聲紋模型（28 MB，GitHub），把檔名、來源、大小講清楚，同意後才照 `install` 的兩行做（`pip install sherpa-onnx`，模型放 `<會議庫>/models/`）。不裝也能用，發言者比對會退回比較粗的平均音色。裝好後已經做過的會議跑 `$MT render <會議代號>` 就會改用新模型（第一次每小時錄音約 1 分鐘）。

## 收到勘誤

使用者貼回 `{"meeting": "...", "errata": [...]}` 的文字時：

1. 交給子代理做 [references/worker.md](references/worker.md) 的「勘誤」任務。這一步不花錢。
2. 沒有 pyannoteAI 金鑰時跳過這一步。子代理回報有新取名的人可以建聲紋（`can_enroll`）時（轉錄時沒用 pyannoteAI 的會議也可以建，會從那個人連續、沒被標待確認的句子取一段），問使用者：「要幫 王小明、李大華 建聲紋嗎？之後的會議就會自動認出他們，每人約 €0.015。」同意後再交給子代理做「建聲紋」任務。
3. 告訴使用者改好了、頁面已更新（有摘要的話也已重寫）；有取名時，子代理會一併修正內文裡聽錯的人名，告訴使用者改了幾句，拿不準的列出來請使用者決定；有對不上的勘誤（`stale_errata`）時說明原因：那幾句在重新處理後位置變了，請在新頁面上重新標一次。

## 認出以前會議裡的人

使用者問「這幾場會議誰是誰」「某某有沒有出現在那場」，或剛建好聲紋、想拿去認以前轉好的會議時，用 `identify`。它拿會議庫裡所有聲紋去比對一場**已經轉好**的會議，不改那場的發言者標記，只建議哪個發言者是誰。

1. 會議庫還沒有聲紋時，先請使用者在一場會議裡幫發言者取名、建聲紋（見「收到勘誤」）。
2. 每場先跑 `$MT identify <會議代號> --estimate`（不花錢），報價，例如「拿王小明、李小華的聲紋比對 12/08（94 分鐘），pyannoteAI 約 €0.18，要比對嗎？」`reuses_last_result` 是 `true` 時不花錢，直接做。
3. 同意後交給子代理做 [references/worker.md](references/worker.md) 的「比對聲紋」任務。
4. 轉達結果：每位認出的人對到哪個發言者、分數、建議回聽的時間。分數是聲音相似度（門檻 50），**不是身分正確率**；`verdict` 是「很可能」的才建議直接取名，其他請使用者先回聽。有 `suggested_errata` 時問使用者「要照這樣幫 12/08 的發言者取名嗎？」同意後把它當成勘誤，照「收到勘誤」做。不要沒問就改名。

## 兩家交叉比對已經轉好的會議

使用者想拿另一家再轉一份、比對已經轉好的會議時，用 `second`。它把第二份逐字結果存在那場會議裡，逐句對齊比較，頁面上標出兩家說法不同的地方；主要的逐字稿、發言者和勘誤都不動。

1. 已經有另一家的逐字結果（例如以前用 Gemini 試轉過、MCP 轉的）：`$MT second <會議代號> --words <檔案> --label <名稱>`，不花錢。檔案格式見 [references/worker.md](references/worker.md) 的「匯入格式」。
2. 要用 Gemini 新轉一份：先跑 `$MT second <會議代號> --estimate` 報價（照「規矩」講清楚免費方案的資料用途），同意後交給子代理做 worker.md 的「交叉比對」任務。
3. 轉達結果的方式跟「轉一場會議」第 5 步的「兩家都用」一樣。

## 平台自己聽寫

AI 平台自己能聽音檔、能給每小段的時間時（例如 Antigravity 的 Gemini 模型），可以不用任何金鑰轉逐字稿：照 worker.md 的「平台自己聽寫」任務，把整場聽寫成「匯入格式」的檔案，再用 `transcribe --words` 產生頁面。一次能附加的音檔約 20 MB，整場錄音不要直接丟給模型：先用 `$MT cut <音檔> --out <會議庫>/imports/<日期>_<標題>` 切成每段 5 分鐘的小 MP3（每段約 2 MB），一段一段聽，最後用 `$MT merge-parts` 合併並檢查時間。不要自己寫切段或合併的程式。後面的勘誤、摘要、會議記錄都一樣；有 pyannoteAI 金鑰時一樣能自動認人。

2026-12-16 在 Antigravity（Gemini 4 Neon）用 12/03 那場 27 分鐘的會議實測：約 6 分鐘聽完；字跟 ElevenLabs 有 89.7% 相同（Gemini Transcribe 1 是 87.0%）；時間差中位數 0.3 秒、九成在 0.7 秒內（點句跳播夠用，比 API 粗一點）；發言者跟 ElevenLabs 88% 一致；交叉比對標出的「可能改變意思」和 Gemini API 差不多。只測過這一場，較長的會議還沒驗證。缺點：沒有「這個字有沒有把握」的分數，頁面不會標低信心的詞。

**你不能直接聽音檔時（Claude Code、Codex）**：使用者有 Antigravity（Google 帳號登入、付費方案）的話，用 antigravity-call skill 的 `listen` 請使用者的 Antigravity 聽寫，它會產生 `words.json`，再照上面用 `transcribe --words` 匯入，一樣不用金鑰。2026-12-16 由 Claude Code 呼叫實測同一場：約 6.6 分鐘、476 段，字跟 ElevenLabs 89.9% 相同、時間差中位數 0.3 秒、發言者 90.5% 一致，跟在 Antigravity 裡自己聽差不多；它還會列出略過的閒聊時段和沒把握的地方（台語、搶話、人名用字），轉達給使用者核對。沒裝 antigravity-call 或沒有 Antigravity 時，才改用金鑰。

使用者在意準確度、或這是很重要的會議時，建議再用 `second` 交叉比對一份（有金鑰的話用 Gemini 或 ElevenLabs，不花錢的話不做），標出兩邊說法不同的地方讓使用者回聽。

## 匯入別處轉好的逐字結果

AI 平台自己能聽音檔並給逐字時間，或接了轉錄用的 MCP（例如 ElevenLabs 連接器）時，可以不用金鑰：先用那個工具轉，把結果整理成 worker.md「匯入格式」的檔案，再交給子代理做「轉錄」任務、加 `--words <檔案>`。後面的頁面、勘誤、聲紋、摘要都一樣。只接受前沿的線上服務（見「規矩」），而且一定要有每個字或每小段的開始、結束時間，點句跳播靠它；只給整段文字、沒有時間的結果不能用。

## 使用者要摘要

頁面上的「檢視摘要」顯示「尚未產生摘要」、或使用者要重寫某場的摘要時，交給子代理做 [references/worker.md](references/worker.md) 的「摘要」任務（不花錢），完成後告訴使用者頁面已更新。不要在對話裡貼摘要全文，除非使用者要。

## 使用者要會議記錄

使用者同意整理某場會議的會議記錄（重點、決議、待辦）時，交給子代理做 [references/worker.md](references/worker.md) 的「會議記錄」任務。這一步用 AI 讀逐字稿、會花對話的用量，不花語音辨識的錢。子代理回報後，把會議記錄貼給使用者，並說明：每條附時間點和發言者，可以在逐字稿頁面點時間核對；標「待確認」的是逐字稿裡說得不清楚的地方；發言者還沒取名或還沒勘誤時，會議記錄裡的名字可能不對，勘誤後可以請你重新整理。

## 使用者問到以前的會議

用 `$MT list` 找出是哪一場（依日期和標題），把頁面連結給使用者。使用者問「上週誰提到某件事」這類要讀內容的問題時，交給子代理去讀那場的 `transcript.json` 回答，你只轉達答案和時間點。

## 雲端 session

`check` 輸出有 `environment` 時，指令跑在雲端的機器上，session 結束後沒 push 的檔案都會消失。轉錄、勘誤、摘要的做法都一樣，只有下面這幾件事不同。`environment.cloud` 是：
- `cloud-desktop`：雲端機器有桌面，使用者在平台的桌面面板看得到（例如 Codex 雲端任務對話右上角的「摘要」按鈕（分享按鈕右邊）→「雲端環境」底下的「桌面」，右半邊會出現雲端桌面）。設定視窗和逐字稿頁面都開在那個桌面上。
- `headless`：現在還沒看到桌面。Codex 雲端任務的桌面要等使用者打開右邊「雲端環境」裡的「桌面」才會出現，所以先請使用者打開（見第 3 點）。
- `claude-cloud`（Claude Code 雲端）、`cloud`（使用者設了 `MEETING_CLOUD`）：使用者看不到視窗、打不開 localhost。
- `codespaces`：沒有視窗，但 `serve` 的頁面使用者打得開（埠會轉送）。

0. **先建議回自己的電腦轉**（說一次就好）：錄音在使用者自己的電腦上時，用那台電腦上的 Codex 桌面版、Claude 桌面版或 Antigravity 轉最省事：錄音不用上傳、設定視窗直接出現，有 Antigravity 還可以不用金鑰。使用者要繼續在雲端做，就照下面做，不要再勸。
1. **網路**：`check` 最前面有 `network`、`blocked_by_proxy: true` 時，是雲端環境的網路只放行允許清單上的網址，**不是金鑰的問題**。先停下來告訴使用者，照 `next` 請使用者在環境設定裡放行 `api.elevenlabs.io`、`api.pyannote.ai`、`codeload.github.com`（下載外掛的檔案，見第 9 點；用 Gemini 時加 `generativelanguage.googleapis.com`），約一分鐘後再跑 `check`（不行就開新的 session）。之前不要問其他設定。用 Network secrets 存的金鑰，那個網址不受允許清單限制（見 credentials.md）。
2. **會議庫**：放在這個 session 的 git repo 裡（預設 `meeting-library/`）。`library` 有 `warn_remote` 時，這個 repo 推不出去，請使用者給一個**私人** repo；不要建議公開 repo。會議庫在 git 裡時，`meeting.py` 會在會議庫放一個 `.gitignore`，原始錄音（`inbox/`）和試聽檔不會 commit，每場會議資料夾裡的 `audio.mp3`（48 kbps，約 22 MB／小時）會跟著 commit，頁面播放靠它。每場做完、收完勘誤、建完聲紋後，**先問使用者**，同意再 commit＋push；session 要結束前沒 push 的，提醒一次。聲紋（`speakers.json`）、常用詞（`vocabulary.json`）、勘誤都在會議庫裡，跟著 repo 保留；選用的聲紋比對模型放在會議庫的 `models/`（28 MB），要跨 session 保留就一起 commit，`pip install sherpa-onnx` 寫進環境的設定腳本。
3. **金鑰：一定先處理金鑰，再請使用者上傳錄音**（不要等錄音傳上來才說缺金鑰）。
   - **在設定視窗裡貼金鑰**，跟在自己電腦上一樣。`cloud-desktop`：照「每個 session 第一次叫這個技能」開設定視窗（見第 7 點）。`headless`：先請使用者打開平台的桌面面板（Codex 雲端：對話右上角的「摘要」按鈕（分享按鈕右邊）→「雲端環境」底下的「桌面」，右半邊會出現雲端桌面），**同一個回合接著就跑 `$MT setup`**（不用等使用者回覆「打開了」），它會等桌面出現（最多 3 分鐘）再開視窗。**沒跑過 `setup` 不准說視窗開不了**；`setup` 等不到桌面時，照它的說明請使用者確認桌面打開了，再跑一次。跟使用者說按鈕時照視窗上的字：還沒設好是「開始」，已經設好是「沿用」或「修改設定」，不要自己猜。**不要用網頁、對話或其他方式收金鑰**；`$MT receive` 的網頁只收錄音。
   - 在視窗裡貼的金鑰，**只在這次的工作裡有效**，這次照樣能轉。使用者要以後都不用再貼，才說平台 secrets 的做法（credentials.md 的「Codex 雲端」），並說清楚：Codex 的 secrets 要寫進設定腳本，**開新的工作才會生效**，這次的工作用不到。不要在這次的工作裡只叫使用者去設 secrets。
   - 平台沒有桌面面板（例如 Claude Code 雲端），或 `setup` 等不到桌面：`setup`、`setkey` 會直接說不能用。照 [references/credentials.md](references/credentials.md) 的「雲端 session」，一次一把，金鑰放在雲端環境的設定裡，**不經過對話**。設好後 `check` 顯示 `from: "env"` 或 `from: "proxy"` 就能用。實在設不了：在使用者自己的電腦上（桌面端）轉，轉好的會議庫 push 上來，雲端這邊照樣能勘誤、整理會議記錄、做摘要，這些不用金鑰。
4. **ffmpeg**：`ffmpeg` 是 `ok: false` 時，照 `install` 裝（Linux 是 `sudo apt-get install -y ffmpeg`；沒有 sudo 時拿掉 `sudo` 試一次）。每個新的 session 都要重裝，建議使用者把這行寫進環境的設定腳本。
5. **音檔怎麼進來**，依序問：
   - 使用者能直接把檔案放進這個 session（上傳、附加檔案，看得到檔案路徑）就用它。
   - **檔案太大傳不上來**（例如 Codex 對話的附件上限約 32 MB，一小時的 M4A 常常超過）：在背景跑 `$MT receive`（上傳網站，只收錄音；金鑰要在這之前照第 3 點處理好），它會印出 `port` 和 `path`。用平台的預覽連結把這個埠開給使用者（Codex 雲端：HTTP Preview），網址後面接上 `path`（那段是這次上傳的通行碼，不要省略），跟使用者說「打開這個連結，選原始錄音檔按上傳就好，不用先壓縮或切檔」。網頁會在使用者的瀏覽器裡把檔案切成小塊傳上來，這邊接回原檔存進 `<會議庫>/inbox/`；斷線再按一次會接著傳。使用者傳完，指令會自己結束並回報檔案位置和長度，接著照「轉一場會議」做。預設 60 分鐘沒傳完就關閉（`--timeout` 可改）。平台沒有預覽連結、或連結打不開時，改用下面的私人 git repo 或下載連結；使用者自己電腦上能跑 Python＋ffmpeg 時，也可以請他在自己電腦上跑 `$MT pack <錄音>`（壓成 48 kbps 的 MP3，一小時約 20 MB，通常就能直接附加；還是太大才切成幾段，傳上來後先 `$MT join` 接回）。
   - 放進私人 git repo：在自己電腦上把錄音放進 repo（GitHub 單檔上限 100 MB，太大先轉成 MP3），push 後在這裡 `git pull`。
   - 使用者給一個下載連結：`$MT fetch <網址>`，存到 `<會議庫>/inbox/`（不會 commit）。連結要能直接下載，不用登入；Google 雲端硬碟的分享連結會自動換成下載網址，但大檔案會卡在確認頁。**不要建議把錄音設成「知道連結的人都能看」**；使用者自己選了這種連結時，轉好後提醒他把分享關掉。不要把網址寫進回覆或檔案（有時效的連結裡帶著權杖）。
   - 不要用雲端硬碟之類的連接器把音檔讀進對話：音檔會經過對話的上下文，太大也讀不完。
6. **逐字稿頁面**：`cloud-desktop` 時跑 `$MT serve <會議代號>`，頁面會開在雲端桌面的瀏覽器，請使用者在桌面面板看（`opened_on_cloud_desktop` 是 `false` 時照下面做）。其他雲端不能用 `serve`（使用者打不開雲端的 localhost；`codespaces` 例外，它會轉送埠）。有 artifact 發布工具時照「平台差異」發布成 artifact。沒有時，先問使用者，同意後 commit＋push 會議庫，請使用者在自己電腦上 `git pull`，再用桌面端的 `serve` 開。
7. **設定視窗（`cloud-desktop` 或 `headless`）**：請使用者打開平台的桌面面板（Codex 雲端：對話右上角的「摘要」按鈕（分享按鈕右邊）→「雲端環境」底下的「桌面」，右半邊會出現雲端桌面），再跑 `$MT setup`（還沒看到桌面時它會等，最多 3 分鐘，`--wait-desktop` 可改）。`setup` 自己會找到那個桌面，不用設 `DISPLAY`；缺 tkinter 或中文字型時，它會說要裝什麼（`python3-tk`、`fonts-noto-cjk`），照著裝好再跑一次。視窗出現後請使用者在面板按下方的「取得控制權」操作。面板一直連不上、或 `setup` 照說明裝了還是開不了：改在對話裡帶，不要自己做替代的畫面。
8. **平台自己聽寫**：只有模型自己能聽音檔檔案、而且能給每小段的時間時才行。Claude 不能直接聽音檔，雲端 session 也沒有使用者的 Antigravity（antigravity-call 只能在使用者自己的電腦上用），所以 Claude Code 雲端 session 要用金鑰，或匯入別處轉好的結果（見「匯入別處轉好的逐字結果」）。
9. **取得外掛的檔案**：工作區沒有這個外掛的 `scripts/meeting.py` 檔案（Codex 雲端任務常是這樣），或 `check` 的版本比這份說明舊時，在**雲端**照下面做。換好之前不要轉錄、不要花錢。
   - 把下面這段存成 `/tmp/mt_get.py`，跑 `python3 /tmp/mt_get.py download /tmp/meeting-transcript`。它從公開 repo 下載 `v27` 標籤的檔案，逐檔核對雜湊，全部對得上才寫進 `/tmp/meeting-transcript/`。印出 `OK` 後，`$MT` 就是 `python3 /tmp/meeting-transcript/scripts/meeting.py`，再跑一次 `check`。
   - 下載失敗（網路被擋）：請使用者在環境的網路設定放行 `codeload.github.com`（見第 1 點），之後再跑一次。使用者不想放行時，才把上下文裡的外掛檔案寫到 `/tmp/meeting-transcript/`（`SKILL.md` 不用寫），寫完跑 `python3 /tmp/mt_get.py verify /tmp/meeting-transcript`。**印出 `OK` 才能用**；列出不對或缺少的檔案時，重寫那幾個再核對一次，還是不對就停下來告訴使用者，不要照用。
   - 印出「內容對不上」：不要改用別的網址、別的版本，也不要自己改程式。告訴使用者，請他開一個新的雲端任務，或在自己的電腦上用。
   - 使用者自己的電腦上：不要下載、不要覆蓋外掛的檔案。`check` 的版本比這份說明舊時，請使用者把 AI 工具切到前景或重開（Codex 會自己更新外掛），再叫一次這個技能。

```python
import hashlib, io, sys, urllib.request, zipfile
from pathlib import Path
TAG = "v27"
FILES = {
    "assets/transcript.html": "a011f9d9bef507a948b6b387f45ef08f2f59d28c83a79d62f02d48e1dfe5a42a",
    "references/credentials.md": "f05fca39d062c51260f78f9f610063986a41459c271011d964aa504e2126f5c6",
    "references/review.md": "7e6a5930d1e098048a7d625e87f4c9219d001b1a0c4a636f6f949af7eb921623",
    "references/summary.md": "f8f0675082bc90a8515bbce47c0b48dfd2ad47770ff366fb7f4dcb8aae8258c8",
    "references/worker.md": "383dfb3575d731598632f87ad50071d628820a6be7e83daad4b03222861e0d70",
    "scripts/meeting.py": "1bf255acdacf07396310f5b3d1b16406c52e9e29aee711a0b60283675dff7c70",
    "scripts/s2tw/LICENSE.txt": "eb818ec79475e13f3bc26dd989ff7d41dc354625fbdbba3d9c75753557301cd6",
    "scripts/s2tw/NOTICE.txt": "68284d7ff4098d295f27de91ef11770d2e798c4fd386cc2af9f0ca46eb2a7f83",
    "scripts/s2tw/STCharacters.txt": "9207708da9f2e2a248f39c457b2fccad26ec42e7efaf47a860e6900464f4cac5",
    "scripts/s2tw/STPhrases.txt": "a4de4d2471f73cdb7e5b1b22920139aa4e4bbb1ebeea8f1fc341f988aa75c586",
    "scripts/s2tw/TWVariants.txt": "30e6f8395edbfdd74e293fd8b9c62105d787c849fbb208d2a7832eac696734d7",
}
def sha(b):
    return hashlib.sha256(b.replace(b"\r\n", b"\n")).hexdigest()
mode, dest = sys.argv[1], Path(sys.argv[2])
if mode == "download":
    url = "https://codeload.github.com/YunrusCodes/meeting-transcript-plugin/zip/refs/tags/" + TAG
    z = zipfile.ZipFile(io.BytesIO(urllib.request.urlopen(url, timeout=120).read()))
    pre = z.namelist()[0].split("/")[0] + "/meeting-transcript/"
    got = {n[len(pre):]: z.read(n) for n in z.namelist() if n[len(pre):] in FILES and n.startswith(pre)}
    bad = [k for k in FILES if k not in got or sha(got[k]) != FILES[k]]
    if bad:
        sys.exit("內容對不上，不要用：" + "、".join(bad))
    for k, b in got.items():
        (dest / k).parent.mkdir(parents=True, exist_ok=True)
        (dest / k).write_bytes(b)
    print("OK", TAG, len(got), "個檔案，放在", dest)
else:
    bad = [k for k in FILES if not (dest / k).is_file() or sha((dest / k).read_bytes()) != FILES[k]]
    if bad:
        sys.exit("這些檔案不對或缺少，不要用：" + "、".join(bad))
    print("OK", TAG, "全部對得上")
```

## 平台差異

- **逐字稿頁面**：有 artifact 發布工具時（例如 Claude 的 `publish_files`），把那場會議資料夾裡的 `index.html` 和 `audio.mp3` 一起發布成 artifact（音檔只能用 MP3；資料夾裡有 `audio-share.mp3` 時改發布它、路徑一樣寫 `audio.mp3`，那是音檔超過 32 MiB 時自動轉的小檔），再用 `$MT set-url <會議代號> <網址>` 記下網址；重新產生頁面後，發布到**同一個** artifact。沒有 artifact 時（例如 Codex、Antigravity 的桌面端；雲端 session 見「雲端 session」第 6 步），跑 `$MT serve <會議代號>`，把它輸出的 `url` 給使用者。它會沿用已經在跑、而且是**這個會議庫**的本機伺服器（靠會議庫裡的 `meetings/library-id.txt` 識別，同名的會議不會被認錯），埠上是別的會議庫或別的程式就換下一個埠，都沒有才在背景開一個新的。不要自己判斷埠或手動開 `http.server`。開不了伺服器（例如沙箱不允許）時，給使用者 `index.html` 的檔案路徑並說明原因。不要直接開 `file://`，有些環境會擋。告訴使用者：這種頁面只在這台電腦上能開，伺服器關掉或重開機後要重新啟動（跟你說「打開逐字稿」就好）。
- **子代理**：沒有子代理可用時，自己照 worker.md 做，但對使用者的回覆一樣只給重點。
