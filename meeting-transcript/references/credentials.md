# 金鑰

| 環境變數 | 用途 | 必要嗎 |
|---|---|---|
| `ELEVENLABS_API_KEY` | 轉文字（Scribe v3） | 選了 ElevenLabs 或兩家都用時必要 |
| `GEMINI_API_KEY` | 轉文字（Google Gemini Transcribe 1），或拿來跟 ElevenLabs 交叉比對 | 選用：設定視窗選了 Gemini 或兩家都用才要。免費方案上傳的錄音會被 Google 用來改善產品 |
| `MEETING_STT` | 轉文字用哪家：`elevenlabs`、`gemini`、`both` | 設定視窗選的，不是金鑰 |
| `PYANNOTE_API_KEY` | 分辨誰在說話、用聲紋跨會議認人 | 選用。pyannoteAI 目前只開放**公司或學校信箱**（work account）註冊，個人信箱（Gmail 等）不能用 |

`meeting.py` 會讀環境變數，也會讀目前資料夾（和上一層）的 `.env`。

**金鑰的值永遠不經過對話。** 不要請使用者貼進對話，不要印出來。

## 先跑 `$MT check`

它只做不扣款的查詢，回報每一把金鑰的狀態：

- `ok: true, from: "env"`：環境變數或 `.env` 裡有，可以用。
- `ok: true, from: "proxy"`：環境變數裡沒有，但雲端環境的網路代理替你帶上了（Claude Code 的 Network secrets），可以用。
- `ok: false`：附原因（沒設定、被拒絕、連不到）。

## 使用者看得到視窗時：先用設定視窗

使用者看得到你開的視窗時（在使用者自己的電腦上，或雲端機器但使用者看得到它的桌面），照 SKILL.md 的「每個 session 第一次叫這個技能」跑 `$MT setup`。視窗依序帶使用者選會議庫、轉文字的方式、分說話人的方式，只問那些選擇需要的金鑰，一個畫面一把：一步一步帶使用者開網頁、建金鑰、貼上、驗證，通過才存進會議庫上一層的 `.env`。只要補一把時用 `$MT setkey elevenlabs`、`$MT setkey gemini` 或 `$MT setkey pyannote`。視窗關掉後指令輸出選了什麼、每個服務的 `ok`（不含金鑰），再跑 `check` 確認。雲端機器上的視窗只用來選設定：在那裡貼的金鑰任務結束可能就沒了，金鑰改設在平台的 secrets（見下面的「雲端 session」）。

使用者說卡住了，問他卡在視窗的第幾步、畫面上看到什麼，照下面的說明一次只講一步。開不了視窗（沒有桌面）時，照下面的順序在對話裡處理；雲端 session 照下一節。

## 雲端 session

`check` 輸出有 `environment` 時，這是雲端 session，沒有設定視窗。金鑰放在**雲端環境的設定**裡，由使用者自己在網頁上填，金鑰不經過對話，你也看不到值。**一次只處理一把**：先 ElevenLabs（或使用者選的 Gemini），通過了再問 pyannoteAI。每一把都先照下面「每一把金鑰都照這個順序處理」的第 1 步問要不要用現有的；沒有，再帶使用者建一把（建金鑰的網頁步驟跟第 3 步一樣），然後照這個環境的方式存：

### Claude Code 雲端（`environment.cloud` 是 `claude-cloud`）

建議用 **Network secrets**（網路密鑰）：金鑰存在 session 的機器外面，Anthropic 的代理只在連到指定網址時幫忙加上，不會出現在環境變數裡，也不受網路允許清單限制。一次帶一步：

1. 在 claude.ai/code 訊息框下面的環境選單，按目前這個環境的設定（齒輪）圖示；或在這個 session 的「⋯」選「Edit environment」。
2. 找到 **Network secrets**，按新增（Add secret）。
3. 照這把金鑰填：

   | 服務 | 允許的網址 | Header 名稱 | Header 的值 |
   |---|---|---|---|
   | ElevenLabs | `api.elevenlabs.io` | `xi-api-key` | 金鑰本身 |
   | Google Gemini | `generativelanguage.googleapis.com` | `x-goog-api-key` | 金鑰本身 |
   | pyannoteAI | `api.pyannote.ai` | `Authorization` | `Bearer ` 加金鑰（中間一個空格） |

