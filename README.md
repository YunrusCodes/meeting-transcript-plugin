# 會議逐字稿

meeting-transcript 外掛的正本：把會議錄音或錄影轉成逐字稿。ElevenLabs Scribe 轉文字，pyannoteAI 分辨誰在說話並用聲紋認人，產生一頁可以邊聽邊核對、可以勘誤的逐字稿頁面，每場會議附一份簡單摘要。

- skill 本體在 `meeting-transcript/`，從 `meeting-transcript/SKILL.md` 讀起。
- 另一個 skill `antigravity-call/`：讓其他 AI 工具把錄音交給 Antigravity 聽寫。
- 改版紀錄見 `CHANGELOG.md`；每一版是一個 commit。

## 安裝

**Claude Code**（從這個 repo 安裝，之後可以直接更新）：

```
/plugin marketplace add YunrusCodes/meeting-transcript-plugin
/plugin install meeting-transcript@meeting-transcript
```

更新：`/plugin marketplace update meeting-transcript`，再 `/reload-plugins`。

**Codex、Antigravity、Claude 網頁版**：用下面打包出來的 zip 上傳或安裝。外掛的版本號每版都會變，平台看到新版本號才會重新下載。

## 打包

```bash
python -I -X utf8 tools/stamp_version.py meeting-transcript <版本>
python -I -X utf8 tools/build_plugin.py meeting-transcript dist <版本>
```

會產生兩個 zip：

- `dist/meeting-transcript-plugin_v<版本>.zip`：外掛格式，上傳到 Claude 的 plugin 用這個。
- `dist/meeting-transcript_v<版本>.zip`：單一 skill 格式，給「上傳 skill」的地方用。

commit 之後要打上同名標籤 `v<版本>` 並推上去：已經開著的雲端任務會從這個標籤下載同一版的檔案，並用 SKILL.md 裡每個檔案的雜湊核對。

打包檔不放進 repo（`dist/` 不追蹤）。帳號上的外掛由使用者自己上傳更新。

## 不在這個 repo 的東西

- API 金鑰（`.env`）：放在使用者自己的工作資料夾，`.gitignore` 也擋掉了。
- 會議錄音、逐字稿、聲紋與常用詞（會議庫）：放在使用者自己的工作資料夾（例如 `D:\會議\`），不放進 repo。

## 安全

- 錄音和逐字稿只存在使用者自己的電腦（或使用者自己的私人 repo），不會送到這個 repo。
- 金鑰只在設定視窗裡輸入，存在使用者自己的 `.env`，不經過 AI 的對話。
- 錄音只送到使用者自己選的轉錄服務（ElevenLabs、Google Gemini、pyannoteAI 或 Antigravity）。

## 授權

MIT（見 `LICENSE`）。`meeting-transcript/scripts/s2tw/` 的繁簡轉換字典取自 OpenCC，採 Apache-2.0（見該資料夾的 `LICENSE.txt`、`NOTICE.txt`）。
