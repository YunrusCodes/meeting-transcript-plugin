#!/usr/bin/env python3
"""Call the user's own Antigravity (the `agy` CLI, signed in with their Google account) from another agent.

Standard library only (plus ffprobe for `listen`).

  agy_call.py check                              is agy installed and signed in; which models
  agy_call.py ask PROMPT|@FILE [--cwd D] [--model M] [--timeout 10m] [--continue ID]
                                                 one headless turn; prints the JSON envelope's essentials
  agy_call.py listen AUDIO --out DIR [--model M] [--part-minutes 5] [--timeout 60m]
                                                 Antigravity listens to the whole recording and writes
                                                 DIR/partNN.json; this script checks them, asks again for
                                                 missing parts in the same conversation, and merges them
                                                 into DIR/words.json (the meeting-transcript import format)
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

DEFAULT_MODEL = "gemini-4-neon-high"   # the model tested on 2026-12-16 (12/03 meeting, 27 min)
TEXT = {"text": True, "encoding": "utf-8", "errors": "replace"}


def out(obj):
    print(json.dumps(obj, ensure_ascii=False, indent=1))


def find_agy():
    p = shutil.which("agy")
    if p:
        return p
    for c in (Path(os.environ.get("LOCALAPPDATA", "")) / "agy" / "bin" / "agy.exe",
              Path.home() / ".local" / "bin" / "agy", Path("/usr/local/bin/agy")):
        if c.exists():
            return str(c)
    return None


def need_agy():
    agy = find_agy()
    if not agy:
        out({"ok": False, "why": "找不到 agy（Antigravity CLI）",
             "install": {"windows": "irm https://antigravity.google/cli/install.ps1 | iex",
                         "mac_linux": "見 https://antigravity.google/docs/install"},
             "note": "安裝程式約 300 MB；裝好後跑 agy login（跟 Antigravity 桌面版共用登入）"})
        sys.exit(1)
    return agy


def cmd_check(args):
    agy = need_agy()
    v = subprocess.run([agy, "--version"], capture_output=True, **TEXT)
    s = subprocess.run([agy, "login", "--status"], capture_output=True, **TEXT)
    report = {"agy": agy, "version": v.stdout.strip(), "signed_in": s.returncode == 0}
    if s.returncode == 0:
        m = re.search(r"Signed in as (.+)", s.stdout)
        report["account"] = "已登入" if m else s.stdout.strip()[:80]   # do not echo the address back
        mm = subprocess.run([agy, "models"], capture_output=True, **TEXT)
        report["models"] = [l.split("\t")[0] for l in mm.stdout.splitlines() if "\t" in l]
    else:
        report["next"] = "請使用者自己在終端機跑 agy login（會開瀏覽器用 Google 帳號登入），或先登入 Antigravity 桌面版"
    out(report)


def run_agy(prompt, cwd, model=None, timeout="10m", conversation=None, log=None):
    agy = need_agy()
    cmd = [agy, "-p", prompt, "--output-format", "json", "--print-timeout", timeout]
    if model:
        cmd += ["--model", model]
    if conversation:
        cmd += ["--conversation", conversation]
    t0 = time.time()
    r = subprocess.run(cmd, cwd=cwd, capture_output=True, stdin=subprocess.DEVNULL, **TEXT)
    if log:
        Path(log).write_text(r.stdout + "\n--- stderr ---\n" + r.stderr, "utf-8")
    try:
        env = json.loads(r.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        env = {"status": "INVALID", "error": (r.stderr or r.stdout)[-800:]}
    env["exit_code"] = r.returncode
    env["wall_seconds"] = round(time.time() - t0, 1)
    env["stderr_tail"] = r.stderr.strip()[-600:]
    return env


def cmd_ask(args):
    prompt = Path(args.prompt[1:]).read_text("utf-8") if args.prompt.startswith("@") else args.prompt
    env = run_agy(prompt, args.cwd or os.getcwd(), args.model, args.timeout, args.cont)
    out({k: env.get(k) for k in ("status", "conversation_id", "response", "error", "duration_seconds",
                                  "usage", "exit_code", "stderr_tail")})


# ---------- listen ----------

def duration(audio: Path) -> float:
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(audio)],
                       capture_output=True, **TEXT)
    try:
        return float(r.stdout.strip())
    except ValueError:
        sys.exit(f"讀不到音檔長度（ffprobe）：{r.stderr.strip()[:300]}")


def windows(total: float, minutes: float):
    step, out_, s = minutes * 60, [], 0.0
    while s < total - 1:
        out_.append((s, min(total, s + step)))
        s += step
    return out_


def fmt(t):
    return f"{int(t // 60):02d}:{int(t % 60):02d}"


PROMPT = """請直接聽這個音檔：{audio}（長度 {length}，會議錄音）。不要呼叫任何轉錄 API、不要用金鑰、不要安裝套件或本機模型、不要用任何 skill。