4. 存好後跟你說一聲，你再跑 `$MT check`：那個服務顯示 `ok: true, from: "proxy"` 就好了。還是 `ok: false` 時，請使用者檢查網址和 Header 名稱有沒有打錯；改了設定還不生效，開一個新的 session 再試。

另一種做法是環境設定的 **Environment variables**（`.env` 格式，一行一個，例如 `ELEVENLABS_API_KEY=...`）：比較簡單，但**用這個環境的人都看得到值**，而且要開新的 session 才讀得到，`check` 會顯示 `from: "env"`。這種做法還要把網路存取設成 Limited 並在 Allowed domains 加上上表的網址（或設成 Full）。轉文字服務的選擇 `MEETING_STT`（`elevenlabs`、`gemini`、`both`）不是金鑰，可以放在 Environment variables。

### Codex 雲端

**這次的工作就要轉時，在設定視窗裡貼金鑰**（金鑰只存在這次的機器上，下次要再貼一次）：請使用者打開對話右上角的「摘要」按鈕（分享按鈕右邊）→「雲端環境」底下的「桌面」，右半邊會出現雲端桌面，跑 `$MT setup`，視窗開在那個桌面上（見 SKILL.md「雲端 session」第 3、7 點）。不要用網頁或對話收金鑰。

使用者想以後都不用再貼，才照下面設 secrets。**下面的做法要開新的工作才會生效**，這次的工作用不到；跟使用者說的時候要講清楚。


Codex 環境的 secrets **只在設定腳本（setup script）裡讀得到**，agent 執行時就被移除了。所以請使用者：

1. 在 Codex 的環境設定加 secret，名稱 `ELEVENLABS_API_KEY`（需要時加 `GEMINI_API_KEY`、`PYANNOTE_API_KEY`）。
2. 在設定腳本加一行，把它寫進 repo 根目錄的 `.env`（先確認 `.env` 在 `.gitignore` 裡，`check` 的 `library.warn_env` 會提醒）：`echo "ELEVENLABS_API_KEY=$ELEVENLABS_API_KEY" >> .env`
3. 把 agent 階段的網路打開，允許清單加上上表的網址；**HTTP 方法要允許 POST**（上傳錄音要用 POST，只開 GET 會失敗）。
4. 開一個新的工作，跑 `$MT check`。

或者把金鑰加成一般的環境變數（agent 階段也讀得到），但看得到這個環境的人都看得到值。

### 其他沒有桌面的環境（`headless`、`cloud`）

用那個環境自己的密鑰或環境變數功能，設成 `ELEVENLABS_API_KEY` 等環境變數；或請使用者自己在會議庫上一層寫一個 `.env`（要在 `.gitignore` 裡）。不要請使用者把金鑰貼進對話。

### 設不了的時候

請使用者在自己電腦上（桌面端）用 `setup` 視窗設金鑰、轉好錄音，把會議庫 push 到私人 repo；雲端這邊照樣能勘誤、做摘要和會議記錄，這些不用金鑰。

## 每一把金鑰都照這個順序處理

### 1. 找現有的

`check` 回報可以用時，問使用者要不要用這把，例如：「找到一把 ElevenLabs 金鑰，要用這把嗎？」使用者說不要，就當作沒有，往下走。

### 2. 目前環境沒有：問要不要換環境

- **雲端 session**：問使用者是不是有別的雲端環境已經設好金鑰（Network secrets 或環境變數），要不要改用那個環境開新的 session。
- **桌面端（Claude、Codex 或 Antigravity）**：先看 `check` 的 `library.found`：列出的會議庫旁邊有 `.env`（`env: true`）時，問使用者要不要沿用那個會議庫（加 `--library`）。再問使用者是不是在別的資料夾或專案設定過（例如其他專案的 `.env`），要不要把那個資料夾當工作資料夾。
- 都沒有，就往下走。

