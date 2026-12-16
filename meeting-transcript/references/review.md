# 定期檢查：有沒有更好的做法

模型和服務更新很快。這份清單讓人或排程的 session 每季檢查一次：目前的選擇還是不是最好的。
**只查資料、不花錢**：不跑付費評測。要實測時，寫出測試計畫和預估花費，等使用者同意。

## 目前的選擇（2026-12-08 檢查）

| 工作 | 目前用 | 中文會議的依據 | 價格 |
|---|---|---|---|
| 轉文字 | ElevenLabs `scribe_v3` | 官方稱字錯率比 v2 少 27%；中文會議沒有獨立評測 | 以帳戶 credits 計，每小時扣多少依方案而定：實測 free 約 2,000 credits／小時、pay-as-you-go 約 550 credits／小時（2026-12-11，同一份 27.1 分鐘錄音）；常用詞約多 25% |
| 分辨誰在說話、聲紋認人 | pyannoteAI `precision-3` | Precision-2：AISHELL-4 11.4%、AliMeeting 15.2%（發言者錯誤率）；Precision-3 只公布相對進步 | 約 €0.112／小時，每建一個聲紋約 €0.015 |

改了選擇，要同時改 `scripts/meeting.py` 開頭的常數（模型名稱、`EL_CREDITS_PER_HOUR` 等價格、`REVIEWED`），以及這張表。用到還沒實測過的 ElevenLabs 方案時，轉完一場後用實扣 credits 除以時數，補進 `EL_CREDITS_PER_HOUR`。

## 每次要查的

1. **現有供應商出了新版本嗎**
   - ElevenLabs：轉錄 API 接受的模型名稱（送一個不存在的 `model_id` 給 `POST /v1/speech-to-text`、不附音檔，錯誤訊息會列出所有模型，**不扣款**）、價格頁、更新紀錄。
   - pyannoteAI：文件的模型頁、價格頁、部落格。新模型的聲紋能不能沿用舊的（不能的話，所有人要重建聲紋）。
2. **有沒有人超車**：搜尋最近一季的語音辨識與發言者分離評測，特別注意：
   - 中文會議的數字：AISHELL-4、AliMeeting 的發言者錯誤率；中文的字錯率（CER）。
   - 台灣國語、國台語混講的評測（目前完全沒有公開數字）。
   - 新服務或開源模型，例如 Deepgram、AssemblyAI、Speechmatics、Gladia、OpenAI、Google、阿里 FunASR、NVIDIA、DiariZen、3D-Speaker 等。不限這幾家。
3. **pyannoteAI 開放個人帳號了嗎**：目前只讓公司或學校信箱註冊。開放之後，把 `references/credentials.md` 裡「先問有沒有公司或學校信箱」那段拿掉。
4. **ElevenLabs 的設定指令還能用嗎**：`npx -y @elevenlabs/cli@latest onboard init` 還存在、流程有沒有改（只看說明或 `--help`，不要真的建金鑰）。
5. **功能有沒有變**：ElevenLabs 的 `use_speaker_library`（目前文件沒寫怎麼登記發言者）有沒有補上文件；如果能用，可能可以省掉 pyannoteAI 這一家。

## 判斷標準

換掉目前的選擇要同時符合：

- 中文會議的**公開數字**明顯比較好（同一組資料、同樣的評分條件），不是廠商的相對宣稱。
- 功能不少：字級時間、分發言者、常用詞（轉文字）；跨會議用聲紋認人（發言者）。
- 價格差距在可以接受的範圍，或品質好到值得。

只有廠商宣稱、沒有可比的數字時，不換，列為「值得實測」。

## 產出

- **沒有更好的**：在這份文件的「目前的選擇」標題更新檢查日期；`scripts/meeting.py` 的 `REVIEWED` 改成今天。
- **有更好的或值得實測的**：開一個 GitHub issue，寫清楚：比較表（附來源連結）、建議怎麼換、實測計畫與預估花費。不要直接改程式。