把整場照實際說的話逐字寫下來，分成下面這些時段，每個時段寫一個檔案，放在目前的資料夾（{out}）：
{windows}

每個檔案是 JSON：{{"words": [{{"text": "一小段話", "start": 秒數, "end": 秒數, "speaker": "S1"}}]}}
- 逐字照說的寫：不要摘要、不要修飾、不要省略口頭禪和重複；聽不清楚就照聽到的寫，不要自己補。
- 每筆不超過 10 秒。start、end 是從整個音檔開頭算的秒數（不是從時段開頭），寫到小數一位，一路往後。
- speaker 用 S1、S2…，整場同一個人永遠用同一個代號（不同檔案之間也一樣）；不要猜名字。
- 明顯是旁邊其他人的閒聊、不是會議發言的可以略過。
- 只寫在目前的資料夾裡。寫入被擋下就停下來說明，不要繞過沙箱。

全部寫完後，只回答：每個檔案的筆數、你略過的時段、你覺得沒把握的地方（例如台語、搶話、太小聲）。"""

RETRY = """還缺這些檔案或檔案有問題，請照同樣的規則（從整個音檔開頭算秒數、同一個人用同一個代號）重寫：
{problems}
寫完只回答每個檔案的筆數。"""


def check_part(path: Path, start: float, end: float):
    """Returns (items, problem or None)."""
    if not path.exists():
        return [], "沒有這個檔案"
    try:
        data = json.loads(path.read_text("utf-8-sig"))
    except ValueError as e:
        return [], f"不是正確的 JSON：{e}"
    items = data.get("words", []) if isinstance(data, dict) else data
    good, last = [], -1.0
    for w in items:
        try:
            s, e, t = float(w["start"]), float(w["end"]), str(w["text"]).strip()
        except (KeyError, TypeError, ValueError):
            return [], "有一筆缺 text、start 或 end"
        if t:
            good.append({"text": t, "start": round(s, 2), "end": round(max(e, s), 2),
                         "speaker": str(w.get("speaker") or "S1")})
    if not good:
        return [], "是空的"
    lo, hi = min(w["start"] for w in good), max(w["end"] for w in good)
    if hi < start - 30 or lo > end + 30:
        return [], f"時間 {fmt(lo)}–{fmt(hi)} 不在這個時段裡（可能用了從時段開頭算的秒數）"
    return good, None


def cmd_listen(args):
    audio = Path(args.audio).resolve()
    if not audio.exists():
        sys.exit(f"找不到音檔：{audio}")
    outdir = Path(args.out).resolve()
    outdir.mkdir(parents=True, exist_ok=True)
    total = duration(audio)
    wins = windows(total, args.part_minutes)
    names = [f"part{i + 1:02d}.json" for i in range(len(wins))]
    state_f = outdir / "agy-state.json"
    state = json.loads(state_f.read_text("utf-8")) if state_f.exists() else {}

    def problems():
        res = {}
        for n, (s, e) in zip(names, wins):
            _, p = check_part(outdir / n, s, e)
            if p:
                res[n] = f"{n}（{fmt(s)}–{fmt(e)}）：{p}"
        return res

    runs = state.get("runs", [])
    todo = problems()
    attempt, last_reply = 0, ""
    while todo and attempt <= args.retries:
        if not state.get("conversation_id") or attempt == 0 and len(todo) == len(names):
            prompt = PROMPT.format(audio=audio, length=fmt(total), out=outdir,
                                   windows="\n".join(f"- {n}：{fmt(s)}–{fmt(e)}" for n, (s, e) in zip(names, wins)))
            env = run_agy(prompt, outdir, args.model, args.timeout, None, outdir / f"agy-run{len(runs) + 1}.log")
        else:
            env = run_agy(RETRY.format(problems="\n".join(todo.values())), outdir, args.model, args.timeout,
                          state["conversation_id"], outdir / f"agy-run{len(runs) + 1}.log")
        runs.append({k: env.get(k) for k in ("status", "conversation_id", "duration_seconds", "wall_seconds",
                                              "exit_code", "usage")})
        if env.get("conversation_id"):
            state["conversation_id"] = env["conversation_id"]
        state["runs"] = runs
        state_f.write_text(json.dumps(state, ensure_ascii=False, indent=1), "utf-8")
        if env.get("status") != "SUCCESS":
            out({"ok": False, "why": f"agy 沒有成功（{env.get('status')}）", "error": env.get("error"),
                 "stderr_tail": env.get("stderr_tail"), "runs": runs})
            sys.exit(1)
        attempt += 1
        todo = problems()
        last_reply = env.get("response", "")

    words = []
    for n, (s, e) in zip(names, wins):
        items, _ = check_part(outdir / n, s, e)
        words += items
    words.sort(key=lambda w: (w["start"], w["end"]))
    (outdir / "words.json").write_text(json.dumps({"language": args.language, "words": words},
                                                  ensure_ascii=False, indent=1), "utf-8")
    back = sum(1 for a, b in zip(words, words[1:]) if b["start"] < a["start"] - 2)
    report = {
        "ok": not todo,
        "words_file": str(outdir / "words.json"),
        "segments": len(words),
        "speakers": sorted({w["speaker"] for w in words}),
        "audio_length": fmt(total),
        "covered": f"{fmt(words[0]['start'])}–{fmt(words[-1]['end'])}" if words else None,
        "gap_at_end_seconds": round(total - words[-1]["end"], 1) if words else None,
        "longest_segment_seconds": round(max((w["end"] - w["start"] for w in words), default=0), 1),
        "time_jumps_back": back,
        "missing_parts": list(todo.values()),
        "agy_minutes": round(sum(r.get("wall_seconds") or 0 for r in runs) / 60, 1),
        "agy_reply": last_reply[-1200:],
        "conversation_id": state.get("conversation_id"),
    }
    out(report)
    sys.exit(0 if report["ok"] else 2)


def main():
    if os.name == "nt":
        sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="Call the user's Antigravity (agy CLI) from another agent")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("check").set_defaults(fn=cmd_check)
    p = sub.add_parser("ask")
    p.add_argument("prompt", help="提示文字，或 @檔案路徑")
    p.add_argument("--cwd"); p.add_argument("--model"); p.add_argument("--timeout", default="10m")
    p.add_argument("--continue", dest="cont", help="接續同一個 conversation_id")
    p.set_defaults(fn=cmd_ask)
    p = sub.add_parser("listen")
    p.add_argument("audio"); p.add_argument("--out", required=True)
    p.add_argument("--model", default=DEFAULT_MODEL)
    p.add_argument("--part-minutes", type=float, default=5)
    p.add_argument("--timeout", default="60m")
    p.add_argument("--retries", type=int, default=2)
    p.add_argument("--language", default="zh")
    p.set_defaults(fn=cmd_listen)
    args = ap.parse_args()
    args.fn(args)


if __name__ == "__main__":
    main()