### 3. 最後才建新的

先問使用者要不要建一把新的。

**ElevenLabs：先跑官方的設定指令**（桌面端；雲端 session 不用它：它要開瀏覽器登入，而且把金鑰寫進 repo 裡的 `.env`，容易被 commit，改照「雲端 session」）。 在會議庫的上一層資料夾，照 ElevenLabs 的建議做：

> Add ElevenLabs to my project: run `npx -y @elevenlabs/cli@latest onboard init` and follow what it prints.

- 照它印出來的指示做。需要使用者做的事（例如打開網址登入、按確認），把那一步原樣轉告使用者，等使用者做完再繼續。它會建一把新金鑰、存進那個資料夾的 `.env`，不用任何人手動複製。
- 指令跑不起來（沒有 Node.js、網路被擋），先告訴使用者缺什麼。例如沒有 Node.js 時，請使用者安裝，或改用下面的手動方式。
- 指令已經失效（找不到這個指令、`onboard init` 不存在、印出的流程走不完），**告訴使用者這個官方指令失效了**，再改用手動方式：
  - 桌面端：使用者已經自己建好金鑰時，跑 `$MT setkey elevenlabs --env <會議庫上一層資料夾>/.env` 開視窗讓他貼上。還沒建，問使用者「要不要讓我操作滑鼠，幫你開好建金鑰的頁面？」同意、而且你有操作電腦或瀏覽器的工具時，打開 https://elevenlabs.io/app/settings/api-keys ，填名稱（例如 meeting-transcript）、只開 Speech to Text 權限、設額度上限。**按「建立」和複製金鑰由使用者自己做**，避免金鑰出現在你的截圖裡。再用 `setkey elevenlabs` 的視窗存進 `.env`。不要你操作，就用文字一步一步帶。
  - 雲端 session：帶使用者到同一個網址建好金鑰，再照上面「雲端 session」存。

**Google Gemini（選了 Gemini 或兩家都用時）**：打開 https://aistudio.google.com/apikey ，用 Google 帳號登入，按 Create API key 建一把。先提醒使用者：免費方案上傳的錄音會被 Google 用來改善產品，公司會議建議在同一個頁面開啟付費（Set up billing）。存放方式：
  - 桌面端：`$MT setkey gemini --env <會議庫上一層資料夾>/.env`。
  - 雲端 session：照上面「雲端 session」存。

**pyannoteAI：先問使用者有沒有公司或學校信箱。**

- **沒有**：告訴使用者 pyannoteAI 目前只讓公司或學校信箱註冊，所以這次不用它。差別是：發言者一樣會分開，但只會顯示「發言者 1、2」，**每場會議都要在頁面上手動取名**，不會用聲紋自動認人。使用者同意後就只用 ElevenLabs 繼續，不要再催他申請。
- **有**：打開 https://dashboard.pyannote.ai ，用那個信箱註冊（新帳號 30 天免費，不用信用卡）、建 API key。有操作電腦的工具時可以照上面 ElevenLabs 手動方式的做法代為開頁面，但複製金鑰由使用者自己做。存放方式：
  - 桌面端：跑 `$MT setkey pyannote --env <會議庫上一層資料夾>/.env`，會開一個小視窗讓使用者貼上金鑰（打字時遮住），先免費驗證，通過才寫進 `.env`，其他金鑰保留不動。指令會等視窗關掉才結束，輸出只有 `saved` 和檔案位置，不含金鑰。執行環境有時間限制時放到背景跑，使用者說好了再跑 `check`。開不了視窗（沒有桌面）時，它會說明請使用者自己寫進 `.env`：`PYANNOTE_API_KEY=...`。
  - 雲端 session：照上面「雲端 session」存。

### 4. 設好之後

再跑一次 `$MT check`。ElevenLabs 是 `ok: true` 就可以開始轉錄；pyannoteAI 是 `ok: true` 才會自動認人。
