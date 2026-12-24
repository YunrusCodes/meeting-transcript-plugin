#!/usr/bin/env python3
"""Meeting transcripts: ElevenLabs Scribe for the words, pyannoteAI for who spoke.

Standard library only, plus ffmpeg/ffprobe, so the same script runs under Claude Code and Codex.
Every network call that costs money is behind a subcommand the agent runs only after the user agreed.

  meeting.py check                      keys and tools (free calls only)
  meeting.py probe AUDIO                duration, recording date, cost estimate in ElevenLabs credits (reads the plan; never charges)
  meeting.py transcribe AUDIO --date D --title T [--speakers N] [--language L] [--engine elevenlabs|gemini|both] [--words FILE]
  meeting.py second MEETING_ID [--words FILE] [--estimate]   add a second transcript (Gemini or a file) and compare
  meeting.py cut AUDIO --out DIR [--minutes 5]   small MP3 pieces for a model that listens itself
  meeting.py merge-parts DIR   join that model's partNN.json into one words.json, with real times
  meeting.py errata MEETING_ID FILE|-   apply corrections copied from the transcript page
  meeting.py enroll MEETING_ID          make voiceprints for speakers named in that meeting
  meeting.py identify MEETING_ID [--estimate]   match voiceprints against an already transcribed meeting
  meeting.py setup [--env PATH]         a window: choose the transcription service, then its keys, step by step
  meeting.py setkey elevenlabs|gemini|pyannote  the same window, one key only
  meeting.py serve [MEETING_ID]         the local page server for this library (reuses one only if it serves this library)
  meeting.py render MEETING_ID          rebuild the transcript page
  meeting.py set-summary MEETING_ID FILE|-   save the meeting summary (written by the agent) and rebuild the page
  meeting.py list                       meetings in the library
  meeting.py fetch URL [--name N]       download a recording the user linked into <library>/inbox (cloud sessions)
"""
import argparse
import array
import bisect
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import datetime, timezone
from pathlib import Path

EL = "https://api.elevenlabs.io/v1"
PA = "https://api.pyannote.ai/v1"
STT_MODEL = "scribe_v3"          # newest batch Scribe; same price as v2, fewer errors
PA_MODEL = "precision-3"         # voiceprints only match within the same model
# ElevenLabs bills speech-to-text in account credits, and how many per hour depends on the plan.
# Measured 2026-12-11 on the same 27.1-minute file: free plan 903 credits, pay-as-you-go 248 credits.
EL_CREDITS_PER_HOUR = {"free": 2000, "payg": 550}
KEYTERMS_FACTOR = 1.25           # keyterm prompting: +US$0.05 on US$0.20/hour in the API price list
CREDITS_SETTLE_SECONDS = 90      # the account's usage counter updates a little after the response
PA_EUR_PER_HOUR = 0.112          # pyannoteAI Developer plan, precision-3
VOICEPRINT_EUR = 0.015           # unlabeled on the pricing page; best reading
MATCH_THRESHOLD = 50             # pyannoteAI's suggested starting point (0-100)
VERSION = "27"                 # set by tools/stamp_version.py; check prints it
REVIEWED = "2026-12-08"           # last check for better models (references/review.md)
REVIEW_EVERY_DAYS = 120
LOW_LOGPROB = -1.0               # below this (p < 0.37) a word is marked as unsure
SKILL_DIR = Path(__file__).resolve().parent.parent
TEXT = {"text": True, "encoding": "utf-8", "errors": "replace"}  # ffmpeg speaks UTF-8; Windows defaults to cp950 etc.
CHINESE = {"zh", "zho", "chi", "cmn", "yue", "zh-tw", "zh-cn"}


def die(msg: str, code: int = 1):
    print(msg, file=sys.stderr)
    sys.exit(code)


def out(obj):
    print(json.dumps(obj, ensure_ascii=False, indent=1))


# ---------- library ----------

ARGS = None                      # parsed command line, so load_dotenv() can also read <library>/../.env
KNOWN = Path.home() / ".meeting-transcript" / "libraries.txt"   # libraries used on this computer (paths only)


def lib_path(args) -> Path:
    """Where the library is, without creating it: --library, then $MEETING_LIBRARY, then ./meeting-library."""
    return Path(getattr(args, "library", None) or os.environ.get("MEETING_LIBRARY") or "meeting-library").resolve()


def lib_explicit(args) -> bool:
    return bool(getattr(args, "library", None) or os.environ.get("MEETING_LIBRARY"))


def lib_chosen(args) -> bool:
    """The user picked this library: named it, or a real one is already in the current folder.
    An empty one inside a program folder (left there by an earlier version) does not count."""
    lib = lib_path(args)
    return lib_explicit(args) or (lib.exists() and (not app_folder(Path.cwd()) or is_library(lib)))


def app_folder(p: Path) -> bool:
    """A program's own install or config folder. An agent app opened with no workspace (e.g. Antigravity)
    runs commands there; a library must not be created in it."""
    s = str(p).replace("\\", "/").lower() + "/"
    return p == Path(p.anchor) or any(m in s for m in (
        "/program files", "/appdata/", "/windows/", "/.gemini/", "/.codex/", "/.claude/", "/applications/"))


def is_library(p: Path) -> bool:
    m = p / "meetings"
    return m.is_dir() and ((m / "library-id.txt").exists() or (p / "speakers.json").exists()
                           or any(x.is_dir() for x in m.iterdir()))


def find_libraries() -> list:
    """Existing libraries: the ones used before on this computer, then a shallow look in the usual folders."""
    home, seen, found = Path.home(), set(), []

    def add(p: Path):
        try:
            p = p.resolve()
            if p in seen or not is_library(p):
                return
        except OSError:
            return
        seen.add(p)
        found.append({"path": str(p), "meetings": sum(1 for x in (p / "meetings").iterdir() if x.is_dir()),
                      "env": (p.parent / ".env").exists()})

    try:
        for line in KNOWN.read_text("utf-8").splitlines():
            if line.strip():
                add(Path(line.strip()))
    except OSError:
        pass
    roots = [(Path.cwd(), 1), (home, 1)]
    for name in ("Desktop", "Documents", "桌面", "文件"):
        roots += [(home / name, 2)] + [(d / name, 2) for d in home.glob("OneDrive*")]
    for root, depth in roots:
        level = [root]
        for _ in range(depth + 1):
            nxt = []
            for d in level:
                add(d)
                try:
                    nxt += [c for c in d.iterdir() if c.is_dir() and not c.name.startswith((".", "$"))][:200]
                except OSError:
                    pass
            level = nxt
    return found


def remember(lib: Path):
    if app_folder(lib):   # temp and scratch folders are not worth offering later
        return
    try:
        known = KNOWN.read_text("utf-8").splitlines() if KNOWN.exists() else []
        if str(lib) not in known:
            KNOWN.parent.mkdir(parents=True, exist_ok=True)
            KNOWN.write_text("\n".join(known + [str(lib)]) + "\n", "utf-8")
    except OSError:
        pass


def library(args) -> Path:
    lib = lib_path(args)
    if not lib_chosen(args) and app_folder(Path.cwd()):
        found = find_libraries()
        die("目前的資料夾是程式自己的資料夾（沒有開工作資料夾），不在這裡建會議庫。"
            + ("這台電腦上已經有會議庫：" + "、".join(f["path"] for f in found) + "。用 --library 指定要用哪一個。"
               if found else "請使用者指定會議庫要放哪裡，再加 --library <路徑>。"))
    (lib / "meetings").mkdir(parents=True, exist_ok=True)
    ign = lib / ".gitignore"
    if not ign.exists() and git_top(lib):   # a library kept in git (cloud): don't commit originals or scratch files
        ign.write_text("# meeting-transcript: originals and scratch files stay out of git; each meeting keeps its own audio.mp3\n"
                       "inbox/\nenhanced/\n*.tmp\n", "utf-8")
    remember(lib)
    return lib


def read_json(p: Path, default):
    return json.loads(p.read_text("utf-8")) if p.exists() else default


def write_json(p: Path, obj):
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=1), "utf-8")
    tmp.replace(p)


def meeting_dir(lib: Path, mid: str) -> Path:
    d = lib / "meetings" / mid
    if not d.is_dir():
        die(f"找不到會議 {mid}。用 list 看有哪些會議。")
    return d


def people(lib: Path) -> dict:
    return read_json(lib / "speakers.json", {})


# ---------- keys and http ----------

def load_dotenv():
    """`elevenlabs onboard init` writes the key to the project's .env; read it without a dependency."""
    files = [Path.cwd() / ".env", Path.cwd().parent / ".env"]
    if ARGS is not None and lib_chosen(ARGS):
        files.append(lib_path(ARGS).parent / ".env")   # setup saves keys next to the library
    for f in dict.fromkeys(files):
        if f.exists():
            for line in f.read_text("utf-8").splitlines():
                m = re.match(r"\s*(?:export\s+)?([A-Z_][A-Z0-9_]*)\s*=\s*(.*)\s*$", line)
                if m and m.group(1) not in os.environ:
                    os.environ[m.group(1)] = m.group(2).strip().strip("'\"")


def auth(name: str, header: str, prefix: str = "") -> dict:
    """The key's header. With no key set in the cloud, send no header at all: Claude Code's network secrets
    (and similar proxies) add the header to requests for that host, and a placeholder might be left in place.
    On a desktop a placeholder gets a clear 401 from the service."""
    k = os.environ.get(name)
    if k:
        return {header: prefix + k}
    return {} if cloud_env() else {header: prefix + "placeholder"}


HOSTS = {"elevenlabs": "api.elevenlabs.io", "gemini": "generativelanguage.googleapis.com",
         "pyannote": "api.pyannote.ai"}


def cloud_env():
    """None on a desktop; otherwise what kind of cloud or headless machine this is. There the user can't see a
    window or open localhost, files vanish when the session ends, and keys come from the environment's settings.
    MEETING_CLOUD=0 forces desktop behaviour, any other value forces cloud."""
    e = os.environ
    if e.get("MEETING_CLOUD"):
        return None if e["MEETING_CLOUD"] in ("0", "false", "no") else "cloud"
    if e.get("CLAUDE_CODE_REMOTE", "").lower() == "true":   # Claude Code on the web / cloud sessions
        return "claude-cloud"
    if e.get("CODESPACES", "").lower() == "true":
        return "codespaces"
    if sys.platform.startswith("linux") and not (e.get("DISPLAY") or e.get("WAYLAND_DISPLAY")):
        # 2026-12-16: a Codex cloud task had a desktop the user watched in its Desktop panel, but the agent's shell
        # had no DISPLAY, so the setup window "could not be shown". Use the X server that is running there.
        x = sorted(Path("/tmp/.X11-unix").glob("X[0-9]*")) if Path("/tmp/.X11-unix").is_dir() else []
        if x:
            e["DISPLAY"] = ":" + x[0].name[1:]
            if not e.get("XAUTHORITY") and not (Path.home() / ".Xauthority").exists():
                a = find_xauth(e["DISPLAY"])
                if a:
                    e["XAUTHORITY"] = a
            return "cloud-desktop"
        return "headless"   # a container with no desktop at all
    return None


def find_xauth(display: str):
    """The desktop's X cookie. 2026-12-16: in a Codex cloud task the agent's shell had no XAUTHORITY and no
    ~/.Xauthority, so the desktop refused the window ("Authorization required, but no authorization protocol
    specified"). Look where the desktop's own processes keep it: the X server's -auth argument, then the
    XAUTHORITY of any process on that display, then the usual files."""
    found = []
    for proc in Path("/proc").glob("[0-9]*"):
        try:
            args = (proc / "cmdline").read_bytes().split(b"\0")
        except OSError:
            continue
        if b"-auth" in args:
            i = args.index(b"-auth")
            if i + 1 < len(args):
                found.append(args[i + 1].decode(errors="replace"))
        try:
            env = dict(v.split(b"=", 1) for v in (proc / "environ").read_bytes().split(b"\0") if b"=" in v)
        except OSError:
            continue
        if env.get(b"XAUTHORITY") and env.get(b"DISPLAY", b"").decode(errors="replace").split(".")[0] == display:
            found.append(env[b"XAUTHORITY"].decode(errors="replace"))
    found += [str(f) for pat in ("/tmp/xvfb-run.*/Xauthority", "/tmp/.X*-auth*", "/run/user/*/gdm/Xauthority",
                                 "/home/*/.Xauthority", "/root/.Xauthority") for f in sorted(Path("/").glob(pat[1:]))]
    for f in found:
        try:
            if Path(f).is_file() and os.access(f, os.R_OK):
                return f
        except OSError:
            continue
    return None


CJK_FONTS = ("Microsoft JhengHei UI", "Microsoft JhengHei", "PingFang TC", "Heiti TC", "Noto Sans CJK TC",
             "Noto Sans TC", "Noto Sans CJK SC", "Noto Sans CJK JP", "Source Han Sans TC", "Source Han Sans SC",
             "WenQuanYi Micro Hei", "WenQuanYi Zen Hei", "AR PL UMing TW", "Droid Sans Fallback")


def cjk_font(root):
    """A font that has Chinese glyphs. Cloud machines often have none: Tk then draws empty labels and buttons
    (seen 2026-12-16 in a Codex cloud desktop)."""
    import tkinter.font
    fams = set(tkinter.font.families(root))
    return next((f for f in CJK_FONTS if f in fams), None)


def proxy_blocked(status, body) -> bool:
    """The environment's proxy refused to connect to the host (not on its allow list); not a key problem."""
    return status == 0 and b"Tunnel connection failed" in body


def git_top(p: Path):
    """The git repo holding p (the way a cloud library survives the session), or None."""
    try:
        r = subprocess.run(["git", "-C", str(p), "rev-parse", "--show-toplevel"], capture_output=True, **TEXT)
    except OSError:
        return None
    return Path(r.stdout.strip()) if r.returncode == 0 and r.stdout.strip() else None


def http(method, url, headers=None, body=None, timeout=60):
    req = urllib.request.Request(url, data=body, method=method, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()
    except urllib.error.URLError as e:
        return 0, str(e.reason).encode()


def el_headers():
    return auth("ELEVENLABS_API_KEY", "xi-api-key")


def pa_headers():
    return {**auth("PYANNOTE_API_KEY", "Authorization", "Bearer "), "Content-Type": "application/json"}


def api_error(service, status, body) -> str:
    text = body.decode("utf-8", "replace")[:500]
    if status in (401, 403):
        return f"{service} 拒絕了金鑰（HTTP {status}）。金鑰沒設定、打錯，或權限不夠。{text}"
    if proxy_blocked(status, body):
        return (f"環境的網路代理沒有放行 {service}（{text}）。這不是金鑰的問題：請使用者在環境設定的網路存取"
                f"加上 {'、'.join(HOSTS.values())}，或改成完整網路（約一分鐘後生效，不行再開新的 session）。")
    if status == 0:
        return f"連不到 {service}：{text}。可能是網路被環境擋住。"
    return f"{service} 回傳錯誤（HTTP {status}）：{text}"


# ---------- audio ----------

SHARED_BIN = Path.home() / ".meeting-transcript" / "bin"   # share-ffmpeg puts a copy here, one per computer


def winget_folders():
    """winget: per-user under LOCALAPPDATA, machine-wide (--scope machine) under Program Files."""
    local = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
    progfiles = Path(os.environ.get("ProgramFiles", r"C:\Program Files"))
    return local / "Microsoft" / "WinGet", progfiles / "WinGet"


def winget_blocked() -> bool:
    """A sandbox keeps us out of winget's folder. Codex on Windows lets its sandbox user read the rest of
    LOCALAPPDATA, but winget's folder does not inherit those permissions (checked 2026-12-24)."""
    if os.name != "nt":
        return False
    for winget in winget_folders():
        try:
            os.listdir(winget)
        except PermissionError:
            return True
        except OSError:
            pass
    return False


def ffmpeg_candidates():
    """Folders where ffmpeg is often installed but not on PATH (e.g. winget installs seen only by new shells,
    or an agent sandbox with a shorter PATH). FFMPEG_DIR wins when set."""
    if os.environ.get("FFMPEG_DIR"):
        yield Path(os.environ["FFMPEG_DIR"])
    if os.name != "nt":
        yield from (Path("/opt/homebrew/bin"), Path("/usr/local/bin"), Path("/usr/bin"))
        return
    progfiles = Path(os.environ.get("ProgramFiles", r"C:\Program Files"))
    for winget in winget_folders():
        yield winget / "Links"
        try:  # agent sandboxes (e.g. Codex on Windows) may deny reading these folders
            yield from sorted((winget / "Packages").glob("*FFmpeg*/*/bin"), reverse=True)
            yield from sorted((winget / "Packages").glob("*FFmpeg*/bin"), reverse=True)
        except OSError:
            pass
    for base in (progfiles, "C:\\"):
        yield Path(base) / "ffmpeg" / "bin"
    yield Path.home() / "scoop" / "shims"
    yield Path(os.environ.get("ProgramData", r"C:\ProgramData")) / "chocolatey" / "bin"
    yield SHARED_BIN   # last: outside a sandbox the installed one is used, and it gets updates


def find_ffmpeg():
    """Folder holding ffmpeg and ffprobe; puts it on PATH for our subprocesses when it wasn't there."""
    if shutil.which("ffmpeg") and shutil.which("ffprobe"):
        return str(Path(shutil.which("ffmpeg")).parent)
    exe = ".exe" if os.name == "nt" else ""
    for d in ffmpeg_candidates():
        try:
            found = (d / f"ffmpeg{exe}").is_file() and (d / f"ffprobe{exe}").is_file()
        except OSError:  # no permission to look there
            continue
        if found:
            os.environ["PATH"] = f"{d}{os.pathsep}{os.environ.get('PATH', '')}"
            return str(d)
    return None


FFMPEG_BLOCKED = ("AI 工具的沙箱讀不到 winget 的資料夾，ffmpeg 可能已經裝在裡面。不要下載、不要重裝：先問使用者可不可以複製一份"
                  "（約 300 MB，每台電腦只要一次），同意後在沙箱外跑 $MT share-ffmpeg，再回沙箱裡跑 check")


def need_ffmpeg():
    if not find_ffmpeg():
        if winget_blocked():
            die("找不到 ffmpeg。" + FFMPEG_BLOCKED)
        die("需要 ffmpeg（PATH 和常見的安裝位置都找不到）。macOS：brew install ffmpeg；"
            "Windows：winget install Gyan.FFmpeg；Linux：apt-get install ffmpeg。"
            "已經裝在別的地方：設環境變數 FFMPEG_DIR=<ffmpeg.exe 所在的資料夾>")


def cmd_share_ffmpeg(args):
    """Copy the installed ffmpeg/ffprobe to SHARED_BIN, which a sandbox can read. Run outside the sandbox."""
    src = find_ffmpeg()
    if not src:
        need_ffmpeg()
    src = Path(src)
    if src.resolve() == SHARED_BIN.resolve():
        out({"dir": str(SHARED_BIN), "copied": False, "note": "已經在用這一份"})
        return
    exe = ".exe" if os.name == "nt" else ""
    files = [(src / f"{n}{exe}").resolve() for n in ("ffmpeg", "ffprobe")]   # resolve: winget's Links are symlinks
    size = sum(f.stat().st_size for f in files)
    try:
        SHARED_BIN.mkdir(parents=True, exist_ok=True)
        if shutil.disk_usage(SHARED_BIN).free < size + (500 << 20):
            die(f"磁碟空間不夠：要複製 {size / 1e6:.0f} MB，還要留 500 MB")
        for f, name in zip(files, ("ffmpeg", "ffprobe")):
            tmp = SHARED_BIN / f"{name}{exe}.tmp"
            try:
                shutil.copyfile(f, tmp)
                tmp.chmod(0o755)
                tmp.replace(SHARED_BIN / f"{name}{exe}")
            finally:
                tmp.unlink(missing_ok=True)
    except OSError as e:
        die(f"複製到 {SHARED_BIN} 失敗：{e}。這個指令要在沙箱外跑")
    out({"dir": str(SHARED_BIN), "copied": True, "from": str(src), "mb": round(size / 1e6)})


def ffprobe(path: Path) -> dict:
    r = subprocess.run(["ffprobe", "-v", "quiet", "-print_format", "json", "-show_format", str(path)],
                       capture_output=True, **TEXT)
    if r.returncode:
        die(f"讀不了這個檔案：{path}")
    return json.loads(r.stdout).get("format", {})


def audio_file(d: Path) -> Path:
    """The meeting's audio. Meetings made before MP3 keep their .m4a so its hash, and the STT result
    reused by it, stay the same (a new file would mean paying for the transcription again)."""
    old = d / "audio.m4a"
    return old if old.exists() else d / "audio.mp3"


# Audio clean-up before transcribing, each step only when the user agrees.
# denoise: cut rumble under 90 Hz and lower steady background noise.
# boost: lift quiet and distant voices, then set the whole file to normal speech loudness.
# Both together were tried on two phone memos (speech at -46 and -37.5 dB): Scribe had returned
# "或或或…" for ~70% of one; after both steps almost every part transcribed. Each step alone is untested.
ENHANCE = {"denoise": "highpass=f=90,afftdn=nr=12:nf=-50:tn=1",
           "boost": "dynaudnorm=f=250:g=15:p=0.9:m=30,loudnorm=I=-18:TP=-1.5:LRA=11"}
QUIET_DB = -30  # speech level below this: suggest boosting (clear speech is about -20 dB here)
NOISY_DB = 10   # speech less than this above the background: suggest denoising
# Measured: memos that failed or needed help -46/5.6 and -37.5/13.1; recordings that transcribed
# fine as they were -21/15.1, -21/12.4, -19/17.3, -25/18.1 (speech dB / gap dB).


def to_mp3(src: Path, dst: Path, steps=()):
    # One small file for STT, pyannote and the page's player. MP3, because artifacts only clear
    # MP3/WAV audio for sharing; 48 kbps mono is ~22 MB an hour, under an artifact's 32 MiB per file.
    chain = ",".join(ENHANCE[s] for s in ("denoise", "boost") if s in steps)
    r = subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(src), "-vn",
                        *(["-af", chain] if chain else []), "-ac", "1", "-ar", "24000",
                        "-c:a", "libmp3lame", "-b:a", "48k", str(dst)], capture_output=True, **TEXT)
    if r.returncode:
        die(f"轉檔失敗：{r.stderr[-500:]}")


def assess(path: Path) -> dict:
    """Speech level (loud half-seconds), background level (quiet half-seconds) and what to suggest."""
    r = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-i", str(path), "-vn", "-ac", "1", "-af",
                        "aresample=8000,asetnsamples=n=4000,astats=metadata=1:reset=1,"
                        "ametadata=print:key=lavfi.astats.Overall.RMS_level:file=-", "-f", "null", "-"],
                       capture_output=True, **TEXT)
    v = sorted(float(x) for x in re.findall(r"RMS_level=(-?[\d.]+)", r.stdout))
    if len(v) < 4:
        return {"speech_db": None, "background_db": None, "gap_db": None, "suggest": []}
    speech, background = v[int(0.9 * (len(v) - 1))], v[int(0.1 * (len(v) - 1))]
    gap = speech - background
    suggest = [s for s, need in (("boost", speech < QUIET_DB), ("denoise", gap < NOISY_DB)) if need]
    return {"speech_db": round(speech, 1), "background_db": round(background, 1), "gap_db": round(gap, 1),
            "suggest": suggest}


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def el_account():
    """(plan, credits used, credit limit) of the ElevenLabs account, or (None, None, None) when the key
    can't read the account (a key limited to speech-to-text)."""
    s, b = http("GET", f"{EL}/user/subscription", el_headers(), timeout=20)
    if s != 200:
        return None, None, None
    try:
        sub = json.loads(b)
        return sub.get("tier"), int(sub.get("character_count") or 0), int(sub.get("character_limit") or 0)
    except (ValueError, TypeError):
        return None, None, None


def el_credits_used():
    """Credits used on the ElevenLabs account so far, or None when the key can't read the account."""
    return el_account()[1]


def el_charge_since(before):
    """Credits charged since `before`; the counter lags, so wait up to CREDITS_SETTLE_SECONDS for it to move.
    None when the account can't be read or the counter hasn't moved yet."""
    if before is None:
        return None
    deadline = time.time() + CREDITS_SETTLE_SECONDS
    while True:
        after = el_credits_used()
        if after is None:
            return None
        if after > before:
            return after - before
        if time.time() >= deadline:
            return None
        time.sleep(5)


def estimate(hours: float, keyterms: bool, voiceprints_new: int = 0, plan=None, credits_left=None) -> dict:
    rate = EL_CREDITS_PER_HOUR.get(plan)
    el = {"plan": plan}
    if rate:
        el["credits"] = math.ceil(hours * rate * (KEYTERMS_FACTOR if keyterms else 1))
        if credits_left is not None:
            el["credits_left"] = credits_left
            el["enough"] = credits_left >= el["credits"]
    else:
        el["credits"] = None
        el["note"] = (f"{plan} 方案每小時扣多少 credits 還沒實測過，轉完會回報實扣" if plan else
                      "金鑰讀不到帳戶方案，無法估 credits；轉完看 ElevenLabs 帳戶的用量")
    eur = max(hours, 20 / 3600) * PA_EUR_PER_HOUR + voiceprints_new * VOICEPRINT_EUR
    return {"elevenlabs": el, "pyannote_eur": round(eur, 3), "per_new_voiceprint_eur": VOICEPRINT_EUR}


# ---------- commands ----------

def cmd_check(args):
    load_dotenv()
    ff = find_ffmpeg()
    report = {"ffmpeg": {"ok": True, "dir": ff} if ff else
              {"ok": False, "why": "沙箱讀不到 winget 的資料夾", "install": FFMPEG_BLOCKED} if winget_blocked() else
              {"ok": False, "why": "PATH 和常見的安裝位置都找不到 ffmpeg／ffprobe",
               "install": ("Windows：winget install Gyan.FFmpeg；已經裝在別處就設 FFMPEG_DIR" if os.name == "nt" else
                           "macOS：brew install ffmpeg" if sys.platform == "darwin" else
                           "Linux／雲端：sudo apt-get install -y ffmpeg（雲端每個新 session 都要重裝，建議寫進環境的設定腳本）")}}
    cloud = cloud_env()
    age = (datetime.now().date() - datetime.fromisoformat(REVIEWED).date()).days
    if age > REVIEW_EVERY_DAYS:
        report["review_due"] = f"選用的模型 {age} 天沒有檢查了（上次 {REVIEWED}），可能有更好的；檢查方法見 references/review.md"
    s, b = http("GET", f"{EL}/user/subscription", el_headers(), timeout=20)
    if s == 200:
        sub = json.loads(b)
        report["elevenlabs"] = {"ok": True, "from": "env" if os.environ.get("ELEVENLABS_API_KEY") else "proxy",
                                "tier": sub.get("tier"),
                                "credits_left": (sub.get("character_limit") or 0) - (sub.get("character_count") or 0)}
    elif s == 401 and b"missing_permissions" in b:
        # A key limited to speech-to-text (what we recommend) can't read the account, but it is a real key.
        report["elevenlabs"] = {"ok": True, "from": "env" if os.environ.get("ELEVENLABS_API_KEY") else "proxy",
                                "credits_left": "unknown (key limited to speech-to-text)"}
    else:
        report["elevenlabs"] = {"ok": False, "why": api_error("ElevenLabs", s, b)}
    offline, reason = s == 0, b.decode("utf-8", "replace")
    eng = stt_engine(args)
    report["stt_engine"] = {"engine": eng, "label": ENGINES[eng],
                            "from": "MEETING_STT" if os.environ.get("MEETING_STT") in ENGINES else "default"}
    if os.environ.get("GEMINI_API_KEY") or eng in ("gemini", "both") or cloud:
        # in the cloud the proxy may add the key, so a placeholder is worth one free call
        g = key_status("gemini", os.environ.get("GEMINI_API_KEY") or ("proxy" if cloud else ""))
        report["gemini"] = ({"ok": True, "from": "env" if os.environ.get("GEMINI_API_KEY") else "proxy"} if g.get("ok")
                            else {"ok": False, "why": g.get("why") or ("金鑰被拒絕" if g.get("ok") is False else "連不上 Gemini")})
        if cloud and not os.environ.get("GEMINI_API_KEY") and g.get("ok") is False and eng not in ("gemini", "both"):
            del report["gemini"]   # nothing set and nothing asked for: don't report a missing optional key
    s, b = http("GET", f"{PA}/test", pa_headers(), timeout=20)
    report["pyannote"] = ({"ok": True, "from": "env" if os.environ.get("PYANNOTE_API_KEY") else "proxy"}
                          if s == 200 else {"ok": False, "why": api_error("pyannoteAI", s, b)})
    if offline and proxy_blocked(0, reason.encode()) and proxy_blocked(s, b):
        report = {"network": {"ok": False, "blocked_by_proxy": True,
                              "why": "環境的網路代理只放行允許清單上的網址，轉錄服務不在清單上",
                              "next": "先告訴使用者：這不是金鑰的問題。請使用者在這個雲端環境的設定裡，把網路存取改成允許 "
                                      + "、".join(HOSTS.values()) + "（或完整網路），約一分鐘後再跑 check（不行就開新的 session）；"
                                      "在那之前不要問其他設定"},
                  **report}
    elif offline and s == 0:   # neither service answered at all: the environment has no internet
        dns = "getaddrinfo" in reason or "Name or service" in reason or "nodename" in reason
        report = {"network": {"ok": False,
                              "why": ("查不到服務的網址（DNS），這個環境連不到外部網路" if dns else
                                      f"這個環境連不到外部網路（{reason[:120]}）"),
                              "next": "先告訴使用者網路被擋、金鑰還沒辦法驗證，請使用者讓這個 AI 工具可以連網"
                                      "（例如允許終端機或沙箱連網），再跑一次 check；在那之前不要問其他設定"},
                  **report}
    lib = lib_path(args)
    if lib_chosen(args):
        report["library"] = {"path": str(lib), "exists": lib.exists()}
        if lib.exists():
            remember(lib)
        if cloud:
            report["library"].update(cloud_library(lib))
    else:
        found = find_libraries()
        report["library"] = {"path": None, "default": str(lib), "found": found,
                             "next": ("這台電腦上已經有會議庫（found）。跑 $MT setup 時不要加 --library，設定視窗會列出來讓使用者選要不要沿用；"
                                      "看不到視窗、改在對話裡帶時，才先問使用者要不要沿用（found 列出位置、會議數、旁邊有沒有 .env）"
                                      if found else "還沒有會議庫，跑 $MT setup 讓使用者在視窗裡選；改在對話裡帶時，問使用者要放哪裡")
                             + ("。目前的資料夾是程式自己的資料夾（沒有開工作資料夾），不要把會議庫放在這裡或程式的暫存資料夾"
                                if app_folder(Path.cwd()) else "")}
        if cloud:
            report["library"].update(cloud_library(lib))
            report["library"]["next"] = ("雲端：session 結束後沒 push 的檔案都會消失。會議庫要放在這個 session 的私人 git repo 裡"
                                         "（預設就是這裡的 meeting-library/），每場做完先問使用者，再 commit＋push")
    if lib_chosen(args) and lib.exists() and voice_model_path(lib):
        report["voice_model"] = {"ok": True, "model": VOICE_MODEL}
    elif lib_chosen(args) and lib.exists():
        report["voice_model"] = {"ok": False, "why": "沒裝選用的聲紋比對模型，頁面上的發言者比對改用比較粗的平均音色；轉文字不受影響",
                                 "when": "第一場逐字稿做完、使用者在意發言者比對準不準時再提；第一次設定時不要問",
                                 "install": ["pip install sherpa-onnx  (約 20 MB)",
                                             f"下載 {VOICE_MODEL_URL}  (28 MB) 到 {lib / 'models'}"]}
    if not cloud:
        report["antigravity"] = antigravity_status()
    report["setup"] = setup_state(report, eng, cloud)
    if cloud:
        report = {"environment": cloud_steps(cloud), **report}
    out({"version": VERSION, **report})


def setup_state(report: dict, eng: str, cloud) -> dict:
    """Is everything the first transcription needs in place, and can a setup window be shown here."""
    missing = []
    if not report.get("library", {}).get("path"):
        missing.append("會議庫")
    usable = {"elevenlabs": report.get("elevenlabs", {}).get("ok"),
              "gemini": report.get("gemini", {}).get("ok"),
              "both": report.get("elevenlabs", {}).get("ok") and report.get("gemini", {}).get("ok"),
              "antigravity": report.get("antigravity", {}).get("ok")}
    if not usable.get(eng):
        missing.append("轉文字（" + ENGINES[eng] + "）")
    if speakers_choice() == "pyannote" and not report.get("pyannote", {}).get("ok"):
        missing.append("pyannoteAI 金鑰")
    if not report.get("ffmpeg", {}).get("ok"):
        missing.append("ffmpeg")
    return {"ready": not missing, "missing": missing, "speakers": speakers_choice(),
            "window": "ask-desktop" if cloud == "headless" else "no" if cloud in ("claude-cloud", "cloud") else "try",
            "next": "雲端、還沒看到桌面：先請使用者打開平台的桌面面板（Codex 雲端：對話右上角的「摘要」按鈕（分享按鈕右邊）→「雲端環境」底下的「桌面」，右半邊會出現雲端桌面），同一個回合接著就跑 $MT setup（不用等使用者回覆），它會等桌面出現（最多 3 分鐘）再開設定視窗，使用者在視窗裡貼金鑰。沒跑過 setup 不准說視窗開不了。視窗打開前你看不到它停在哪一頁，不要先說要按哪個按鈕，只說「照視窗上的按鈕走」（都設好時是「沿用」，還沒設好時是「開始」）。金鑰處理好之前不要請使用者上傳錄音。平台沒有桌面面板，才照 references/credentials.md 設 secrets（Codex 要開新的工作才生效，要跟使用者講清楚）" if cloud == "headless" else
                    "雲端、沒有桌面：照 SKILL.md 的「雲端 session」在對話裡帶" if cloud in ("claude-cloud", "cloud") else
                    "這個 session 第一次叫這個技能：跑 $MT setup 開設定視窗。視窗打開前你看不到它停在哪一頁，不要先說要按哪個按鈕，只說「照視窗上的按鈕走」（都設好時是「沿用」，還沒設好時是「開始」）"}


def cloud_library(lib: Path) -> dict:
    """Whether the library will outlive this cloud session: it has to sit in a git repo that gets pushed."""
    top = git_top(lib if lib.exists() else lib.parent)
    if not top:
        return {"in_git": False, "warn": "會議庫不在 git repo 裡，session 結束就會消失。改放進一個私人 git repo（--library 指到 repo 裡）"}
    info = {"in_git": True, "repo": str(top)}
    r = subprocess.run(["git", "-C", str(top), "remote", "get-url", "origin"], capture_output=True, **TEXT)
    info["remote"] = r.returncode == 0   # the URL itself is not printed: it may carry a token
    if not info["remote"]:
        info["warn_remote"] = "這個 repo 沒有遠端（origin），push 不出去，session 結束就會消失。請使用者給一個私人 repo"
    env = lib.parent / ".env"
    if subprocess.run(["git", "-C", str(top), "check-ignore", "-q", str(env)], capture_output=True).returncode != 0:
        info["warn_env"] = f"{env} 沒有被 .gitignore 排除。寫金鑰到那裡之前，先把 .env 加進 .gitignore，金鑰不能 commit"
    return info


def cloud_steps(kind: str) -> dict:
    """What differs in a cloud session; SKILL.md and references/credentials.md have the details."""
    if kind == "cloud-desktop":
        return {"cloud": kind,
                "desktop": "這台雲端機器有桌面，使用者在平台的桌面面板（Codex 的 Desktop）看得到：請使用者打開面板、等它連上，"
                           "再跑 $MT setup，視窗會開在那裡，使用者按下方的「取得控制權」操作",
                "keys": "在那個視窗裡貼的金鑰只在這次的工作裡有效，這次照樣可以用；要每次都能用，再照 references/credentials.md "
                        "設平台的 secrets",
                "audio": "錄音要先進到這台機器：使用者附加的檔案（太大傳不上來時見 SKILL.md 的「雲端 session」第 5 點，"
                         "用 $MT receive 開上傳網站，不要自己做）、私人 git repo，或下載連結（$MT fetch <網址>）",
                "page": "$MT serve 會把頁面開在雲端桌面的瀏覽器，使用者在桌面面板看",
                "persist": "工作結束後機器上的檔案會消失：會議庫要放在 git repo 裡，做完先問使用者再 commit＋push"}
    return {"cloud": kind,
            "keys": ("雲端、還沒看到桌面：先請使用者打開平台的桌面面板（Codex 雲端：對話右上角的「摘要」按鈕（分享按鈕右邊）→「雲端環境」底下的「桌面」，右半邊會出現雲端桌面），同一個回合接著就跑 $MT setup（不用等使用者回覆），它會等桌面出現（最多 3 分鐘）再開設定視窗，使用者在視窗裡貼金鑰。沒跑過 setup 不准說視窗開不了。視窗打開前你看不到它停在哪一頁，不要先說要按哪個按鈕，只說「照視窗上的按鈕走」（都設好時是「沿用」，還沒設好時是「開始」）。金鑰處理好之前不要請使用者上傳錄音。平台沒有桌面面板，才照 references/credentials.md 設 secrets（Codex 要開新的工作才生效，要跟使用者講清楚）") if kind == "headless" else
                    "沒有設定視窗。金鑰放在雲端環境的設定裡（環境變數或代理代填），一次一把，金鑰不經過對話；"
                    "做法見 references/credentials.md 的「雲端 session」",
            "audio": "音檔要先進到這個 session：使用者上傳的檔案、私人 git repo，或使用者給的下載連結（$MT fetch <網址>）",
            "page": "localhost 使用者看不到：有 artifact 發布工具就發布 index.html＋audio.mp3；沒有就 commit＋push，"
                    "請使用者在自己電腦上 pull 後用 serve 開",
            "persist": "聲紋、常用詞、勘誤都在會議庫裡，跟著 git repo 保留；session 結束前要 push（先問使用者）"}


def cmd_probe(args):
    need_ffmpeg()
    lib = library(args)
    p = Path(args.audio)
    fmt = ffprobe(p)
    hours = float(fmt.get("duration", 0)) / 3600
    tags = {k.lower(): v for k, v in (fmt.get("tags") or {}).items()}
    m = re.search(r"(20\d\d)[-_.]?([01]\d)[-_.]?([0-3]\d)", p.name)
    vocab = read_json(lib / "vocabulary.json", [])
    load_dotenv()
    eng = stt_engine(args)
    plan, used, limit = el_account() if eng in ("elevenlabs", "both") else (None, None, None)
    left = (limit - used) if used is not None else None
    est = estimate(hours, bool(usable_keyterms([v["term"] for v in vocab])), plan=plan, credits_left=left)
    if eng in ("gemini", "antigravity"):
        est.pop("elevenlabs")
    if eng == "antigravity":
        est["antigravity"] = {"cost": 0, "note": "轉文字不另外花錢，用 Antigravity 方案的額度；27 分鐘的會議實測約 6–7 分鐘"}
    if speakers_choice() == "stt":
        est.pop("pyannote_eur", None); est.pop("per_new_voiceprint_eur", None)
    if eng in ("gemini", "both"):
        est["gemini"] = {"usd_if_paid": round(hours * GEMINI_USD_PER_HOUR, 3),
                         "free_tier": "免費，但上傳的錄音會被 Google 用來改善產品",
                         "speakers_need_pyannote": eng == "gemini" and hours * 3600 > GEMINI_CHUNK_SECONDS}
    out({"duration_min": round(hours * 60, 1), "stt_engine": eng,
         "recorded_at": tags.get("creation_time") or tags.get("date"),
         "date_in_filename": "-".join(m.groups()) if m else None,
         "audio": assess(p),
         "known_people": len(people(lib)),
         "vocabulary_terms": len(vocab),
         "estimate": est})


def steps_of(args) -> list:
    return [s for s in ("boost", "denoise") if getattr(args, s, False)]


def cmd_enhance(args):
    """A processed copy to listen to before deciding; free, the original is left alone."""
    need_ffmpeg()
    src = Path(args.audio)
    if not src.exists():
        die(f"找不到檔案：{src}")
    steps = steps_of(args)
    if not steps:
        die("要加 --boost、--denoise，或兩個都加")
    tag = "＋".join({"boost": "放大", "denoise": "降噪"}[s] for s in steps)
    dst = Path(args.out) if args.out else library(args) / "enhanced" / f"{src.stem}_{tag}.mp3"
    dst.parent.mkdir(parents=True, exist_ok=True)
    to_mp3(src, dst, steps)
    # Boosting evens out loud and quiet parts, so the gap shrinks by design; only report the speech level after.
    out({"file": str(dst), "before": assess(src), "after": {"speech_db": assess(dst)["speech_db"]}})


def slug(title: str) -> str:
    return re.sub(r'[\\/:*?"<>|\s]+', "-", title.strip()).strip("-")[:60] or "會議"


def multipart(fields: list, file_field: str, path: Path):
    boundary = uuid.uuid4().hex
    parts = []
    for name, value in fields:
        parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode())
    parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{file_field}"; filename="{path.name}"\r\n'
                 f"Content-Type: audio/mp4\r\n\r\n".encode())
    parts.append(path.read_bytes())
    parts.append(f"\r\n--{boundary}--\r\n".encode())
    return b"".join(parts), f"multipart/form-data; boundary={boundary}"


def run_stt(audio: Path, settings: dict) -> dict:
    fields = [("model_id", STT_MODEL), ("diarize", "true"), ("timestamps_granularity", "word"),
              ("tag_audio_events", "false")]
    if settings.get("language"):
        fields.append(("language_code", settings["language"]))
    if settings.get("num_speakers"):
        fields.append(("num_speakers", str(settings["num_speakers"])))
    fields += [("keyterms", t) for t in settings["keyterms"]]
    body, ctype = multipart(fields, "file", audio)
    s, b = http("POST", f"{EL}/speech-to-text", {**el_headers(), "Content-Type": ctype}, body, timeout=3600)
    if s != 200:
        die(api_error("ElevenLabs", s, b))
    return json.loads(b)


# ---------- speech-to-text engines ----------
# "elevenlabs": Scribe v3 (above). "gemini": Google's Gemini Transcribe 1. "import": words someone else already
# transcribed (an STT MCP connector, the agent's own audio model, an earlier run), so that any frontier engine can
# feed the same page, errata and voiceprints. Every engine ends as a Scribe-shaped response:
# {"language_code": "zh", "words": [{"type": "word" | "spacing", "text", "start", "end", "speaker_id"}]}.
# No local models: they invite people to settle for weak transcripts.

ENGINES = {"elevenlabs": "ElevenLabs Scribe", "gemini": "Google Gemini", "both": "兩家都用（交叉比對）",
           "antigravity": "Antigravity 聽寫（不用金鑰）"}


def antigravity_status() -> dict:
    """Can Antigravity listen for us: we run inside it, or its CLI (agy) is installed and signed in on this computer.
    The antigravity-call skill drives agy; the account itself is never printed."""
    inside = any(k.startswith("ANTIGRAVITY_") for k in os.environ)
    agy = shutil.which("agy") or next((str(p) for p in (
        Path(os.environ.get("LOCALAPPDATA", "~")) / "agy" / "bin" / "agy.exe",
        Path.home() / ".local" / "bin" / "agy") if p.exists()), None)
    signed = False
    if agy and not inside:
        try:
            signed = subprocess.run([agy, "login", "--status"], capture_output=True, timeout=30, **TEXT).returncode == 0
        except (OSError, subprocess.TimeoutExpired):
            pass
    here = Path(__file__).resolve().parents[2]   # the folder this skill sits in, next to its sibling skills
    call = next((c for c in (d / "antigravity-call" / "scripts" / "agy_call.py" for d in (
        here, Path.home() / ".codex" / "skills", Path.home() / ".claude" / "skills", Path.home() / ".agents" / "skills"))
        if c.exists()), None)
    return {"ok": inside or signed, "inside": inside, "agy": bool(agy), "signed_in": signed,
            "call_skill": str(call) if call else None}
GEMINI = "https://generativelanguage.googleapis.com/v1beta"
GEMINI_MODEL = "gemini-transcribe-1"
GEMINI_USD_PER_HOUR = 0.19       # paid tier, Google's blended estimate (pricing page, 2026-12); the free tier costs nothing
GEMINI_CHUNK_SECONDS = 14 * 60   # Gemini labels speakers only on recordings up to 15 minutes, so longer ones go in pieces
GEMINI_RETRIES = 6               # 2026-12-14: whole 94-minute uploads got 503 "overloaded" again and again; pieces went through


def speakers_choice() -> str:
    """MEETING_SPEAKERS from the setup window: "pyannote" (voiceprints, needs a key) or "stt" (whoever transcribes
    also splits speakers; free, names by hand). Unset means pyannoteAI when a key works."""
    v = os.environ.get("MEETING_SPEAKERS", "")
    return v if v in ("pyannote", "stt") else "auto"


def stt_engine(args) -> str:
    """--engine, else MEETING_STT (set by the setup window), else whichever key exists (ElevenLabs first)."""
    e = getattr(args, "engine", None) or os.environ.get("MEETING_STT")
    if e in ENGINES:
        return e
    return "gemini" if os.environ.get("GEMINI_API_KEY") and not os.environ.get("ELEVENLABS_API_KEY") else "elevenlabs"


def seconds(v) -> float:
    if isinstance(v, dict):  # protobuf Duration as JSON
        return float(v.get("seconds", 0)) + float(v.get("nanos", 0)) / 1e9
    return float(str(v).rstrip("s") or 0)


def silences(audio: Path) -> list:
    """Middle of each pause (0.35 s or longer, under -35 dB): where a recording can be cut without splitting a word."""
    r = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-i", str(audio), "-af",
                        "silencedetect=noise=-35dB:d=0.35", "-f", "null", "-"], capture_output=True, **TEXT)
    a = [float(x) for x in re.findall(r"silence_start: (-?[\d.]+)", r.stderr)]
    b = [float(x) for x in re.findall(r"silence_end: ([\d.]+)", r.stderr)]
    return [(x + y) / 2 for x, y in zip(a, b)]


def cut_points(total: float, pauses: list, size: float) -> list:
    """[0, ..., total]: each piece at most `size` seconds, cut at the last pause in its final 40 %."""
    cuts = [0.0]
    while total - cuts[-1] > size:
        lo, hi = cuts[-1] + size * 0.6, cuts[-1] + size
        near = [p for p in pauses if lo < p <= hi]
        cuts.append(round(max(near) if near else hi, 2))
    return cuts + [round(total, 2)]


def gemini_call(clip: Path, vocab: list) -> dict:
    tc = {"mode": {"type": "verbatim", "timestamp_granularities": ["word"], "diarization_mode": "speaker"}}
    if vocab:
        tc["custom_vocabulary"] = vocab[:1000]
    body = json.dumps({"model": GEMINI_MODEL, "store": False,
                       "input": [{"type": "audio", "mime_type": "audio/mp3",
                                  "data": __import__("base64").b64encode(clip.read_bytes()).decode()}],
                       "generation_config": {"transcription_config": tc}}).encode()
    headers = {"Content-Type": "application/json", **auth("GEMINI_API_KEY", "x-goog-api-key")}
    for attempt in range(GEMINI_RETRIES):
        s, b = http("POST", f"{GEMINI}/interactions", headers, body, timeout=1800)
        if s == 200:
            return json.loads(b)
        if s == 400 and vocab and b"vocabulary" in b.lower():
            return gemini_call(clip, [])  # one report says vocabulary + speakers is refused: drop the vocabulary
        if s in (0, 429, 500, 502, 503, 504) and attempt + 1 < GEMINI_RETRIES:
            time.sleep(min(15 * 2 ** attempt, 240))  # busy or rate-limited: nothing was transcribed, so nothing charged
            continue
        die(api_error("Gemini", s, b))


def gemini_words(resp: dict, offset: float, piece: int) -> list:
    """Scribe-shaped words from one Gemini interaction. Text between two words (spaces, punctuation) is kept as
    spacing; speaker labels are only valid inside this piece, so they get the piece number."""
    words = []
    for step in resp.get("steps") or []:
        for c in step.get("content") or []:
            if c.get("type") != "text":
                continue
            raw, pos = (c.get("text") or "").encode("utf-8"), 0
            for a in c.get("annotations") or []:
                if a.get("type") != "word_info":
                    continue
                si, ei = a.get("start_index"), a.get("end_index")
                if si is not None and si > pos:
                    words.append({"type": "spacing", "text": raw[pos:si].decode("utf-8", "replace")})
                text = a.get("text") or (raw[si:ei].decode("utf-8", "replace") if si is not None else "")
                spk = a.get("speaker")
                words.append({"type": "word", "text": text,
                              "start": round(seconds(a.get("start_offset")) + offset, 3),
                              "end": round(seconds(a.get("end_offset")) + offset, 3),
                              "speaker_id": f"p{piece}:{spk}" if spk is not None else None,
                              "language": a.get("language_code")})
                if ei is not None:
                    pos = max(pos, ei)
            if pos < len(raw):
                words.append({"type": "spacing", "text": raw[pos:].decode("utf-8", "replace")})
        words.append({"type": "spacing", "text": " "})  # a piece ends a sentence's run of words
    return words


def link_speakers(d: Path, words: list, lib: Path):
    """Each Gemini piece numbers its speakers from scratch. Join them across pieces by voice: a speaker of a later
    piece becomes the closest earlier speaker when that voice is clearly closer than two different people inside
    one piece usually are, otherwise a new speaker. Experimental: one person may still end up as two labels (naming
    both with the same name merges them on the page). Skipped when pyannoteAI decides the speakers anyway."""
    turns = {}
    cur = None
    for w in words:
        if w.get("type") != "word" or not w.get("speaker_id"):
            continue
        if cur and cur[0] == w["speaker_id"] and w["start"] - cur[2] < 1.0:
            cur[2] = w["end"]
        else:
            cur = [w["speaker_id"], w["start"], w["end"]]
            turns.setdefault(cur[0], []).append(cur)
    fake = [{"sid": i, "start": round(a, 2), "end": round(b, 2)}
            for i, (lab, a, b) in enumerate(t for ts in turns.values() for t in ts if t[2] - t[1] >= 1.0)]
    owner = {}
    i = 0
    for lab, ts in turns.items():
        for t in ts:
            if t[2] - t[1] >= 1.0:
                owner[i] = lab
                i += 1
    vecs = neural_vectors(d, fake)
    neural = vecs is not None
    if not neural:
        feats = voice_features(d, fake)
        vecs = {s["sid"]: feats.get(f"{s['start']}-{s['end']}") for s in fake}
    prof = {}
    for sid, v in vecs.items():
        if v:
            p = prof.setdefault(owner[sid], [[0.0] * len(v), 0])
            p[0] = [x + y for x, y in zip(p[0], v)]
            p[1] += 1
    cent = {lab: [x / n for x in s] for lab, (s, n) in prof.items() if n >= 3}
    if neural:
        def dist(u, c):
            nu, nc = sum(x * x for x in u) ** 0.5 or 1e-9, sum(x * x for x in c) ** 0.5 or 1e-9
            return 1 - sum(x * y for x, y in zip(u, c)) / (nu * nc)
    else:
        def dist(u, c):
            return sum((x - y) ** 2 for x, y in zip(u, c)) ** 0.5
    piece = lambda lab: int(lab.split(":", 1)[0][1:])
    within = [dist(cent[a], cent[b]) for a in cent for b in cent if a < b and piece(a) == piece(b)]
    ref = sorted(within)[len(within) // 2] if within else None
    glob, mapping = [], {}  # glob: [centroid, n]
    for p in sorted({piece(l) for l in turns}):
        labs = [l for l in turns if piece(l) == p]
        pairs = sorted((dist(cent[l], g[0]), l, gi) for l in labs if l in cent for gi, g in enumerate(glob))
        used = set()
        for dd, l, gi in pairs:
            if l in mapping or gi in used:
                continue
            if ref is None or dd < 0.6 * ref:
                mapping[l] = gi
                used.add(gi)
        for l in labs:
            if l not in mapping:
                mapping[l] = len(glob)
                glob.append([cent.get(l), 1])
    for w in words:
        if w.get("speaker_id") in mapping:
            w["speaker_id"] = f"speaker_{mapping[w['speaker_id']]}"


def run_gemini(d: Path, audio: Path, settings: dict, lib: Path, pyannote: bool) -> dict:
    """Transcribe in pieces of at most 14 minutes; each piece's answer is kept in gemini/, so a run that stopped
    halfway sends only the missing pieces next time."""
    total = float(ffprobe(audio).get("duration", 0))
    cuts = cut_points(total, silences(audio), GEMINI_CHUNK_SECONDS)
    folder = d / "gemini"
    folder.mkdir(exist_ok=True)
    words = []
    for i, (a, b) in enumerate(zip(cuts, cuts[1:])):
        cache = folder / f"{i:02}.json"
        want = {"audio": settings["audio"], "model": GEMINI_MODEL, "from": a, "to": b, "vocab": settings["keyterms"]}
        got = read_json(cache, None)
        if not got or got.get("settings") != want:
            with tempfile.TemporaryDirectory() as tmp:
                clip = Path(tmp) / "piece.mp3"
                subprocess.run(["ffmpeg", "-y", "-v", "error", "-ss", f"{a:.2f}", "-to", f"{b:.2f}", "-i", str(audio),
                                "-ac", "1", "-ar", "24000", "-c:a", "libmp3lame", "-b:a", "48k", str(clip)], check=True)
                got = {"settings": want, "response": gemini_call(clip, settings["keyterms"])}
            write_json(cache, got)
        words += gemini_words(got["response"], a, i)
    if not pyannote:
        link_speakers(d, words, lib)
    langs = [w["language"] for w in words if w.get("language")]
    return {"language_code": max(set(langs), key=langs.count) if langs else None, "pieces": len(cuts) - 1,
            "words": words}


def imported_words(path: Path) -> dict:
    """Words from elsewhere. Accepts a Scribe response ({"words": [{"type", ...}]}), a Gemini interaction
    ({"steps": ...}), or the plain form {"language": "zh", "words": [{"text", "start", "end", "speaker"?}]}
    (a bare list of those also works). Times in seconds."""
    data = json.loads(path.read_text("utf-8-sig"))
    if isinstance(data, dict) and data.get("steps"):
        words = gemini_words(data, 0.0, 0)
        langs = [w["language"] for w in words if w.get("language")]
        return {"language_code": max(set(langs), key=langs.count) if langs else None, "words": words}
    items = data.get("words", []) if isinstance(data, dict) else data
    lang = (data.get("language_code") or data.get("language")) if isinstance(data, dict) else None
    words, prev = [], ""
    for w in items:
        if w.get("type") in ("spacing", "audio_event"):
            words.append(w)
            continue
        text = str(w.get("text", ""))
        if not text.strip():
            continue
        if words and not w.get("type") and re.search(r"[A-Za-z0-9]$", prev) and re.match(r"[A-Za-z0-9]", text):
            words.append({"type": "spacing", "text": " "})  # plain lists carry no spaces between English words
        words.append({"type": "word", "text": text, "start": float(w["start"]), "end": float(w["end"]),
                      "speaker_id": w.get("speaker_id") or w.get("speaker"), "logprob": w.get("logprob")})
        prev = text
    if not words:
        die(f"{path} 裡沒有讀到任何字。格式見 references/worker.md 的「匯入」。")
    if not lang:
        lang = "zh" if any(re.search(r"[一-鿿]", w.get("text", "")) for w in words) else None
    return {"language_code": lang, "words": words}


def pa_upload(path: Path, name: str) -> str:
    ref = f"media://{name}"
    s, b = http("POST", f"{PA}/media/input", pa_headers(), json.dumps({"url": ref}).encode())
    if s not in (200, 201):
        die(api_error("pyannoteAI", s, b))
    put = json.loads(b)["url"]
    s, b = http("PUT", put, {"Content-Type": "application/octet-stream"}, path.read_bytes(), timeout=600)
    if s not in (200, 201):
        die(api_error("pyannoteAI 上傳", s, b))
    return ref


def pa_job(endpoint: str, payload: dict) -> dict:
    s, b = http("POST", f"{PA}/{endpoint}", pa_headers(), json.dumps(payload).encode())
    if s not in (200, 201):
        die(api_error("pyannoteAI", s, b))
    job = json.loads(b)["jobId"]
    for _ in range(720):  # up to an hour
        time.sleep(5)
        s, b = http("GET", f"{PA}/jobs/{job}", pa_headers())
        if s != 200:
            continue
        j = json.loads(b)
        if j.get("status") == "succeeded":
            return j.get("output") or {}
        if j.get("status") in ("failed", "canceled"):
            die(f"pyannoteAI 工作失敗：{json.dumps(j, ensure_ascii=False)[:500]}")
    die("pyannoteAI 一小時內沒有完成。")


def run_speakers(audio: Path, audio_hash: str, settings: dict, lib: Path) -> dict:
    ref = pa_upload(audio, f"meeting-{audio_hash[:16]}.m4a")
    prints = [{"label": pid, "voiceprint": p["voiceprint"]} for pid, p in people(lib).items()
              if p.get("voiceprint") and p.get("model") == PA_MODEL][:50]
    base = {"url": ref, "model": PA_MODEL, "exclusive": True}
    if settings.get("num_speakers"):
        base["numSpeakers"] = settings["num_speakers"]
    if prints:
        return pa_job("identify", {**base, "voiceprints": prints,
                                   "matching": {"threshold": MATCH_THRESHOLD, "exclusive": True}})
    return pa_job("diarize", base)


def cmd_transcribe(args):
    need_ffmpeg()
    load_dotenv()
    lib = library(args)
    src = Path(args.audio)
    if not src.exists():
        die(f"找不到檔案：{src}")
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", args.date):
        die("日期要寫成 YYYY-MM-DD")
    mid = f"{args.date}_{slug(args.title)}"
    d = lib / "meetings" / mid
    d.mkdir(parents=True, exist_ok=True)
    audio = audio_file(d)
    meta = read_json(d / "meta.json", {})
    steps = steps_of(args)
    if audio.exists() and meta.get("enhance", []) != steps:
        # Different processing makes a different audio file, so it is transcribed (and paid) again.
        for f in (audio, d / "audio-share.mp3", d / "embeddings.json"):
            f.unlink(missing_ok=True)
        audio = d / "audio.mp3"
    if not audio.exists():
        to_mp3(src, audio, steps)
    audio_hash = sha256(audio)
    hours = float(ffprobe(audio).get("duration", 0)) / 3600
    vocab = read_json(lib / "vocabulary.json", [])
    keyterms = usable_keyterms([v["term"] for v in vocab])
    engine = "import" if args.words else stt_engine(args)
    if engine == "antigravity":
        die("設定的轉文字方式是 Antigravity 聽寫：先讓 Antigravity 聽寫成 words.json（在 Antigravity 裡照 worker.md 的"
            "「平台自己聽寫」；在 Claude Code、Codex 裡用 antigravity-call 的 listen），再加 --words <words.json> 跑一次。"
            "要改用別家，加 --engine elevenlabs 或 gemini。")
    pa_ok = speakers_choice() != "stt" and http("GET", f"{PA}/test", pa_headers(), timeout=20)[0] == 200
    spent = {"elevenlabs_credits": 0, "pyannote_eur": 0.0}
    notes = []
    if engine in ("elevenlabs", "both"):
        # the same dict as before engines existed, so meetings transcribed earlier keep reusing their paid result
        settings = {"audio": audio_hash, "model": STT_MODEL, "language": args.language,
                    "num_speakers": args.speakers, "keyterms": keyterms}
    elif engine == "gemini":
        settings = {"audio": audio_hash, "engine": "gemini", "model": GEMINI_MODEL, "keyterms": keyterms}
    else:
        settings = {"audio": audio_hash, "engine": "import", "words": sha256(Path(args.words))}

    stt = read_json(d / "stt.json", None)
    if not stt or stt.get("settings") != settings:  # same audio and settings → reuse, no second charge
        if engine in ("elevenlabs", "both"):
            plan, before, _ = el_account()
            stt = {"settings": settings, "response": run_stt(audio, settings)}
            write_json(d / "stt.json", stt)
            spent["elevenlabs_plan"] = plan
            spent["elevenlabs_credits_estimate"] = estimate(hours, bool(settings["keyterms"]), plan=plan)["elevenlabs"]["credits"]
            # Real charge in account credits; None when the account can't be read or its counter hasn't moved yet.
            spent["elevenlabs_credits"] = el_charge_since(before)
        elif engine == "gemini":
            stt = {"settings": settings, "response": run_gemini(d, audio, settings, lib, pa_ok)}
            write_json(d / "stt.json", stt)
            spent["gemini_usd_if_paid"] = round(hours * GEMINI_USD_PER_HOUR, 3)
        else:
            stt = {"settings": settings, "response": imported_words(Path(args.words))}
            write_json(d / "stt.json", stt)
    if engine == "both":
        spent.update(add_second(lib, d, audio, audio_hash, keyterms))
    if engine == "gemini" and not pa_ok and hours * 3600 > GEMINI_CHUNK_SECONDS:
        notes.append("Gemini 只能在 15 分鐘內分發言者，這場分段轉錄後用聲音把各段的發言者接起來（實驗性），"
                     "同一個人可能被分成兩位；在頁面上幫兩位取同一個名字就會合併。")
    pset = {"audio": audio_hash, "model": PA_MODEL, "num_speakers": args.speakers,
            "voiceprints": sorted(pid for pid, p in people(lib).items() if p.get("model") == PA_MODEL)}
    spk = read_json(d / "speakers.json", None)
    if not spk or spk.get("settings") != pset:
        if pa_ok:
            spk = {"settings": pset, "output": run_speakers(audio, audio_hash, pset, lib)}
            write_json(d / "speakers.json", spk)
            spent["pyannote_eur"] = round(max(hours, 20 / 3600) * PA_EUR_PER_HOUR, 3)
        elif not spk:
            notes.append(f"沒有可用的 pyannoteAI 金鑰，發言者改用{ {'gemini': ' Gemini ', 'import': '匯入檔案'}.get(engine, ' ElevenLabs ') }的分法，不會自動認人。")

    meta.update({"id": mid, "date": args.date, "title": args.title, "source": src.name, "enhance": steps,
                 "duration_min": round(hours * 60, 1), "engine": engine,
                 "stt_model": {"gemini": GEMINI_MODEL, "import": "import"}.get(engine, STT_MODEL),
                 "speaker_model": PA_MODEL if (d / "speakers.json").exists() else engine})
    meta.setdefault("spent", []).append({"at": now(), **spent})
    write_json(d / "meta.json", meta)

    t = build(lib, d)
    render(lib, d)
    update_index(lib, d)
    out(summary(lib, d, t, notes))


def usable_keyterms(terms):
    """Scribe: at most 1000 terms, each < 50 chars, <= 5 words, none of <>{}[]\\."""
    seen = []
    for t in (t.strip() for t in terms):
        if t and len(t) < 50 and len(t.split()) <= 5 and not set("<>{}[]\\") & set(t) and t not in seen:
            seen.append(t)
    return seen[:1000]


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def clock(sec: float) -> str:
    sec = int(sec)
    return f"{sec // 3600}:{sec // 60 % 60:02}:{sec % 60:02}" if sec >= 3600 else f"{sec // 60:02}:{sec % 60:02}"


# ---------- merge words with speakers ----------

def timeline(d: Path):
    """[(start, end, label)] without overlaps, and label → person id for recognised voices."""
    spk = read_json(d / "speakers.json", None)
    if not spk:
        return None, {}, {}
    o = spk["output"]
    segs = o.get("exclusiveDiarization") or o.get("diarization") or []
    tl = sorted((s["start"], s["end"], s["speaker"]) for s in segs)
    match, conf = {}, {}
    for v in o.get("voiceprints") or []:
        if v.get("match"):
            match[v["speaker"]] = v["match"]
            conf[v["speaker"]] = (v.get("confidence") or {}).get(v["match"])
    return tl, match, conf


def speaker_at(tl, starts, a, b):
    """Speaker with the largest overlap with [a, b]; nearest turn when nothing overlaps."""
    i = bisect.bisect_right(starts, b)
    best, best_ov = None, 0.0
    for s, e, lab in tl[max(0, i - 8):i]:
        ov = min(b, e) - max(a, s)
        if ov > best_ov:
            best, best_ov = lab, ov
    if best:
        return best
    cands = tl[max(0, i - 1):i + 1]
    return min(cands, key=lambda t: min(abs(t[0] - b), abs(t[1] - a)))[2] if cands else "SPEAKER_00"


END = set("。！？!?…")
_S2TW = None


def to_taiwan(text: str) -> str:
    """OpenCC s2tw (vendored dictionaries): longest phrase match, then characters, then Taiwan variants.
    The result keeps one character per character, so word offsets stay valid; if a phrase entry ever
    changes the length, fall back to character-by-character."""
    global _S2TW
    if _S2TW is None:
        def load(name):
            m = {}
            for line in (Path(__file__).parent / "s2tw" / name).read_text("utf-8").splitlines():
                if "\t" in line:
                    k, v = line.split("\t", 1)
                    m[k] = v.split(" ")[0]
            return m
        phrases, chars, tw = load("STPhrases.txt"), load("STCharacters.txt"), load("TWVariants.txt")
        phrases.pop("是只", None)  # 是只→是隻 turned 可能是只有 into 可能是隻有; 是只有／是只要 is far more common
        for v in list(phrases.values()):  # words already in Traditional stay as they are: 干擾, 系統, 觀念
            phrases.setdefault(v, v)
        _S2TW = (phrases, chars, tw, max(map(len, phrases)))
    phrases, chars, tw, longest = _S2TW
    out, i = [], 0
    while i < len(text):
        for n in range(min(longest, len(text) - i), 1, -1):
            v = phrases.get(text[i:i + n])
            if v and len(v) == n:
                out.append(v)
                i += n
                break
        else:
            out.append(chars.get(text[i], text[i]))
            i += 1
    return "".join(tw.get(c, c) for c in "".join(out)).replace("臺", "台")


_SIMPLIFIED = None


def simplified_chars(text: str) -> int:
    """How many characters exist only in simplified writing (干, 系, 只 are used in both, so they don't count)."""
    global _SIMPLIFIED
    if _SIMPLIFIED is None:
        rows = [line.split("\t", 1) for line in (Path(__file__).parent / "s2tw" / "STCharacters.txt")
                .read_text("utf-8").splitlines() if "\t" in line]
        both = {c for _, v in rows for c in v.split(" ")}
        _SIMPLIFIED = {k for k, _ in rows if k not in both}
    return sum(c in _SIMPLIFIED for c in text)


def sentences(d: Path):
    words = read_json(d / "stt.json", {})["response"].get("words", [])
    tl, match, conf = timeline(d)
    starts = [t[0] for t in tl] if tl else []
    out_, cur = [], None
    for w in words:
        if w.get("type") == "audio_event":
            continue
        if w.get("type") == "word":
            a, b = w.get("start", 0), w.get("end", 0)
            lab = speaker_at(tl, starts, a, b) if tl else (w.get("speaker_id") or "speaker_0").upper()
            new = (cur is None or lab != cur["speaker"] or a - cur["end"] > 1.2
                   or (cur["text"] and cur["text"].rstrip()[-1:] in END) or len(cur["text"]) > 120)
            if new:
                cur = {"sid": len(out_), "start": round(a, 2), "end": round(b, 2), "speaker": lab, "text": "", "low": []}
                out_.append(cur)
            pos = len(cur["text"])
            cur["text"] += w["text"]
            cur["end"] = round(b, 2)
            if w.get("logprob") is not None and w["logprob"] < LOW_LOGPROB:
                cur["low"].append([pos, len(cur["text"])])
        elif cur is not None:  # spacing
            cur["text"] += w.get("text", "")
    lang = (read_json(d / "stt.json", {})["response"].get("language_code") or "").lower()
    # A transcript that is already Traditional (Antigravity writes it) must not be converted again: 你系統 → 你係統
    whole = "".join(s["text"] for s in out_)
    trad = simplified_chars(whole) < 0.01 * len(whole)
    for s in out_:
        lead = len(s["text"]) - len(s["text"].lstrip())
        s["text"] = s["text"].strip()
        s["low"] = [[a - lead, b - lead] for a, b in s["low"]]
        if lang in CHINESE:  # Scribe writes Chinese in simplified characters; readers here use Taiwan's
            s["text"] = s["text"].replace("臺", "台") if trad and not simplified_chars(s["text"]) else to_taiwan(s["text"])
    return out_, match, conf


# ---------- speaker confidence ----------
# Neither ElevenLabs' diarization nor pyannote's segments carry a per-sentence score, so each sentence
# gets one from (a) timing rules and (b) how close its voice (mean MFCC) is to the labelled speaker's
# other sentences versus everyone else's. Features are cached per audio file; the rules rerun on every
# build so speaker corrections count at once.

SR16, NFFT, MAX_FRAMES = 16000, 512, 15


def _fft(re_, im_):
    n = len(re_)
    j = 0
    for i in range(1, n):
        bit = n >> 1
        while j & bit:
            j ^= bit
            bit >>= 1
        j ^= bit
        if i < j:
            re_[i], re_[j] = re_[j], re_[i]
            im_[i], im_[j] = im_[j], im_[i]
    size = 2
    while size <= n:
        half, ang = size // 2, -2 * math.pi / size
        tw = [(math.cos(ang * k), math.sin(ang * k)) for k in range(half)]
        for start in range(0, n, size):
            for k in range(half):
                wr, wi = tw[k]
                p, q = start + k, start + k + half
                tr = re_[q] * wr - im_[q] * wi
                ti = re_[q] * wi + im_[q] * wr
                re_[q], im_[q] = re_[p] - tr, im_[p] - ti
                re_[p] += tr
                im_[p] += ti
        size *= 2


def _mel_bank(nb=26, lo=80.0, hi=7600.0):
    mel = lambda f: 2595 * math.log10(1 + f / 700)
    inv = lambda m: 700 * (10 ** (m / 2595) - 1)
    pts = [inv(mel(lo) + (mel(hi) - mel(lo)) * i / (nb + 1)) * NFFT / SR16 for i in range(nb + 2)]
    bank = []
    for b in range(nb):
        a, c, e = pts[b], pts[b + 1], pts[b + 2]
        w = {}
        for k in range(int(a), int(e) + 2):
            v = (k - a) / (c - a) if k <= c else (e - k) / (e - c)
            if v > 0:
                w[k] = v
        bank.append(list(w.items()))
    return bank


def voice_features(d: Path, sents: list) -> dict:
    """{"start-end": [12 MFCC means] | None}, cached in features.json next to the audio."""
    audio = audio_file(d)
    stamp = f"{audio.stat().st_size}-{int(audio.stat().st_mtime)}"
    cache = read_json(d / "features.json", {})
    if cache.get("audio") != stamp:
        cache = {"audio": stamp, "sents": {}}
    todo = [s for s in sents if f"{s['start']}-{s['end']}" not in cache["sents"]]
    if not todo:
        return cache["sents"]
    r = subprocess.run(["ffmpeg", "-v", "error", "-i", str(audio), "-ac", "1", "-ar", str(SR16), "-f", "s16le", "-"],
                       capture_output=True)
    if r.returncode:
        return cache["sents"]
    pcm = array.array("h")
    pcm.frombytes(r.stdout[: len(r.stdout) // 2 * 2])
    win = [0.54 - 0.46 * math.cos(2 * math.pi * i / (NFFT - 1)) for i in range(NFFT)]
    bank = _mel_bank()
    dct = [[math.cos(math.pi * c * (b + 0.5) / len(bank)) for b in range(len(bank))] for c in range(13)]
    for s in todo:
        a, b = int(s["start"] * SR16), int(s["end"] * SR16)
        vec = None
        if b - a >= NFFT * 2:
            starts = [a + (b - a - NFFT) * i // max(1, MAX_FRAMES - 1) for i in range(MAX_FRAMES)]
            frames = []
            for st in starts:
                seg = pcm[st:st + NFFT]
                if len(seg) < NFFT:
                    continue
                energy = sum(x * x for x in seg)
                re_ = [seg[i] * win[i] for i in range(NFFT)]
                im_ = [0.0] * NFFT
                _fft(re_, im_)
                pw = [re_[k] * re_[k] + im_[k] * im_[k] for k in range(NFFT // 2 + 1)]
                logmel = [math.log(sum(pw[k] * w for k, w in band if k < len(pw)) + 1e-6) for band in bank]
                frames.append((energy, [sum(row[i] * logmel[i] for i in range(len(logmel))) for row in dct][1:]))
            if frames:
                top = max(e for e, _ in frames)
                keep = [v for e, v in frames if e >= top * 0.1]  # skip pauses between words
                vec = [round(sum(col) / len(keep), 3) for col in zip(*keep)]
        cache["sents"][f"{s['start']}-{s['end']}"] = vec
    write_json(d / "features.json", cache)
    return cache["sents"]


VOICE_MODEL = "3dspeaker_speech_campplus_sv_zh-cn_16k-common.onnx"  # CAM++ (3D-Speaker), 28 MB, free
VOICE_MODEL_URL = ("https://github.com/k2-fsa/sherpa-onnx/releases/download/speaker-recongition-models/"
                   + VOICE_MODEL)


def voice_model_path(lib: Path):
    """The neural speaker model, when it can be used: sherpa-onnx installed and the model in <library>/models."""
    path = lib / "models" / VOICE_MODEL
    try:
        import sherpa_onnx  # noqa: F401  (optional: pip install sherpa-onnx)
        import numpy  # noqa: F401
    except ImportError:
        return None
    return path if path.exists() else None


def neural_vectors(d: Path, sents: list):
    """{sid: unit-length CAM++ speaker embedding | None} for sentences of 0.5 s or more, or None when the
    optional model is not installed. Cached in embeddings.json next to the audio (first run: ~1 min/hour)."""
    model = voice_model_path(d.parent.parent)
    if not model:
        return None
    import numpy as np
    import sherpa_onnx
    audio = audio_file(d)
    stamp = f"{audio.stat().st_size}-{int(audio.stat().st_mtime)}-{VOICE_MODEL}"
    cache = read_json(d / "embeddings.json", {})
    if cache.get("audio") != stamp:
        cache = {"audio": stamp, "sents": {}}
    key = lambda s: f"{s['start']}-{s['end']}"
    todo = [s for s in sents if key(s) not in cache["sents"]]
    if todo:
        r = subprocess.run(["ffmpeg", "-v", "error", "-i", str(audio), "-ac", "1", "-ar", "16000", "-f", "f32le", "-"],
                           capture_output=True)
        if r.returncode:
            return None
        wav = np.frombuffer(r.stdout[: len(r.stdout) // 4 * 4], dtype=np.float32)
        ext = sherpa_onnx.SpeakerEmbeddingExtractor(
            sherpa_onnx.SpeakerEmbeddingExtractorConfig(model=str(model), num_threads=4))
        for s in todo:
            vec = None
            if s["end"] - s["start"] >= 0.5:
                st = ext.create_stream()
                st.accept_waveform(16000, wav[int(s["start"] * 16000): int(s["end"] * 16000)])
                st.input_finished()
                if ext.is_ready(st):
                    v = np.array(ext.compute(st), dtype=np.float32)
                    vec = [round(float(x), 5) for x in v / (np.linalg.norm(v) + 1e-9)]
            cache["sents"][key(s)] = vec
        write_json(d / "embeddings.json", cache)
    return {s["sid"]: cache["sents"].get(key(s)) for s in sents}


def speaker_confidence(d: Path, sents: list, errata: list, names: dict):
    """Adds conf ("high" | "mid" | "low") and conf_why (reasons) to every sentence."""
    checked = {e["sid"] for e in errata if e["type"] == "speaker" and not e.get("stale")}
    count = {}
    for s in sents:
        count[s["speaker"]] = count.get(s["speaker"], 0) + 1
    # Voice vectors: the CAM++ speaker model when installed (trained to tell people apart: on two test meetings it
    # matched ElevenLabs' labels on 95-99% of long sentences, against 72-91% for the average timbre, and it named
    # the real speaker of known mislabelled lines); otherwise the 12-number average timbre (MFCC).
    vecs = neural_vectors(d, sents)
    neural = vecs is not None
    if not neural:
        feats = voice_features(d, sents)
        vecs = {s["sid"]: feats.get(f"{s['start']}-{s['end']}") for s in sents}
    have = [v for v in vecs.values() if v]
    if not neural and len(have) > 10:  # standardise each coefficient over the whole meeting (channel and loudness drop out)
        dims = len(have[0])
        mean = [sum(v[i] for v in have) / len(have) for i in range(dims)]
        sd = [max(1e-6, (sum((v[i] - mean[i]) ** 2 for v in have) / len(have)) ** 0.5) for i in range(dims)]
        vecs = {k: [(v[i] - mean[i]) / sd[i] for i in range(dims)] if v else None for k, v in vecs.items()}
    # Voice profile per speaker: its sentences of 2 s or more, only when there are enough of them (8 sentences,
    # 30 s); thinner profiles made reporters with three lines look like everyone. Tuned on three meetings:
    # with these limits the strongest mismatches were the sentences a reader had already found mislabelled.
    prof = {}
    for s in sents:
        v = vecs[s["sid"]]
        if v and s["end"] - s["start"] >= 2:
            p = prof.setdefault(s["speaker"], {"sum": [0.0] * len(v), "n": 0, "secs": 0.0})
            p["sum"] = [x + y for x, y in zip(p["sum"], v)]
            p["n"] += 1
            p["secs"] += s["end"] - s["start"]
    if neural:  # 1 - cosine similarity to the profile's direction
        def gap(u, c):
            norm = sum(x * x for x in c) ** 0.5 or 1e-9
            return 1 - sum(x * y for x, y in zip(u, c)) / norm
    else:  # squared distance to the profile's mean
        def gap(u, c):
            return sum((x - y) ** 2 for x, y in zip(u, c))
    d2 = {}  # sid -> gap to each speaker profile (smaller is more alike)
    for i, s in enumerate(sents):
        dur = s["end"] - s["start"]
        if s["sid"] in checked:
            s["conf"], s["conf_why"] = "high", ["已勘誤發言者"]
            continue
        # (weight, reason): 2 alone makes "low", 1 makes "mid". Short turns and quick back-and-forth make a label
        # harder, not wrong: ElevenLabs usually gets them right, so they (soft) only add weight to voice evidence.
        why, soft = [], []
        if dur <= 0.05:
            why.append((1, "這句沒有時間長度，無法比對聲音"))  # a timing problem, not evidence of the wrong speaker
        elif dur < 0.4:
            soft.append((1, f"句子很短（{dur:.1f} 秒）"))
        elif dur < 0.8:
            soft.append((0.5, f"句子很短（{dur:.1f} 秒）"))
        prev, nxt = (sents[i - 1] if i else None), (sents[i + 1] if i + 1 < len(sents) else None)
        if prev and prev["speaker"] != s["speaker"] and s["start"] - prev["end"] < 0.15:
            soft.append((0.5, f"緊接在 {names.get(prev['speaker'], prev['speaker'])} 後面"))
        if prev and nxt and prev["speaker"] == nxt["speaker"] != s["speaker"] and dur < 1.5:
            soft.append((0.5, f"夾在 {names.get(prev['speaker'], prev['speaker'])} 兩句之間"))
        if count[s["speaker"]] <= 2:
            why.append((1, f"全場只有 {count[s['speaker']]} 句，可能是多分出來的人"))
        v = vecs[s["sid"]]
        cents = {}
        if v and dur >= 0.5:
            for lab, p in prof.items():
                n, tot, secs = p["n"], p["sum"], p["secs"]
                if lab == s["speaker"] and dur >= 2:
                    n, tot, secs = n - 1, [x - y for x, y in zip(tot, v)], secs - dur
                if n >= 8 and secs >= 30:
                    cents[lab] = [x / n for x in tot]
            if len(cents) > 1:
                d2[s["sid"]] = {lab: gap(v, c) for lab, c in cents.items()}
        s["_why"] = (why, soft)
    speaker_odds(sents, d2, checked, neural)
    for s in sents:
        if s["sid"] in checked:
            continue
        why, soft = s.pop("_why")
        # Voice evidence comes from the label-anchored odds: it speaks against ElevenLabs' label only when the
        # labelled speaker falls behind someone else even after the label's head start (see speaker_odds).
        cand = dict(map(tuple, s.get("cand", [])))
        if s["end"] - s["start"] >= 1.0 and s["speaker"] in cand and len(cand) > 1:
            own = cand[s["speaker"]]
            other, op = max(((k, p) for k, p in cand.items() if k != s["speaker"]), key=lambda t: t[1])
            if own < 50 and op > own:
                why.append((2, f"聲音比較像 {names.get(other, other)}"))
            elif own < 80:
                why.append((1, f"聲音也像 {names.get(other, other)}"))
        if any(r.startswith("聲音") for _, r in why):
            why += soft
        score = sum(w for w, _ in why)
        s["conf"] = "low" if score >= 2 else "mid" if score >= 1 else "high"
        s["conf_why"] = [r for w, r in sorted(why, key=lambda t: -t[0])] if score >= 1 else []


LABEL_PRIOR = 0.9  # chance ElevenLabs' speaker label is right before looking at the timbre


def speaker_odds(sents: list, d2: dict, checked: set, neural: bool = False):
    """Adds cand = [[label, percent], ...] (most likely first): how likely each profiled speaker said the sentence.

    p(label) is proportional to exp(-beta * squared distance to that speaker's voice profile), a softmax over
    profiles. beta is fitted per meeting by temperature scaling: pick the beta that gives the labelled speaker
    the highest average log-probability on sentences of 2 s or more (mostly labelled right) plus any sentence
    whose speaker a reader confirmed. So the percentages are relative likelihoods calibrated against this
    meeting's own labels, not an absolute guarantee.

    Without the optional CAM++ model the voice profile is a crude 12-number average timbre, and in
    one-microphone rooms that mostly tracks distance to the mic; even CAM++ sees one sentence at a time while
    ElevenLabs' diarization sees the whole meeting. So the
    label is the prior: the labelled speaker starts at LABEL_PRIOR, the rest share what is left, and the
    timbre only updates that. Another speaker comes out ahead only on strong evidence.
    """
    fit = [(s["speaker"], d2[s["sid"]]) for s in sents if s["sid"] in d2 and s["speaker"] in d2[s["sid"]]
           and (s["end"] - s["start"] >= 2 or s["sid"] in checked)]

    def probs(ds, beta):
        lo = min(ds.values())
        w = {k: math.exp(-beta * (x - lo)) for k, x in ds.items()}
        z = sum(w.values())
        return {k: x / z for k, x in w.items()}

    # gaps are 1 - cosine for the neural model (beta lands around 15) and squared MFCC distances (around 0.05)
    best, beta = None, (15 if neural else 0.05)
    if len(fit) >= 20:
        for b in ([1.25 ** k for k in range(5, 45)] if neural else [0.002 * 1.25 ** k for k in range(40)]):
            ll = sum(math.log(max(probs(ds, b)[lab], 1e-9)) for lab, ds in fit) / len(fit)
            if best is None or ll > best:
                best, beta = ll, b
    for s in sents:
        ds = d2.get(s["sid"])
        if not ds:
            continue
        p = probs(ds, beta)
        if s["speaker"] in p and len(p) > 1:
            rest = (1 - LABEL_PRIOR) / (len(p) - 1)
            p = {k: x * (LABEL_PRIOR if k == s["speaker"] else rest) for k, x in p.items()}
            z = sum(p.values())
            p = {k: x / z for k, x in p.items()}
        p = sorted(p.items(), key=lambda t: -t[1])
        s["cand"] = [[lab, round(x * 100)] for lab, x in p[:4]]


# ---------- made-up text ----------
# On quiet or noisy stretches Scribe sometimes writes the same few characters over and over ("säger säger …",
# "好像好像好像…", "或或或…") or crams many characters into a moment of audio. These still cost credits and
# read like speech, so they are flagged instead of being left for the reader to find. Seen on a 22-minute phone
# memo (2026-12-10): 06:11–12:10 and 15:58–18:37 were such loops.
LOOP_RE = re.compile(r"(.{1,12}?)(?:\s*\1){3,}", re.S)   # a 1-12 character unit four times or more in a row
LOOP_SHARE = 0.4          # six times or more covering this share of the sentence,
LOOP_ALL = 0.8            # or four times or more, split by spaces, making up nearly all of it: Scribe writes Chinese
                          # without spaces, so "好像 好像 好像 好像 好" is its loop, "好啦好啦好啦好啦" is speech.
                          # Tuned on one broken memo and two clean meetings: no false flags on the clean ones.
FAST_CHARS_PER_SEC = 12   # spoken Chinese runs ~4-6 characters a second; far above that is not speech
REPEAT_SENTENCES = 4      # the same sentence this many times in a row (people do say a phrase three times)
GARBAGE_JOIN_SECONDS = 30  # flagged sentences this close together form one stretch


def flag_garbage(sents: list) -> list:
    """Adds garbage = reason to suspect sentences; returns the stretches [{start, end, sentences}]."""
    def norm(t):
        return re.sub(r"[\W_]+", "", t.lower())
    for s in sents:
        if s.get("edited"):
            continue
        t = s["text"]
        m = max((mm for mm in LOOP_RE.finditer(t)), key=lambda mm: len(mm.group(0)), default=None)
        dur = s["end"] - s["start"]
        # speaking units: one per Chinese character, one per English word or number ("initial condition" is 2)
        chars = len(re.findall(r"[A-Za-z0-9]+|[^\W\d_A-Za-z]", t))
        if m:
            unit = m.group(1).strip()
            times = len(norm(m.group(0))) / max(len(norm(unit)), 1)
            spaced = bool(re.search(r"[^\x00-\x7f]\s+[^\x00-\x7f]", m.group(0)))
            if " " in unit:  # matched across a word boundary ("像 好"): name the word that repeats
                words = m.group(0).split()
                unit = max(set(words), key=words.count)
        if m and len(norm(m.group(0))) >= 8 and (  # "對對對對對對" is real speech
                (times >= 6 and len(m.group(0)) >= LOOP_SHARE * len(t)) or (times >= 4 and spaced and len(m.group(0)) >= LOOP_ALL * len(t))):
            s["garbage"] = f"「{unit}」一直重複"
        elif chars >= 15 and dur > 0 and chars / dur > FAST_CHARS_PER_SEC:
            s["garbage"] = f"{dur:.1f} 秒裡有 {chars} 個字，說話不會這麼快"
    i = 0
    while i < len(sents):  # the same sentence again and again
        j = i
        key = norm(sents[i]["text"])
        while j + 1 < len(sents) and key and norm(sents[j + 1]["text"]) == key:
            j += 1
        if j - i + 1 >= REPEAT_SENTENCES:
            for s in sents[i:j + 1]:
                if not s.get("edited"):
                    s.setdefault("garbage", f"同一句連續出現 {j - i + 1} 次")
        i = j + 1
    spans, last = [], None
    for i, s in enumerate(sents):
        if not s.get("garbage"):
            continue
        # one stretch: close in time, or nothing transcribed in between (loops often hide minutes of silence)
        if spans and (s["start"] - spans[-1]["end"] <= GARBAGE_JOIN_SECONDS or last == i - 1):
            spans[-1]["end"] = max(spans[-1]["end"], s["end"])
            spans[-1]["sentences"] += 1
        else:
            spans.append({"start": s["start"], "end": s["end"], "sentences": 1})
        last = i
    return spans


# ---------- second transcript, compared ----------
# Two engines mishear different things. On two meetings (2026-12-03/08) Scribe and Gemini disagreed on "有看到" vs
# "沒有看到", "12 月" vs "10 月", "OPC UA" vs "IPC": details that change what was decided. So a meeting can carry a
# second transcript (stt-second.json); every sentence of the main one is lined up with the second one's words by
# time, and differences that can change the meaning are graded so a reader only listens to those.

UNIT = r"(?:台|倍|秒|分鐘|度|月|號|日|年|天|週|周|小時|公斤|克|毫米|公分|噸|%|％|成|模|bar|mm|kg|mpa)"
CN_DIGIT = dict(zip("零〇一二兩三四五六七八九", [0, 0, 1, 2, 2, 3, 4, 5, 6, 7, 8, 9]))
NEGATION = re.compile(r"沒有|沒|不是|不會|不能|不要|不用|不行|無法|未")
WINDOW_SECONDS = 60   # align the two transcripts a minute at a time, cut where the main one pauses


def tokens(text: str) -> list:
    """Comparable units: one per Chinese character, English word or number; punctuation and case dropped."""
    return re.findall(r"[a-z]+|\d+(?:\.\d+)?|[^\W\d_a-z]", text.lower())


def joined(toks: list) -> str:
    out = ""
    for x in toks:
        if out and re.match(r"[a-z0-9]", x) and re.search(r"[a-z0-9]$", out):
            out += " "
        out += x
    return out


def cn_number(s: str):
    """一二三 → 123-style value for small Chinese numbers (兩千五百, 十二, 一點五 is left alone)."""
    if s == "半":
        return 0.5
    total, cur = 0, 0
    for ch in s:
        if ch in CN_DIGIT:
            cur = CN_DIGIT[ch]
        elif ch in "十百千萬":
            mult = {"十": 10, "百": 100, "千": 1000, "萬": 10000}[ch]
            total += (cur or 1) * mult
            cur = 0
        else:
            return None
    return total + cur


def numbers(toks: list) -> list:
    """Numbers said, as digits: numbers followed by a unit, and Arabic numbers of two digits or more (so 一個、一下、
    「1個」「Step 3」 do not count: engines write those either way)."""
    found = []
    text = "".join(toks)
    for m in re.finditer(r"(?:\d+(?:\.\d+)?|[零〇一二兩三四五六七八九十百千萬半]+)(?=" + UNIT + r")|\d{2,}(?:\.\d+)?|\d+\.\d+",
                         text):
        v = m.group(0)
        n = float(v) if v[0].isdigit() else cn_number(v)
        if n is not None:
            found.append(round(float(n), 3))
    return sorted(found)


def second_by_sentence(sents: list, words: list, lang: str) -> list:
    """The second transcript's tokens for each main sentence. Both are cut into windows of about a minute (at a
    pause of the main one); inside a window the two token lists are aligned, and each aligned second token goes to
    the main sentence it lines up with. Aligning text, not only time, keeps a word that the engines put on
    different sides of a sentence break from looking like a disagreement."""
    conv = (lambda x: to_taiwan(x)) if lang in CHINESE else (lambda x: x)
    sec = []  # (time, token)
    for w in words:
        if w.get("type") == "word":
            mid = (w["start"] + w["end"]) / 2
            sec += [(mid, x) for x in tokens(conv(w.get("text", "")))]
    windows, cur = [], []
    for i, s in enumerate(sents):
        if cur and (s["start"] - sents[cur[0]]["start"] >= WINDOW_SECONDS and s["start"] - sents[i - 1]["end"] >= 0.3
                    or s["start"] - sents[cur[0]]["start"] >= WINDOW_SECONDS * 1.5):
            windows.append(cur)
            cur = []
        cur.append(i)
    if cur:
        windows.append(cur)
    starts = [sents[w[0]]["start"] for w in windows]
    bucket = [[] for _ in windows]
    for tm, x in sec:
        bucket[max(0, bisect.bisect_right(starts, tm) - 1)].append(x)
    out = [[] for _ in sents]
    sm = __import__("difflib").SequenceMatcher
    for win, b in zip(windows, bucket):
        a, owner = [], []
        for i in win:
            for x in tokens(sents[i]["text"]):
                a.append(x)
                owner.append(i)
        if not a:
            continue
        for op, i1, i2, j1, j2 in sm(None, a, b, autojunk=False).get_opcodes():
            if op in ("equal", "replace"):
                for k in range(j1, j2):
                    out[owner[i1 + (k - j1) * (i2 - i1) // (j2 - j1)]].append(b[k])
            elif op == "insert":
                out[owner[i1 - 1] if i1 else owner[0]].extend(b[j1:j2])  # extra words: the sentence before
    return out


def disagreement(a_text: str, b: list, vocab: list):
    """[(weight, reason)] when the second transcript's tokens b differ from the main sentence in a way that can change
    the meaning; None when they agree or differ only a little. 3 = meaning (numbers, yes/no), 2 = terms, 1 = other."""
    a = tokens(a_text)
    if a == b:
        return None
    if not b:
        return [(1, "另一家沒有轉出這句")] if len(a) >= 6 else None
    ratio = __import__("difflib").SequenceMatcher(None, a, b, autojunk=False).ratio()
    why = []
    na, nb = numbers(a), numbers(b)
    if na != nb:
        left, right = list(na), list(nb)
        for x in na:
            if x in right:
                right.remove(x)
                left.remove(x)
        # a number one engine heard as another number is a real conflict; one side missing a number is an omission
        why.append((3, "數字不同") if left and right else (2, "一邊漏了數字"))
    sa, sb = ("".join(x).replace("有沒有", "") for x in (a, b))  # 有沒有 asks; it does not deny
    if ratio >= 0.6 and bool(NEGATION.search(sa)) != bool(NEGATION.search(sb)):
        why.append((3, "肯定、否定不同"))
    en = lambda toks: {x for x in toks if re.match(r"[a-z]", x)}
    if en(a) != en(b):
        why.append((2, "英文或技術名詞不同"))
    for term in vocab:
        if (term.lower() in sa) != (term.lower() in sb):
            why.append((2, f"常用詞「{term}」只在一邊"))
            break
    if ratio < 0.5 and len(a) >= 6:
        why.append((2, "大半不同"))
    elif not why and ratio < 0.85 and len(a) >= 4:
        why.append((1, "用字不同"))
    return why or None


def compare_second(lib: Path, d: Path, sents: list):
    """Adds alt = {"text", "level", "why"} to main sentences that disagree with the second transcript; returns counts."""
    sec = read_json(d / "stt-second.json", None)
    if not sec:
        return None
    r = sec["response"]
    texts = second_by_sentence(sents, r.get("words", []), (r.get("language_code") or "").lower())
    vocab = [v["term"] for v in read_json(lib / "vocabulary.json", [])]
    count = {"high": 0, "mid": 0, "low": 0}
    for s, b in zip(sents, texts):
        if s.get("edited"):  # the reader already settled this sentence
            continue
        why = disagreement(s["text"], b, vocab)
        if not why:
            continue
        top = max(w for w, _ in why)
        level = {3: "high", 2: "mid", 1: "low"}[top]
        s["alt"] = {"text": joined(b), "level": level, "why": [r for w, r in sorted(why, key=lambda t: -t[0])]}
        count[level] += 1
    return {"label": sec.get("label", "第二份"), **count}


def build(lib: Path, d: Path) -> dict:
    sents, match, conf = sentences(d)
    errata = read_json(d / "errata.json", [])
    labels = {}
    for s in sents:
        # num: the label's place in order of first appearance, fixed before any errata, so naming or merging
        # one speaker never renumbers the others ("發言者 3" stays 3 after 1 and 2 get names)
        labels.setdefault(s["speaker"], {"person": match.get(s["speaker"]), "confidence": conf.get(s["speaker"]),
                                         "num": len(labels) + 1})
    by_sid = {s["sid"]: s for s in sents}
    for e in errata:
        e["stale"] = False
        if e["type"] == "name":
            labels.setdefault(e["label"], {})["person"] = e["person"]
            continue
        s = by_sid.get(e["sid"])
        if not s or s.get("orig", s["text"]) not in (e["orig"], to_taiwan(e["orig"])):
            e["stale"] = True  # the sentence moved after a re-run; keep the record, show it as unapplied
            continue
        s.setdefault("orig", s["text"])
        if e["type"] == "asr":
            s["text"], s["low"], s["edited"] = e["text"], [], True
        elif e["type"] == "slip":
            s["note"] = e["note"]
        elif e["type"] == "speaker":
            s["speaker"] = e["speaker"]
    write_json(d / "errata.json", errata)
    used = {s["speaker"] for s in sents}
    labels = {l: v for l, v in labels.items() if l in used}
    t = {"meeting": read_json(d / "meta.json", {}), "labels": labels, "sentences": sents,
         "stale_errata": sum(e["stale"] for e in errata), "garbage": flag_garbage(sents),
         "second": compare_second(lib, d, sents)}
    t["names"] = display_names(lib, t)
    speaker_confidence(d, sents, errata, t["names"])
    write_json(d / "transcript.json", t)
    return t


def display_names(lib: Path, t: dict) -> dict:
    ppl = people(lib)
    names = {}
    for i, (lab, v) in enumerate(t["labels"].items(), 1):
        pid = v.get("person")
        if pid and pid in ppl:
            names[lab] = ppl[pid]["name"]
        else:
            # engine ids (SPEAKER_0, spk:1) get numbers; labels an import already named ("發言者 2", "Alice") stay as
            # they are, so the page and identify's suggestions use the same words
            names[lab] = (f"發言者 {v.get('num') or i}" if re.fullmatch(r"(?:SPEAKER|SPK|S|SPEAKER_P\d+)[_:]?\d+", lab, re.I)
                          else lab)
    for pid, p in ppl.items():
        names[pid] = p["name"]
    return names


def summary(lib, d, t, notes):
    names = display_names(lib, t)
    unknown = [{"label": lab, "name": names[lab],
                "first_at": next((s["start"] for s in t["sentences"] if s["speaker"] == lab), None)}
               for lab, v in t["labels"].items() if not v.get("person")]
    unsure = sorted((s for s in t["sentences"] if s["low"]), key=lambda s: -len(s["low"]))[:10]
    meta = read_json(d / "meta.json", {})
    garbage = t.get("garbage") or []
    if garbage:
        mins = sum(g["end"] - g["start"] for g in garbage) / 60
        notes.append(f"有 {len(garbage)} 段疑似轉錄出來的假字（重複字或字數和時間對不上），共約 {mins:.1f} 分鐘，"
                     "頁面上標了「疑似假字」。這些段落的文字不可靠，請回聽核對。")
    return {"meeting": meta["id"], "duration_min": meta["duration_min"],
            "garbage": [{"from": clock(g["start"]), "to": clock(g["end"]), "sentences": g["sentences"]}
                        for g in garbage],
            "speakers": len(t["labels"]), "recognised": [names[l] for l, v in t["labels"].items() if v.get("person")],
            "unknown_speakers": unknown, "spent_this_run": meta["spent"][-1],
            "unsure": [{"sid": s["sid"], "at": s["start"], "words": len(s["low"])} for s in unsure],
            "stale_errata": t["stale_errata"], "page": str(d / "index.html"), "notes": notes}


# ---------- errata, enroll ----------

def person_for(lib: Path, name: str) -> str:
    ppl = people(lib)
    for pid, p in ppl.items():
        if p["name"] == name:
            return pid
    pid = f"p-{uuid.uuid4().hex[:8]}"
    ppl[pid] = {"name": name}
    write_json(lib / "speakers.json", ppl)
    return pid


def cmd_errata(args):
    lib = library(args)
    d = meeting_dir(lib, args.meeting)
    raw = sys.stdin.read() if args.file == "-" else Path(args.file).read_text("utf-8-sig")
    data = json.loads(raw)
    items = data["errata"] if isinstance(data, dict) else data
    if isinstance(data, dict) and data.get("meeting") not in (None, args.meeting):
        die(f"這批勘誤是 {data['meeting']} 的，不是 {args.meeting}。")
    errata = read_json(d / "errata.json", [])
    vocab = read_json(lib / "vocabulary.json", [])
    added, named = 0, []
    for e in items:
        typ = e.get("type")
        if typ == "name":
            rec = {"type": "name", "label": e["label"], "person": person_for(lib, e["name"].strip())}
            errata = [x for x in errata if not (x["type"] == "name" and x["label"] == e["label"])]
            named.append(e["name"].strip())
        elif typ in ("asr", "slip", "speaker"):
            rec = {"type": typ, "sid": int(e["sid"]), "orig": e["orig"]}
            if typ == "asr":
                rec["text"] = e["text"]
            elif typ == "slip":
                rec["note"] = e["note"]
            else:
                sp = e["speaker"]
                rec["speaker"] = person_for(lib, sp[4:].strip()) if sp.startswith("new:") else sp
            term = (e.get("vocab") or "").strip()
            if term and term not in [v["term"] for v in vocab]:
                vocab.append({"term": term, "from": args.meeting})
        else:
            die(f"看不懂的勘誤類型：{typ}")
        rec["at"] = now()
        errata.append(rec)
        added += 1
    write_json(d / "errata.json", errata)
    write_json(lib / "vocabulary.json", vocab)
    t = build(lib, d)
    render(lib, d)
    update_index(lib, d)
    load_dotenv()  # voiceprints need pyannoteAI: offer them when this meeting used it or a key is set now
    need = [l for l, v in t["labels"].items() if v.get("person") and not people(lib)[v["person"]].get("voiceprint")
            ] if ((d / "speakers.json").exists() or os.environ.get("PYANNOTE_API_KEY")
                  or (cloud_env() and http("GET", f"{PA}/test", pa_headers(), timeout=20)[0] == 200)) else []
    out({"applied": added, "named": named, "stale_errata": t["stale_errata"], "vocabulary_terms": len(vocab),
         "can_enroll": need, "enroll_cost_eur": round(len(need) * VOICEPRINT_EUR, 3), "page": str(d / "index.html")})


def cmd_enroll(args):
    need_ffmpeg()
    load_dotenv()
    lib = library(args)
    d = meeting_dir(lib, args.meeting)
    t = build(lib, d)  # fresh: sentence flags (doubtful speaker, made-up text) decide which stretches are clean
    ppl, done, skipped = people(lib), [], []
    for lab, v in t["labels"].items():
        pid = v.get("person")
        if not pid or ppl[pid].get("voiceprint") or (args.label and lab != args.label):
            continue
        turns = clean_turns(d, t, lab)  # longest stretch of this voice with nobody else talking
        best = turns[0] if turns else None
        if not best or best[1] - best[0] < 3:
            skipped.append(ppl[pid]["name"])
            continue
        s, e = best
        if e - s > 30:  # API limit: 30 s
            mid_ = (s + e) / 2
            s, e = mid_ - 15, mid_ + 15
        with tempfile.TemporaryDirectory() as tmp:
            clip = Path(tmp) / "clip.wav"
            subprocess.run(["ffmpeg", "-y", "-v", "error", "-ss", f"{s:.2f}", "-to", f"{e:.2f}", "-i", str(audio_file(d)),
                            "-ac", "1", "-ar", "16000", str(clip)], check=True)
            ref = pa_upload(clip, f"voice-{pid}-{uuid.uuid4().hex[:6]}.wav")
            vp = pa_job("voiceprint", {"url": ref, "model": PA_MODEL}).get("voiceprint")
        if not vp:
            skipped.append(ppl[pid]["name"])
            continue
        ppl[pid].update({"voiceprint": vp, "model": PA_MODEL,
                         "source": {"meeting": d.name, "start": round(s, 2), "end": round(e, 2)}, "at": now()})
        write_json(lib / "speakers.json", ppl)
        done.append(ppl[pid]["name"])
    out({"enrolled": done, "skipped_no_clean_clip": skipped, "spent_eur": round(len(done) * VOICEPRINT_EUR, 3)})


def clean_turns(d: Path, t: dict, lab: str):
    """[(start, end)] stretches where only `lab` speaks, longest first. With pyannoteAI's result: its turns with
    nobody talking over them. Without it (a meeting transcribed with ElevenLabs only): runs of this speaker's
    consecutive sentences, gaps under 1 s, none of them marked as a doubtful speaker or as made-up text."""
    spk = read_json(d / "speakers.json", None)
    if spk:
        o = spk["output"]
        full = o.get("diarization") or []
        turns = [(s["start"], s["end"]) for s in (o.get("exclusiveDiarization") or full) if s["speaker"] == lab
                 and not any(x["speaker"] != lab and x["start"] < s["end"] and x["end"] > s["start"] for x in full)]
    else:
        turns, cur = [], None
        for s in t["sentences"]:
            ok = s["speaker"] == lab and s.get("conf") == "high" and not s.get("garbage")
            if ok and cur and s["start"] - cur[1] < 1.0:
                cur[1] = s["end"]
            else:
                if cur:
                    turns.append(tuple(cur))
                cur = [s["start"], s["end"]] if ok else None
        if cur:
            turns.append(tuple(cur))
    return sorted(turns, key=lambda x: x[0] - x[1])


def cmd_identify(args):
    """Match the library's voiceprints against a meeting that is already transcribed. The meeting's own speaker
    labels stay as they are (errata and sentence numbers depend on them); the result only suggests which label is
    which person, as name errata the user confirms."""
    need_ffmpeg()
    load_dotenv()
    lib = library(args)
    d = meeting_dir(lib, args.meeting)
    ppl = people(lib)
    prints = [{"label": pid, "voiceprint": p["voiceprint"]} for pid, p in ppl.items()
              if p.get("voiceprint") and p.get("model") == PA_MODEL][:50]
    if not prints:
        die("會議庫裡還沒有聲紋。先在一場會議裡幫發言者取名，再用 enroll 建聲紋。")
    audio = audio_file(d)
    hours = float(ffprobe(audio).get("duration", 0)) / 3600
    cost = round(max(hours, 20 / 3600) * PA_EUR_PER_HOUR, 3)
    settings = {"audio": sha256(audio), "model": PA_MODEL, "voiceprints": sorted(p["label"] for p in prints)}
    cache = read_json(d / "identify.json", None)
    fresh = not cache or cache.get("settings") != settings
    if args.estimate:
        out({"meeting": d.name, "duration_min": round(hours * 60, 1), "voiceprints": [ppl[p["label"]]["name"] for p in prints],
             "pyannote_eur": 0 if not fresh else cost, "reuses_last_result": not fresh})
        return
    spent = 0.0
    if args.response:  # a saved pyannoteAI identify result (no call, no charge)
        o = json.loads(Path(args.response).read_text("utf-8-sig"))
        cache = {"settings": settings, "output": o.get("output", o), "at": now()}
        write_json(d / "identify.json", cache)
    elif fresh:
        s, b = http("GET", f"{PA}/test", pa_headers(), timeout=20)
        if s != 200:
            die(api_error("pyannoteAI", s, b))
        ref = pa_upload(audio, f"meeting-{settings['audio'][:16]}.m4a")
        o = pa_job("identify", {"url": ref, "model": PA_MODEL, "exclusive": True, "voiceprints": prints,
                                "matching": {"threshold": MATCH_THRESHOLD, "exclusive": True}})
        cache = {"settings": settings, "output": o, "at": now()}
        write_json(d / "identify.json", cache)
        spent = cost
        meta = read_json(d / "meta.json", {})
        meta.setdefault("spent", []).append({"at": now(), "identify": True, "pyannote_eur": cost})
        write_json(d / "meta.json", meta)

    o = cache["output"]
    voice = {v["speaker"]: v for v in o.get("voiceprints") or []}
    segs = sorted((s["start"], s["end"], s["speaker"]) for s in (o.get("exclusiveDiarization") or o.get("diarization") or []))
    t = build(lib, d)
    names = t["names"]
    label_secs, ov = {}, {}  # seconds each label speaks; seconds of (label, pyannote voice) overlap
    for s in t["sentences"]:
        if s.get("garbage"):
            continue
        label_secs[s["speaker"]] = label_secs.get(s["speaker"], 0) + s["end"] - s["start"]
        i = bisect.bisect_right([x[0] for x in segs], s["end"])
        for a, b, sp in segs[max(0, i - 12):i]:
            x = min(b, s["end"]) - max(a, s["start"])
            if x > 0:
                ov.setdefault(s["speaker"], {}).setdefault(sp, 0.0)
                ov[s["speaker"]][sp] += x
    voice_secs = {}
    for a, b, sp in segs:
        voice_secs[sp] = voice_secs.get(sp, 0) + b - a
    found, errata = [], []
    for sp, v in voice.items():
        pid = v.get("match")
        if not pid or pid not in ppl:
            continue
        cands = sorted(((lab, x.get(sp, 0)) for lab, x in ov.items()), key=lambda c: -c[1])
        if not cands or cands[0][1] <= 0:
            continue
        lab, sec = cands[0]
        share = sec / max(label_secs.get(lab, 0), 1e-9)   # how much of this label is that voice
        cover = sec / max(voice_secs.get(sp, 0), 1e-9)   # how much of that voice falls in this label
        score = (v.get("confidence") or {}).get(pid)
        current = t["labels"].get(lab, {}).get("person")
        samples = sorted((s for s in t["sentences"] if s["speaker"] == lab and not s.get("garbage")
                          and any(a < s["end"] and b > s["start"] and x == sp for a, b, x in segs)),
                         key=lambda s: s["start"] - s["end"])[:2]
        strong = score is not None and score >= 80 and share >= 0.6 and cover >= 0.6
        item = {"label": lab, "now": names.get(lab, lab), "person": ppl[pid]["name"], "score": score,
                "share_of_label": round(share, 2), "share_of_voice": round(cover, 2),
                "also_in": [{"label": names.get(l, l), "seconds": round(x)} for l, x in cands[1:3] if x >= 10],
                "listen_at": [clock(s["start"]) for s in sorted(samples, key=lambda s: s["start"])],
                "verdict": ("已經是這個人" if current == pid else
                            "標記已是別人，請回聽" if current else
                            "很可能" if strong else "要回聽確認")}
        found.append(item)
        if not current and strong:
            errata.append({"type": "name", "label": lab, "name": ppl[pid]["name"]})
    unmatched = sorted(sp for sp, v in voice.items() if not v.get("match"))
    out({"meeting": d.name, "spent_eur": spent, "threshold": MATCH_THRESHOLD, "found": found,
         "voices_not_matched": len(unmatched),
         "suggested_errata": {"meeting": d.name, "errata": errata} if errata else None})


def add_second(lib: Path, d: Path, audio: Path, audio_hash: str, keyterms: list, words: Path = None,
               label: str = None) -> dict:
    """The second transcript, kept in stt-second.json: Gemini (charged, unless the free tier), or words from a file
    (free). Reused when nothing changed."""
    if words:
        want = {"audio": audio_hash, "engine": "import", "words": sha256(words)}
    else:
        want = {"audio": audio_hash, "engine": "gemini", "model": GEMINI_MODEL, "keyterms": keyterms}
    got = read_json(d / "stt-second.json", None)
    if got and got.get("settings") == want:
        if label and got.get("label") != label:
            got["label"] = label
            write_json(d / "stt-second.json", got)
        return {}
    resp = imported_words(words) if words else run_gemini(d, audio, want, lib, True)  # speakers come from the main one
    write_json(d / "stt-second.json", {"settings": want, "label": label or ("Gemini" if not words else "第二份"),
                                       "response": resp, "at": now()})
    if words:
        return {}
    return {"second_gemini_usd_if_paid": round(float(ffprobe(audio).get("duration", 0)) / 3600 * GEMINI_USD_PER_HOUR, 3)}


def cmd_second(args):
    """Attach a second transcript to a meeting that is already transcribed, and compare."""
    need_ffmpeg()
    load_dotenv()
    lib = library(args)
    d = meeting_dir(lib, args.meeting)
    audio = audio_file(d)
    if not args.words and not args.estimate and http("GET", f"{GEMINI}/models/{GEMINI_MODEL}",
                                                     auth("GEMINI_API_KEY", "x-goog-api-key"), timeout=20)[0] != 200:
        die("Gemini 金鑰不能用。先跑 setup 設定 Gemini，或用 --words 匯入現成的逐字結果。")
    hours = float(ffprobe(audio).get("duration", 0)) / 3600
    if args.estimate:
        out({"meeting": d.name, "duration_min": round(hours * 60, 1),
             "gemini": {"usd_if_paid": round(hours * GEMINI_USD_PER_HOUR, 3),
                        "free_tier": "免費，但上傳的錄音會被 Google 用來改善產品"}})
        return
    vocab = usable_keyterms([v["term"] for v in read_json(lib / "vocabulary.json", [])])
    spent = add_second(lib, d, audio, sha256(audio), vocab, Path(args.words) if args.words else None, args.label)
    if spent:
        meta = read_json(d / "meta.json", {})
        meta.setdefault("spent", []).append({"at": now(), **spent})
        write_json(d / "meta.json", meta)
    t = build(lib, d)
    render(lib, d)
    sec = t.get("second") or {}
    out({"meeting": d.name, "second": sec.get("label"), "disagree": {k: sec.get(k, 0) for k in ("high", "mid", "low")},
         "top": [{"at": clock(s["start"]), "level": s["alt"]["level"], "main": s["text"][:60], "second": s["alt"]["text"][:60],
                  "why": s["alt"]["why"][0]} for s in t["sentences"] if s.get("alt", {}).get("level") == "high"][:15],
         "spent": spent, "page": str(d / "index.html")})


# ---------- setup window ----------
# Keys are where new users get stuck: which site, which button, which permission, where to paste, and a key must
# never pass through the conversation. `setup` opens one small window that walks through it step by step: first the
# transcription service (ElevenLabs, Gemini, or both to compare; one choice shown at a time), then only the keys that
# choice needs, one per screen, then pyannoteAI (optional: asks first whether the user has a work or school email).
# Each key is checked with a free call before it is saved to .env (other lines kept); the choice is saved as
# MEETING_STT. `setkey` opens the same window at one service. First built by hand in a Codex session on 2026-12-14.

KEYS = {"elevenlabs": ("ELEVENLABS_API_KEY", "ElevenLabs", "https://elevenlabs.io/app/settings/api-keys"),
        "gemini": ("GEMINI_API_KEY", "Google AI Studio", "https://aistudio.google.com/apikey"),
        "pyannote": ("PYANNOTE_API_KEY", "pyannoteAI", "https://dashboard.pyannote.ai")}
NEEDS = {"elevenlabs": ["elevenlabs"], "gemini": ["gemini"], "both": ["elevenlabs", "gemini"], "antigravity": []}
CHOICE = {
    "antigravity": ("Antigravity 聽寫（不用金鑰）",
                    "由 Antigravity 的 Gemini 模型直接聽錄音，不用申請任何金鑰，轉文字不另外花錢（用 Antigravity "
                    "方案的額度）。在 Antigravity 裡用時它自己聽；在 Claude Code、Codex 裡用時，透過 antigravity-call "
                    "叫這台電腦上的 Antigravity。27 分鐘的會議約 6–7 分鐘聽完，字跟 ElevenLabs 約九成相同；"
                    "頁面不會標出沒把握的詞。"),
    "elevenlabs": ("只用 ElevenLabs",
                   "ElevenLabs Scribe：分發言者準，會用常用詞校正人名和專有名詞，頁面會標出沒把握的詞。"
                   "免費方案每月 10,000 credits，約可轉 5 小時，超過要付費。"),
    "gemini": ("只用 Google Gemini",
               "Google Gemini：免費方案不收費，但上傳的錄音會被 Google 用來改善產品；公司會議建議開付費，"
               "約 US$0.19／小時。一次只能在 15 分鐘內分發言者，長會議要搭配 pyannoteAI 才分得準。"),
    "both": ("兩家都用，交叉比對",
             "用 ElevenLabs 做主要的逐字稿，再用 Gemini 轉一份來比對，頁面上會標出兩家聽到不同的地方"
             "（例如數字、有沒有），只回聽那些句子就好。兩家的費用都要算，要設兩把金鑰。"),
}
SPEAKERS = {
    "stt": ("轉文字的一方順便分",
            "不另外花錢，也不用金鑰。頁面上顯示「發言者 1、2…」，每場要自己幫發言者取名。"),
    "pyannote": ("pyannoteAI 聲紋認人",
                 "專門分發言者的服務。建好聲紋後，之後的會議會自動標上名字，約 €0.11／小時（新帳號 30 天免費）。"
                 "目前只接受公司或學校信箱註冊，Gmail 這類個人信箱不行。"),
}


def ag_text(ag: dict) -> str:
    if ag.get("inside"):
        return "✓ 目前就在 Antigravity 裡，可以直接用"
    if ag.get("signed_in"):
        return "✓ 這台電腦的 Antigravity（agy）已經登入，可以用"
    if ag.get("agy"):
        return "✗ 已經裝了 agy，但還沒登入：在終端機跑 agy login"
    return "✗ 這台電腦還沒裝 Antigravity 的指令列版（agy），選了之後 AI 會說明怎麼裝"


def key_status(service: str, k: str) -> dict:
    """{"ok": True | False | None (could not check), ...plan and credits for ElevenLabs}. Free calls only."""
    if not k:
        return {"ok": False, "why": "沒有設定"}
    if service == "pyannote":
        s, _ = http("GET", f"{PA}/test", {"Authorization": f"Bearer {k}"}, timeout=20)
        return {"ok": True} if s == 200 else {"ok": False if s in (401, 403) else None}
    if service == "gemini":
        s, _ = http("GET", f"{GEMINI}/models/{GEMINI_MODEL}", {} if k == "proxy" else {"x-goog-api-key": k}, timeout=20)
        if s == 404:
            return {"ok": False, "why": f"金鑰可以用，但這個帳號查不到 {GEMINI_MODEL}"}
        return {"ok": True} if s == 200 else {"ok": False if s in (400, 401, 403) else None}
    s, b = http("GET", f"{EL}/user/subscription", {"xi-api-key": k}, timeout=20)
    if s == 200:
        sub = json.loads(b)
        return {"ok": True, "plan": sub.get("tier"),
                "credits_left": (sub.get("character_limit") or 0) - (sub.get("character_count") or 0)}
    if s == 401 and b"missing_permissions" in b:  # a key limited to speech-to-text is still a real key
        return {"ok": True}
    return {"ok": False if s in (401, 403) else None}


def env_value(env: Path, name: str) -> str:
    if env.exists():
        for line in env.read_text("utf-8", errors="replace").splitlines():
            m = re.match(r"\s*(?:export\s+)?([A-Z_][A-Z0-9_]*)\s*=\s*(.*)\s*$", line)
            if m and m.group(1) == name:
                return m.group(2).strip().strip("'\"")
    return os.environ.get(name, "")


def save_key(env: Path, name: str, k: str):
    old = env.read_bytes() if env.exists() else b""
    nl = b"\r\n" if b"\r\n" in old else b"\n"
    line = f"{name}={k}".encode("ascii")
    pat = rb"(?m)^[ \t]*(?:export[ \t]+)?" + name.encode() + rb"[ \t]*=[^\r\n]*"
    if re.search(pat, old):
        data = re.sub(pat, lambda _: line, old)
    else:
        data = old + (nl if old and not old.endswith(b"\n") else b"") + line + nl
    env.parent.mkdir(parents=True, exist_ok=True)
    tmp = env.with_name(env.name + ".tmp")
    tmp.write_bytes(data)
    tmp.replace(env)


def status_text(service: str, st: dict) -> str:
    if st.get("ok"):
        extra = f"（{st['plan']} 方案，剩 {st['credits_left']:,} credits）" if st.get("plan") else ""
        return f"✓ 已設定，可以用{extra}"
    if st.get("skipped"):
        return "— 跳過（發言者要每場手動取名）"
    if st.get("why") and st["why"] not in ("沒有設定",):
        return "✗ " + st["why"]
    if st.get("ok") is None and st.get("why") != "沒有設定":
        return "？ 連不上，沒辦法確認"
    return "✗ 還沒設定" if st.get("why") == "沒有設定" else "✗ 金鑰無效，要換一把"


STEPS = {
    "elevenlabs": [
        "按下面的「開啟 ElevenLabs 網頁」，登入；沒有帳號就免費註冊一個。",
        "在 API Keys 頁面建立一把新的金鑰，名稱可以寫 meeting-transcript。",
        "權限只開 Speech to Text，其他都關掉；想控制花費的話，順便設用量上限。",
        "建好後複製金鑰，貼在下面的框裡，按「驗證並儲存」。",
    ],
    "gemini": [
        "按下面的「開啟 Google AI Studio 網頁」，用 Google 帳號登入。",
        "按 Create API key（建立 API 金鑰），選一個專案，或讓它幫你建一個新的。",
        "複製金鑰，貼在下面的框裡，按「驗證並儲存」。",
    ],
    "pyannote": [
        "按下面的「開啟 pyannoteAI 網頁」，用公司或學校信箱註冊（新帳號 30 天免費，不用信用卡）。",
        "登入後在左邊選 API Keys，建立一把新的金鑰。",
        "複製金鑰，貼在下面的框裡，按「驗證並儲存」。",
    ],
}
KEY_TITLE = {"elevenlabs": "ElevenLabs 金鑰", "gemini": "Google Gemini 金鑰", "pyannote": "pyannoteAI 金鑰"}
KEY_SUB = {"elevenlabs": "用來把錄音轉成文字。",
           "gemini": "用來把錄音轉成文字。免費方案上傳的錄音會被 Google 用來改善產品，公司會議建議在 AI Studio 開啟付費。",
           "pyannote": "用公司或學校信箱註冊。"}


def run_setup(env: Path, only=None, lib=None, found=(), env_fixed=False, ag=None, timeout_min=20, cloud=None) -> dict:
    """The setup window: library, how to transcribe, how to tell speakers apart, and only the keys those need.
    What is already set shows a check mark; when everything is set, one click (「沿用」) closes it.
    Returns what was chosen and each key's status; never a key."""
    import queue
    import threading
    import tkinter as tk
    import webbrowser
    from tkinter import filedialog, ttk

    ag = ag or {}
    if not lib and found:
        # 2026-12-17: with no --library the overview read the .env of the current folder (Antigravity ticked), then
        # step 1 picked the library found on this computer and its .env (ElevenLabs). Start from that library.
        lib = Path(found[0]["path"])
        if not env_fixed:
            env = lib.parent / ".env"
    root = tk.Tk()
    root.title("會議逐字稿：設定")
    root.resizable(False, False)
    font = cjk_font(root) or "TkDefaultFont"
    style = ttk.Style(root)
    style.configure(".", font=(font, 11))
    style.configure("Title.TLabel", font=(font, 16, "bold"))
    style.configure("Ok.TLabel", foreground="#1f7a3a")
    style.configure("Bad.TLabel", foreground="#b3261e")
    style.configure("Muted.TLabel", foreground="#5f6368")
    style.configure("Choice.TRadiobutton", font=(font, 12))
    W = 540
    state = {"ffmpeg": bool(find_ffmpeg()), "env": env, "closed_by": "closed", "interacted": False}
    st = {}
    lib_var = tk.StringVar(value=str(lib) if lib else "")
    engine = tk.StringVar()
    speakers = tk.StringVar()
    extra = []   # folders picked with 「選其他資料夾」

    def setting(name):
        return env_value(state["env"], name) or os.environ.get(name, "")

    def load():
        """Key statuses and earlier choices from the current .env (it moves when the library does)."""
        for s in KEYS:
            st[s] = key_status(s, setting(KEYS[s][0]))
        e = setting("MEETING_STT")
        engine.set(e if e in NEEDS else "antigravity" if ag.get("ok") and not st["elevenlabs"].get("ok")
                   and not st["gemini"].get("ok") else
                   "gemini" if st["gemini"].get("ok") and not st["elevenlabs"].get("ok") else "elevenlabs")
        sp = setting("MEETING_SPEAKERS")
        speakers.set(sp if sp in SPEAKERS else "pyannote" if st["pyannote"].get("ok") else "stt")
    load()
    body = ttk.Frame(root, padding=24)
    body.pack(fill="both")
    q = queue.Queue()

    def nb(text):  # Tk wraps at the last space that fits ("Speech to / Text"); without spaces it wraps between characters
        return text.replace(" ", " ")

    def clear():
        for w in body.winfo_children():
            w.destroy()

    def title(text, sub=None):
        ttk.Label(body, text=text, style="Title.TLabel").pack(anchor="w")
        if sub:
            ttk.Label(body, text=nb(sub), wraplength=W, style="Muted.TLabel").pack(anchor="w", pady=(6, 0))

    def touched(cmd):
        def run(*a):
            state["interacted"] = True
            return cmd(*a)
        return run

    def buttons(*spec):  # (text, command, primary) from right to left
        row = ttk.Frame(body)
        row.pack(fill="x", pady=(20, 0))
        for text, cmd, primary in spec:
            ttk.Button(row, text=text, command=touched(cmd), default="active" if primary else "normal").pack(side="right", padx=(8, 0))
        return row

    def line(parent, label, text, ok):
        row = ttk.Frame(parent)
        row.pack(fill="x", pady=3)
        ttk.Label(row, text=label, width=14).pack(side="left", anchor="n")
        ttk.Label(row, text=nb(text), wraplength=W - 130,
                  style="Ok.TLabel" if ok else "Bad.TLabel" if text.startswith("✗") else "Muted.TLabel").pack(side="left")

    def status_row(parent, service, label):
        line(parent, label, status_text(service, st[service]), st[service].get("ok"))

    def engine_ok():
        e = engine.get()
        return bool(ag.get("ok")) if e == "antigravity" else all(st[s].get("ok") for s in NEEDS[e])

    def ready():
        return bool(lib_var.get()) and engine_ok() and (speakers.get() != "pyannote" or st["pyannote"].get("ok"))

    def summary(box):
        lv = lib_var.get()
        line(box, "會議庫", ("✓ " + lv) if lv else "✗ 還沒選", bool(lv))
        e = engine.get()
        line(box, "轉文字", CHOICE[e][0], False)
        if e == "antigravity":
            line(box, "", ag_text(ag), ag.get("ok"))
        for s in NEEDS[e]:
            status_row(box, s, "　" + {"elevenlabs": "ElevenLabs", "gemini": "Google Gemini"}[s])
        line(box, "分說話人", SPEAKERS[speakers.get()][0], False)
        if speakers.get() == "pyannote":
            status_row(box, "pyannote", "　pyannoteAI")
        line(box, "ffmpeg", "✓ 已安裝" if state["ffmpeg"] else "✗ 還沒裝（關掉視窗後，AI 會問你要不要裝）", state["ffmpeg"])

    def flow():
        """The pages after the overview, in order."""
        if only:
            return [("key", only)]
        return ([("library", None), ("choose", None)] + [("key", s) for s in NEEDS[engine.get()]]
                + [("speakers", None)] + ([("key", "pyannote")] if speakers.get() == "pyannote" else []))

    def go(i):
        pages = flow()
        if i < 0:
            return intro() if not only else close("closed")
        if i >= len(pages):
            return done()
        kind, service = pages[i]
        n = f"第 {i + 1} 步：" if not only else ""
        if kind == "library":
            library_page(n, i)
        elif kind == "choose":
            choose(n, i)
        elif kind == "speakers":
            speakers_page(n, i)
        else:
            nxt = (lambda: go(i + 1))
            key_page(service, n + KEY_TITLE[service], KEY_SUB[service], nxt, lambda: go(i - 1))

    def close(how):
        state["closed_by"] = how
        if how in ("kept", "done") and not only:   # 「沿用」 keeps the defaults shown, so write them down too
            for name, v in (("MEETING_STT", engine.get()), ("MEETING_SPEAKERS", speakers.get())):
                if setting(name) != v:
                    try:
                        save_key(state["env"], name, v)
                    except OSError:
                        state["save_failed"] = str(state["env"])
        root.destroy()

    def intro():
        clear()
        if ready():
            title("確認設定", "這個 session 第一次用會議逐字稿，先確認一下設定。都打勾了，按「沿用」就可以開始；"
                             "要改就按「修改設定」。金鑰不會出現在跟 AI 的對話裡。")
        else:
            title("設定會議逐字稿", "一步一步選好會議庫、轉文字和分說話人的方式，需要金鑰的才會問金鑰。"
                                  "金鑰不會出現在跟 AI 的對話裡。")
        box = ttk.Frame(body)
        box.pack(fill="x", pady=(16, 0))
        summary(box)
        if ready():
            buttons(("沿用", lambda: close("kept"), True), ("修改設定", lambda: go(0), False))
        else:
            buttons(("開始", lambda: go(0), True), ("關閉", lambda: close("closed"), False))

    def library_page(n, i):
        clear()
        title(n + "會議庫放哪裡", "會議庫存放每場會議的逐字稿、聲紋和常用詞。用過的會記起來，下次會自動找到；"
                                "金鑰存在會議庫旁邊的 .env。")
        radios = ttk.Frame(body)
        radios.pack(fill="x", pady=(14, 0))
        paths = [f["path"] for f in found] + [p for p in extra if p not in [f["path"] for f in found]]
        if lib_var.get() and lib_var.get() not in paths:
            paths.insert(0, lib_var.get())
        counts = {f["path"]: f["meetings"] for f in found}
        for p_ in paths:
            ttk.Radiobutton(radios, text=nb(p_ + (f"（{counts[p_]} 場會議）" if p_ in counts else "")), value=p_,
                            variable=lib_var, style="Choice.TRadiobutton").pack(anchor="w", pady=2)
        if not paths:
            ttk.Label(radios, text="這台電腦上還沒有會議庫，選一個自己的資料夾來放。", style="Muted.TLabel").pack(anchor="w")
        msg = tk.StringVar()
        msg_label = ttk.Label(body, textvariable=msg, wraplength=W, style="Bad.TLabel")

        def pick():
            d = filedialog.askdirectory(parent=root, title="選會議庫要放的資料夾")
            if not d:
                return
            p_ = Path(d).resolve()
            if not is_library(p_) and p_.name != "meeting-library":
                p_ = p_ / "meeting-library"
            if app_folder(p_):
                msg.set("這是程式自己的資料夾，請選一個自己的資料夾（例如「文件」底下）。")
                return
            extra.append(str(p_))
            lib_var.set(str(p_))
            library_page(n, i)
        ttk.Button(body, text="選其他資料夾…", command=touched(pick)).pack(anchor="w", pady=(10, 0))
        msg_label.pack(anchor="w", pady=(8, 0))

        def next_():
            if not lib_var.get():
                msg.set("先選一個會議庫，或按「選其他資料夾…」。")
                return
            p_ = Path(lib_var.get())
            try:
                (p_ / "meetings").mkdir(parents=True, exist_ok=True)
            except OSError:
                msg.set(f"沒辦法在 {p_} 建立資料夾，請換一個位置。")
                return
            if not env_fixed and state["env"] != p_.parent / ".env":
                state["env"] = p_.parent / ".env"
                load()
            go(i + 1)
        buttons(("下一步", next_, True), ("上一步", lambda: go(i - 1), False))

    def choose(n, i):
        clear()
        title(n + "選轉文字的方式", "選一個，下面會說明它的特點；之後隨時可以再開設定改掉。")
        radios = ttk.Frame(body)
        radios.pack(fill="x", pady=(14, 0))
        about = tk.StringVar()

        def show():
            e = engine.get()
            about.set(nb(CHOICE[e][1] + ("\n\n" + ag_text(ag) if e == "antigravity" else "")))
        for key_, (label, _) in CHOICE.items():
            ttk.Radiobutton(radios, text=label, value=key_, variable=engine, command=show,
                            style="Choice.TRadiobutton").pack(anchor="w", pady=2)
        box = ttk.Frame(body, padding=(12, 10), relief="groove")
        box.pack(fill="x", pady=(12, 0))
        ttk.Label(box, textvariable=about, wraplength=W - 30).pack(anchor="w")
        show()

        def next_():
            try:
                save_key(state["env"], "MEETING_STT", engine.get())
            except OSError:
                about.set(f"寫不進 {state['env']}，請確認檔案可以寫入後再試一次。")
                return
            go(i + 1)
        buttons(("下一步", next_, True), ("上一步", lambda: go(i - 1), False))

    def speakers_page(n, i):
        clear()
        title(n + "分說話人", "逐字稿上誰說了哪句話，要用哪種方式分。")
        radios = ttk.Frame(body)
        radios.pack(fill="x", pady=(14, 0))
        about = tk.StringVar()

        def show():
            s = speakers.get()
            extra_ = ""
            if s == "pyannote":
                extra_ = "\n\n" + status_text("pyannote", st["pyannote"])
            about.set(nb(SPEAKERS[s][1] + extra_))
        for key_, (label, _) in SPEAKERS.items():
            ttk.Radiobutton(radios, text=label, value=key_, variable=speakers, command=show,
                            style="Choice.TRadiobutton").pack(anchor="w", pady=2)
        box = ttk.Frame(body, padding=(12, 10), relief="groove")
        box.pack(fill="x", pady=(12, 0))
        ttk.Label(box, textvariable=about, wraplength=W - 30).pack(anchor="w")
        show()

        def next_():
            try:
                save_key(state["env"], "MEETING_SPEAKERS", speakers.get())
            except OSError:
                about.set(f"寫不進 {state['env']}，請確認檔案可以寫入後再試一次。")
                return
            go(i + 1)
        buttons(("下一步", next_, True), ("上一步", lambda: go(i - 1), False))

    def key_page(service, step_title, sub, next_page, back_page, replacing=False):
        clear()
        name, label, url = KEYS[service]
        title(step_title, sub)
        if st[service].get("ok") and not replacing:
            ttk.Label(body, text=status_text(service, st[service]), style="Ok.TLabel").pack(anchor="w", pady=(16, 0))
            buttons(("下一步", next_page, True),
                    ("換一把金鑰", lambda: key_page(service, step_title, sub, next_page, back_page, True), False),
                    ("上一步", back_page, False))
            return
        steps = ttk.Frame(body)
        steps.pack(fill="x", pady=(12, 0))
        for k_, text in enumerate(STEPS[service], 1):
            r = ttk.Frame(steps)
            r.pack(fill="x", pady=2)
            ttk.Label(r, text=f"{k_}.", width=3).pack(side="left", anchor="n")
            ttk.Label(r, text=nb(text), wraplength=W - 30).pack(side="left", anchor="w")
        ttk.Button(body, text=f"開啟 {label} 網頁", command=touched(lambda: webbrowser.open(url))).pack(anchor="w", pady=(12, 10))
        entry = ttk.Entry(body, width=56, show="●")
        entry.pack(fill="x")
        msg = tk.StringVar(value="金鑰只送到 " + label + " 驗證，通過才存起來。" + (
            "這是雲端的機器：金鑰只存在這次的工作裡，工作結束就會消失；要每次都能用，之後再設在平台的 secrets。"
            if cloud else ""))
        msg_label = ttk.Label(body, textvariable=msg, wraplength=W + 40, style="Muted.TLabel")
        msg_label.pack(anchor="w", pady=(8, 0))
        spec = [("驗證並儲存", lambda: submit(), True)]
        if service == "pyannote" and not only:
            spec.append(("改成順便分", skip_pyannote, False))
        spec.append(("上一步", back_page, False))
        row = buttons(*spec)

        def poll():
            if q.empty():
                root.after(150, poll)
                return
            res, k = q.get()
            if res.get("ok"):
                try:
                    save_key(state["env"], name, k)
                except OSError:
                    msg.set(f"寫不進 {state['env']}，請確認檔案可以寫入後再試一次。")
                    msg_label.configure(style="Bad.TLabel")
                    entry.config(state="normal")
                    return
                st[service] = res
                next_page()
                return
            msg.set(res["why"] + "。" if res.get("why") else
                    "金鑰被拒絕了，請回到網頁重新複製一次（只複製金鑰本身）。" if res.get("ok") is False
                    else "連不上 " + label + "，沒辦法驗證，金鑰沒有存。請確認網路後再試一次。")
            msg_label.configure(style="Bad.TLabel")
            entry.config(state="normal")
            for b in row.winfo_children():
                b.config(state="normal")
            entry.focus_set()

        def submit(_=None):
            state["interacted"] = True
            k = entry.get().strip()
            entry.delete(0, "end")
            if not k or not k.isascii() or not k.isprintable() or " " in k:
                msg.set("請只貼上金鑰本身。")
                msg_label.configure(style="Bad.TLabel")
                return
            entry.config(state="disabled")
            for b in row.winfo_children():
                b.config(state="disabled")
            msg.set("正在驗證金鑰…")
            msg_label.configure(style="Muted.TLabel")
            threading.Thread(target=lambda: q.put((key_status(service, k), k)), daemon=True).start()
            root.after(150, poll)

        entry.bind("<Return>", submit)
        root.after(200, entry.focus_force)

    def skip_pyannote():
        speakers.set("stt")
        try:
            save_key(state["env"], "MEETING_SPEAKERS", "stt")
        except OSError:
            pass
        done()

    def done():
        clear()
        if only:
            ok = st[only].get("ok")
            title("設定完成" if ok else "還差一步", "回到跟 AI 的對話繼續。" if ok else "金鑰還沒設定好。可以回上一步再試。")
            box = ttk.Frame(body)
            box.pack(fill="x", pady=(16, 0))
            status_row(box, only, KEYS[only][1])
            buttons(("完成", lambda: close("done"), True), ("上一步", lambda: go(0), False))
            return
        title("設定完成" if ready() else "還差一步",
              "回到跟 AI 的對話，就可以開始轉逐字稿。" if ready() else
              "下面打叉的還沒設定好。可以回上一步再試，或先關掉，回到對話跟 AI 說卡在哪裡。")
        box = ttk.Frame(body)
        box.pack(fill="x", pady=(16, 0))
        summary(box)
        ttk.Label(body, text=f"設定存放位置：{state['env']}", wraplength=W, style="Muted.TLabel").pack(anchor="w", pady=(16, 0))
        buttons(("完成", lambda: close("done"), True), ("上一步", lambda: go(len(flow()) - 1), False))

    intro() if not only else go(0)
    root.protocol("WM_DELETE_WINDOW", lambda: close("closed"))
    root.after(int(timeout_min * 60000), lambda: close("timeout"))
    root.update_idletasks()
    root.geometry(f"+{(root.winfo_screenwidth() - root.winfo_reqwidth()) // 2}+{(root.winfo_screenheight() - 600) // 2}")
    root.attributes("-topmost", True)
    root.after(6000, lambda: root.attributes("-topmost", False))
    root.mainloop()
    keys = {s: {k: v for k, v in x.items() if k in ("ok", "plan", "credits_left", "why")} for s, x in st.items()}
    if only:
        return {"env": str(state["env"]), "closed_by": state["closed_by"], only: keys[only]}
    return {"env": str(state["env"]), "closed_by": state["closed_by"], "interacted": state["interacted"],
            **({"save_failed": state["save_failed"]} if state.get("save_failed") else {}),
            "ready": ready(), "library": lib_var.get() or None, "engine": engine.get(),
            "speakers": speakers.get(), "antigravity": ag.get("ok"), **keys}


def cmd_setup(args):
    only = getattr(args, "service", None)
    cloud = cloud_env()
    if cloud == "headless" and args.wait_desktop > 0:
        # 2026-12-16: in a Codex cloud task the desktop only shows up after the user opens its 桌面 panel; wait for it
        # instead of giving up, so the AI does not invent another way (it made a web page for keys once).
        end = time.time() + args.wait_desktop
        while cloud == "headless" and time.time() < end:
            time.sleep(3)
            cloud = cloud_env()
    if cloud == "headless":
        die(f"等了 {args.wait_desktop:g} 秒還是沒看到桌面。請使用者確認已經打開平台的桌面面板（Codex 雲端：任務右邊「雲端環境」"
            "裡的「桌面」），等它連上後再跑一次 setup。平台沒有桌面面板，才照 references/credentials.md 設 secrets"
            "（Codex 要開新的工作才生效，要跟使用者講清楚）。不要改用網頁或對話收金鑰。")
    if cloud in ("claude-cloud", "cloud"):
        die("這個環境沒有使用者看得到的桌面，開不了視窗。改在對話裡帶：見 SKILL.md 的「雲端 session」和 "
            "references/credentials.md；金鑰放在雲端環境的設定裡，一次一把，金鑰不經過對話。")
    font, err = None, None
    # 2026-12-17: a Codex cloud desktop that had just started refused the first window (Xlib printed "Authorization
    # required" on its own; the Python error only said it could not connect), and the AI spent minutes debugging X.
    # The same setup worked a minute later. On a cloud desktop, keep trying for a while, looking for the cookie again.
    wait = min(max(args.wait_desktop, 0), 90) if cloud == "cloud-desktop" else 0
    end = time.time() + wait
    while True:
        try:
            import tkinter as tk
            r = tk.Tk()
            font = cjk_font(r)
            r.destroy()
            err = None
            break
        except ImportError as e:
            err = e
            break
        except Exception as e:
            err = e
            if time.time() >= end:
                break
            time.sleep(5)
            a = find_xauth(os.environ.get("DISPLAY", ""))
            if a:
                os.environ["XAUTHORITY"] = a
    if err is not None:
        if cloud == "cloud-desktop" and not isinstance(err, ImportError):
            die(f"雲端桌面還沒準備好，或拒絕開視窗（試了 {wait:g} 秒）。通常是桌面剛啟動。請使用者確認桌面面板裡看得到畫面，"
                "再跑一次 $MT setup（可以放背景跑）。不要自己去查 X 伺服器、字型或通行證，不要自己寫程式開視窗，"
                "也不要改在對話裡收金鑰。錯誤：" + str(err)[:200])
        if "authoriz" in str(err).lower():
            die("雲端桌面拒絕開視窗：找不到桌面的通行證（XAUTHORITY）。不是使用者的問題，不要叫使用者改用別的方式。"
                "找出桌面程式用的 Xauthority 檔（例如 ps -eo args | grep -- -auth，或 cat /proc/<桌面程式的 pid>/environ "
                "裡的 XAUTHORITY），設成環境變數 XAUTHORITY 後再跑一次 setup。")
        die("這個環境開不了視窗（沒有 tkinter 或沒有桌面）。改在對話裡一步一步帶使用者做，見 references/credentials.md。"
            + ("Linux 上要先裝 tkinter：sudo apt-get install -y python3-tk（沒有 sudo 就拿掉 sudo 試一次），裝好再跑 setup。"
               if sys.platform.startswith("linux") else ""))
    if not font and sys.platform.startswith("linux"):
        die("這台機器沒有中文字型，視窗上的字會變成空白。先裝字型：sudo apt-get install -y fonts-noto-cjk"
            "（沒有 sudo 就拿掉 sudo 試一次），裝好再跑一次 setup。不要改用別的方式做設定畫面。")
    load_dotenv()
    lib = lib_path(args) if lib_chosen(args) else None
    env = Path(args.env).resolve() if args.env else lib.parent / ".env" if lib else Path.cwd() / ".env"
    res = run_setup(env, only, lib=lib, found=[] if only else find_libraries(), env_fixed=bool(args.env),
                    ag=None if only else antigravity_status(), timeout_min=args.timeout, cloud=cloud)
    if res.get("library"):
        remember(Path(res["library"]))
    out(res)  # never the key itself



# ---------- local page server ----------
# Without artifacts (Codex, Antigravity) the pages are served from <library>/meetings by one local server. Checking
# "does /<meeting>/index.html answer 200" is not enough: on 2026-12-15 port 8765 still served another library that
# had a meeting with the same ID, so the page it showed was an old copy. Each library gets a random ID in
# meetings/library-id.txt; a server is reused only when it serves that same ID.

SERVE_PORTS = range(8765, 8785)


def library_id(lib: Path) -> str:
    f = lib / "meetings" / "library-id.txt"
    if not f.exists():
        f.write_text(uuid.uuid4().hex + "\n", "utf-8")
    return f.read_text("utf-8").strip()


def port_state(port: int, lid: str) -> str:
    """"ours" (serves this library), "free" (nothing listening) or "taken" (anything else)."""
    import socket
    try:
        socket.create_connection(("127.0.0.1", port), timeout=1).close()
    except OSError:
        return "free"
    s, b = http("GET", f"http://127.0.0.1:{port}/library-id.txt", timeout=3)
    return "ours" if s == 200 and b.decode("utf-8", "replace").strip() == lid else "taken"


def serve_out(url, **kw):
    """On a cloud machine whose desktop the user watches (Codex cloud's Desktop panel), open the page there."""
    if cloud_env() == "cloud-desktop":
        import webbrowser
        try:
            kw["opened_on_cloud_desktop"] = webbrowser.open(url)
        except Exception:
            kw["opened_on_cloud_desktop"] = False
        kw["note"] = ("頁面開在雲端機器的桌面上：請使用者在 Desktop 面板看" if kw["opened_on_cloud_desktop"] else
                      "雲端桌面上沒有瀏覽器可以開：改照 SKILL.md 的「雲端 session」第 6 點")
    out({"url": url, **kw})


def cmd_serve(args):
    if cloud_env() and cloud_env() not in ("codespaces", "cloud-desktop"):   # those two can show the page to the user
        die("這是雲端環境，localhost 的頁面使用者打不開。有 artifact 發布工具時，把會議資料夾的 index.html 和 audio.mp3 "
            "發布成 artifact；沒有的話先問使用者，再把會議庫 commit＋push，請使用者在自己電腦上 pull 後跑 serve。")
    lib = library(args)
    lid = library_id(lib)
    tail = (urllib.parse.quote(args.meeting) + "/") if args.meeting else ""
    if args.meeting:
        meeting_dir(lib, args.meeting)
    for port in SERVE_PORTS:
        state = port_state(port, lid)
        if state == "ours":
            serve_out(f"http://localhost:{port}/{tail}", started=False)
            return
        if state == "taken":
            continue
        kw = ({"creationflags": subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == "nt"
              else {"start_new_session": True})
        subprocess.Popen([sys.executable, "-m", "http.server", str(port), "--bind", "127.0.0.1",
                          "--directory", str(lib / "meetings")], stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True, **kw)
        for _ in range(20):
            time.sleep(0.5)
            if port_state(port, lid) == "ours":
                serve_out(f"http://localhost:{port}/{tail}", started=True, port=port)
                return
        die(f"在 {port} 埠開不了本機伺服器（可能是環境不允許在背景執行程式）。請改給使用者檔案路徑："
            f"{lib / 'meetings' / (args.meeting or '')}")
    die(f"{SERVE_PORTS.start}–{SERVE_PORTS.stop - 1} 埠都被別的程式占用了。")


# ---------- getting a big recording in, and making it smaller ----------
# 2026-12-16: a Codex cloud task refused a 61-minute M4A (chat attachments stop at about 32 MB). The agent then
# built its own upload-and-split page and transcribed three pieces as if they were three meetings. These three
# commands do the same jobs the agreed way: `receive` is the upload site (the browser sends the file in small
# pieces and this end puts the original back together), `pack` makes a recording smaller and, only if it is still
# too big, cuts it into parts for carrying, and `join` puts parts back into one recording before transcribing.

RECEIVE_PAGE = """<!doctype html><html lang="zh-Hant"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>上傳會議錄音</title>
<style>body{font:16px/1.6 system-ui,"Microsoft JhengHei",sans-serif;max-width:560px;margin:40px auto;padding:0 16px;color:#202124}
h1{font-size:22px}.muted{color:#5f6368;font-size:14px}button{font-size:16px;padding:8px 20px;margin-top:12px}
progress{width:100%;height:18px;margin-top:16px}#msg{margin-top:12px}.ok{color:#1f7a3a}.bad{color:#b3261e}</style></head>
<body><h1>上傳會議錄音</h1>
<p class="muted">選原始錄音檔就好，不用先壓縮或切檔：檔案會在你的瀏覽器裡切成小塊傳上去，傳完在雲端接回原本的檔案。
中途斷線再按一次「上傳」，已經傳好的部分會跳過。錄音只會傳到這個工作的雲端機器。</p>
<input type="file" id="f" accept="audio/*,video/*,.m4a,.mp3,.wav,.mp4,.aac,.ogg,.opus,.webm,.flac">
<br><button id="go">上傳</button><progress id="p" max="1" value="0" hidden></progress><div id="msg"></div>
<script>
const CHUNK=__CHUNK__,base=location.pathname.replace(/\\/?$/,"/");
const $=id=>document.getElementById(id),say=(t,c)=>{$("msg").textContent=t;$("msg").className=c||""};
async function post(u,b){for(let i=0;i<4;i++){try{const r=await fetch(u,{method:"POST",body:b});if(r.ok)return r.json();
 if(r.status<500)throw new Error(await r.text())}catch(e){if(i==3)throw e}await new Promise(r=>setTimeout(r,1500*(i+1)))}}
$("go").onclick=async()=>{const f=$("f").files[0];if(!f){say("先選一個錄音檔。","bad");return}
 $("go").disabled=true;const n=Math.ceil(f.size/CHUNK),id=(f.name+"|"+f.size+"|"+f.lastModified).replace(/[^\\w.|-]/g,"_");
 const q="?id="+encodeURIComponent(id)+"&name="+encodeURIComponent(f.name)+"&size="+f.size+"&total="+n;
 try{const st=await (await fetch(base+"status"+q)).json();const have=new Set(st.have);$("p").hidden=false;
  for(let i=0;i<n;i++){$("p").value=i/n;say("上傳中… "+Math.round(100*i/n)+"%（"+(f.size/1048576).toFixed(1)+" MB）");
   if(!have.has(i))await post(base+"chunk"+q+"&index="+i,f.slice(i*CHUNK,Math.min(f.size,(i+1)*CHUNK)))}
  say("傳完了，正在接回原檔…");const r=await post(base+"done"+q,"");$("p").value=1;
  say("完成：已收到 "+r.name+"（"+(r.size/1048576).toFixed(1)+" MB）。回到跟 AI 的對話繼續就好。","ok")}
 catch(e){say("上傳中斷："+e.message+"。再按一次「上傳」會從斷掉的地方繼續。","bad")}
 $("go").disabled=false};
</script></body></html>"""


def safe_name(name: str) -> str:
    name = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', "_", Path(name).name).strip(" .")
    return name[:120] or "recording"


def cmd_receive(args):
    """The upload site: serves one page under a random path, stores chunks, rebuilds the original in inbox/."""
    import http.server
    import secrets
    lib = library(args)
    inbox = lib / "inbox"
    parts = inbox / ".partial"
    parts.mkdir(parents=True, exist_ok=True)
    token = secrets.token_urlsafe(12)
    chunk = int(args.chunk_mb * 1024 * 1024)
    done = {}

    class H(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def reply(self, code, body, ctype="application/json; charset=utf-8"):
            data = body.encode("utf-8") if isinstance(body, str) else body
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        def parsed(self):
            u = urllib.parse.urlsplit(self.path)
            if not u.path.startswith(f"/{token}/"):
                return None, {}
            q = {k: v[0] for k, v in urllib.parse.parse_qs(u.query).items()}
            return u.path[len(token) + 2:], q

        def folder(self, q):
            fid = re.sub(r"[^\w.|-]", "_", q.get("id", ""))[:200]
            if not fid:
                raise ValueError("缺少檔案代號")
            return parts / hashlib.sha256(fid.encode()).hexdigest()[:24]

        def do_GET(self):
            what, q = self.parsed()
            if what is None:
                return self.reply(404, "not found", "text/plain")
            if what == "":
                return self.reply(200, RECEIVE_PAGE.replace("__CHUNK__", str(chunk)), "text/html; charset=utf-8")
            if what == "status":
                d = self.folder(q)
                have = sorted(int(p.name) for p in d.glob("[0-9]*")) if d.exists() else []
                return self.reply(200, json.dumps({"have": have}))
            self.reply(404, "not found", "text/plain")

        def do_POST(self):
            what, q = self.parsed()
            if what is None:
                return self.reply(404, "not found", "text/plain")
            try:
                d = self.folder(q)
                total, size = int(q["total"]), int(q["size"])
                n = int(self.headers.get("Content-Length") or 0)
                if what == "chunk":
                    i = int(q["index"])
                    if not 0 <= i < total or n > chunk:
                        return self.reply(400, "這一塊的大小或編號不對")
                    d.mkdir(parents=True, exist_ok=True)
                    data = self.rfile.read(n)
                    tmp = d / f"{i}.tmp"
                    tmp.write_bytes(data)
                    tmp.replace(d / str(i))
                    return self.reply(200, json.dumps({"ok": True}))
                if what == "done":
                    missing = [i for i in range(total) if not (d / str(i)).exists()]
                    if missing:
                        return self.reply(400, f"還缺 {len(missing)} 塊，請再按一次上傳")
                    name = safe_name(q.get("name", ""))
                    dst = inbox / name
                    if dst.exists() and dst.stat().st_size != size:
                        dst = inbox / f"{Path(name).stem}_{now()[:19].replace(':', '')}{Path(name).suffix}"
                    with open(str(dst) + ".tmp", "wb") as w:
                        for i in range(total):
                            w.write((d / str(i)).read_bytes())
                    got = Path(str(dst) + ".tmp").stat().st_size
                    if got != size:
                        Path(str(dst) + ".tmp").unlink()
                        return self.reply(400, f"接回來的大小不對（{got} ≠ {size}），請重新上傳")
                    Path(str(dst) + ".tmp").replace(dst)
                    shutil.rmtree(d, ignore_errors=True)
                    done.update({"file": str(dst), "size_mb": round(size / 1048576, 1)})
                    return self.reply(200, json.dumps({"name": dst.name, "size": size}, ensure_ascii=False))
            except (KeyError, ValueError, OSError) as e:
                return self.reply(400, f"上傳的資料有問題：{e}")
            self.reply(404, "not found", "text/plain")

    srv = None
    for port in range(args.port, args.port + 20):
        try:
            srv = http.server.ThreadingHTTPServer((args.host, port), H)
            break
        except OSError:
            continue
    if not srv:
        die(f"{args.port}–{args.port + 19} 埠都被占用了，用 --port 換一個。")
    port = srv.server_address[1]
    print(json.dumps({"listening": True, "port": port, "path": f"/{token}/",
                      "local_url": f"http://localhost:{port}/{token}/",
                      "next": "把這個埠用平台的預覽連結開給使用者（Codex 雲端：HTTP Preview；桌面端直接給 local_url），"
                              "網址要帶上 path 這段（它是這次上傳的通行碼）。使用者傳完後這個指令會自己結束並回報檔案位置"},
                     ensure_ascii=False), flush=True)
    srv.timeout = 1
    end = time.time() + args.timeout * 60
    while not done and time.time() < end:
        srv.handle_request()
    srv.server_close()
    if not done:
        die(f"{args.timeout:g} 分鐘內沒有收到完整的檔案，上傳網站已經關閉。已經傳好的部分留在 {parts}，再跑一次 receive 會接著傳。")
    try:
        done["duration_min"] = round(float(ffprobe(Path(done["file"])).get("duration", 0)) / 60, 1)
    except SystemExit:
        done["note"] = "ffprobe 讀不出長度：可能不是錄音檔，或 ffmpeg 還沒裝"
    out({"received": True, **done, "next": "用這個檔案照「轉一場會議」做（一個完整的檔案，不要再切）"})


def cmd_pack(args):
    """Make a recording small enough to carry: MP3 48 kbps mono first; cut into parts only if still too big."""
    need_ffmpeg()
    src = Path(args.audio)
    if not src.exists():
        die(f"找不到檔案：{src}")
    outdir = Path(args.out) if args.out else src.parent / f"{src.stem}_壓縮"
    outdir.mkdir(parents=True, exist_ok=True)
    small = outdir / f"{src.stem}.mp3"
    to_mp3(src, small)
    size, limit = small.stat().st_size, args.max_mb * 1024 * 1024
    res = {"original_mb": round(src.stat().st_size / 1048576, 1), "compressed": str(small),
           "compressed_mb": round(size / 1048576, 1)}
    if size <= limit:
        out({**res, "parts": [str(small)], "next": "一個檔案就夠小了，直接上傳這個檔，不用分段"})
        return
    dur = float(ffprobe(small).get("duration", 0))
    seg = max(60, int(dur * limit / size * 0.95))
    r = subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(small), "-f", "segment", "-segment_time", str(seg),
                        "-c", "copy", str(outdir / f"{src.stem}_part%02d.mp3")], capture_output=True, **TEXT)
    if r.returncode:
        die(f"分段失敗：{r.stderr[-500:]}")
    small.unlink()
    ps = sorted(outdir.glob(f"{src.stem}_part*.mp3"))
    out({**res, "parts": [str(p) for p in ps], "part_minutes": round(seg / 60, 1),
         "next": "把這幾段都上傳；轉錄前一定先用 $MT join 接回一個檔案，再當成一場會議轉"})


def cmd_cut(args):
    """Pieces a listening model can take in one go. 2026-12-17: Antigravity takes about 20 MB per attachment, and the
    agent cut the recording with its own ffmpeg lines. Each piece is a small MP3; pieces.json keeps where it starts."""
    need_ffmpeg()
    src = Path(args.audio)
    if not src.exists():
        die(f"找不到檔案：{src}")
    outdir = Path(args.out)
    outdir.mkdir(parents=True, exist_ok=True)
    dur = float(ffprobe(src).get("duration", 0))
    if dur <= 0:
        die("讀不到錄音長度，檔案可能壞了")
    seg = max(60.0, args.minutes * 60)
    pieces, n, t = [], 1, 0.0
    while t < dur - 1:
        d = min(seg, dur - t)
        f = outdir / f"piece{n:02d}.mp3"
        r = subprocess.run(["ffmpeg", "-y", "-v", "error", "-ss", f"{t:.3f}", "-t", f"{d:.3f}", "-i", str(src),
                            "-vn", "-ac", "1", "-ar", "16000", "-b:a", "48k", str(f)], capture_output=True, **TEXT)
        if r.returncode:
            die(f"切段失敗：{r.stderr[-500:]}")
        pieces.append({"piece": f.name, "part": f"part{n:02d}.json", "start": round(t, 3), "duration": round(d, 3),
                       "mb": round(f.stat().st_size / 1048576, 1)})
        n, t = n + 1, t + seg
    write_json(outdir / "pieces.json", {"audio": str(src.resolve()), "duration": round(dur, 3), "pieces": pieces})
    out({"folder": str(outdir), "duration_min": round(dur / 60, 1), "pieces": pieces,
         "next": "一段一段聽，每段寫成 part 欄位的檔名（partNN.json），時間從那一段的開頭算（0 秒起）。"
                 "全部寫完跑 $MT merge-parts " + str(outdir) + "，它會加上每段的起點、檢查時間，合併成 words.json"})


def cmd_merge_parts(args):
    """partNN.json (times from the start of each piece) -> one words.json with times from the start of the recording."""
    d = Path(args.folder)
    man = read_json(d / "pieces.json", None)
    if not man:
        die(f"{d} 裡沒有 pieces.json。先用 $MT cut <錄音> --out {d} 切段再聽寫")
    missing = [p["part"] for p in man["pieces"] if not (d / p["part"]).is_file()]
    if missing:
        die("還沒聽寫完，缺：" + "、".join(missing))
    words, shifted, notes = [], 0, []
    for p in man["pieces"]:
        try:
            data = json.loads((d / p["part"]).read_text("utf-8"))
        except ValueError as e:
            die(f"{p['part']} 不是正確的 JSON：{e}")
        items = data.get("words", []) if isinstance(data, dict) else data
        if not items:
            notes.append(f"{p['part']} 是空的")
            continue
        top = max(float(w.get("end", w.get("start", 0))) for w in items)
        absolute = p["start"] > 0 and top > p["duration"] + 5   # already counted from the start of the recording
        off = 0 if absolute else p["start"]
        if absolute:
            notes.append(f"{p['part']} 的時間看起來已經是從錄音開頭算，沒有再加起點")
        for w in items:
            if not str(w.get("text", "")).strip():
                continue
            x = dict(w)
            x["start"] = round(float(w["start"]) + off, 3)
            x["end"] = round(float(w.get("end", w["start"])) + off, 3)
            words.append(x)
        shifted += 0 if absolute else 1
    if not words:
        die("所有 part 都是空的")
    back = sum(1 for a, b in zip(words, words[1:]) if b["start"] < a["start"] - 1)
    words.sort(key=lambda w: w["start"])
    long_ = sum(1 for w in words if w["end"] - w["start"] > 10)
    gap = man["duration"] - words[-1]["end"]
    dst = Path(args.out) if args.out else d / "words.json"
    write_json(dst, {"words": words})
    warn = notes[:]
    if back:
        warn.append(f"有 {back} 處時間往回跳（已照時間排好），聽寫可能寫錯時間")
    if long_:
        warn.append(f"有 {long_} 筆超過 10 秒")
    if gap > 60:
        warn.append(f"最後一筆結束在 {words[-1]['end'] / 60:.1f} 分，錄音有 {man['duration'] / 60:.1f} 分，後面可能漏聽")
    out({"words": str(dst), "count": len(words), "first": words[0]["start"], "last_end": words[-1]["end"],
         "audio_duration": man["duration"], "warnings": warn,
         "next": f"跑 $MT transcribe <原始錄音> --date <日期> --title <標題> --words {dst}"
                 "（用原始錄音，不是放大降噪過的檔案；有放大降噪就加同樣的旗標，由程式處理原檔）"})


def cmd_join(args):
    """Put parts back into one recording, in the order given (or name order), without re-encoding."""
    need_ffmpeg()
    ps = [Path(p) for p in args.parts]
    if len(ps) == 1 and ps[0].is_dir():
        ps = sorted(p for p in ps[0].iterdir() if p.is_file() and not p.name.startswith("."))
    missing = [str(p) for p in ps if not p.is_file()]
    if missing or len(ps) < 2:
        die("要給兩段以上存在的檔案（或放著分段檔的資料夾）。" + ("找不到：" + "、".join(missing) if missing else ""))
    dst = Path(args.out) if args.out else ps[0].with_name(re.sub(r"_part\d+$", "", ps[0].stem) + "_完整" + ps[0].suffix)
    lst = dst.with_suffix(".txt.tmp")
    lst.write_text("".join(f"file '{p.resolve().as_posix()}'\n" for p in ps), "utf-8")
    r = subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", str(lst), "-c", "copy",
                        str(dst)], capture_output=True, **TEXT)
    lst.unlink()
    if r.returncode:
        die(f"接回失敗（各段的格式要一樣）：{r.stderr[-500:]}")
    total = sum(float(ffprobe(p).get("duration", 0)) for p in ps)
    got = float(ffprobe(dst).get("duration", 0))
    out({"file": str(dst), "parts": len(ps), "duration_min": round(got / 60, 1),
         "parts_total_min": round(total / 60, 1), "ok": abs(got - total) < 2,
         "next": "用這個完整的檔案照「轉一場會議」做"})


# ---------- page and index ----------

SHARE_LIMIT = 31 * 1024 * 1024  # an artifact takes at most 32 MiB a file; keep a margin


def share_audio(d: Path):
    """audio.mp3 is also the STT input (its hash lets a rerun reuse the paid result), so it is never
    re-encoded. When it is over an artifact's per-file limit (long meetings, ~90 min and up), make
    audio-share.mp3 at the highest bitrate that fits; that copy is what gets published as audio.mp3."""
    src, dst = d / "audio.mp3", d / "audio-share.mp3"
    if src.stat().st_size <= SHARE_LIMIT:
        dst.unlink(missing_ok=True)
        return
    if dst.exists() and dst.stat().st_mtime >= src.stat().st_mtime and dst.stat().st_size <= SHARE_LIMIT:
        return
    secs = src.stat().st_size * 8 / 48000  # audio.mp3 is constant 48 kbps
    for kbps in (40, 32, 24, 16, 8):  # MPEG-2 layer III bitrates at 24 kHz
        if secs * kbps * 1000 / 8 <= SHARE_LIMIT * 0.97:
            break
    r = subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(src), "-ac", "1", "-ar", "24000",
                        "-c:a", "libmp3lame", "-b:a", f"{kbps}k", str(dst)], capture_output=True, **TEXT)
    if r.returncode:
        die(f"轉發布用音檔失敗：{r.stderr[-500:]}")


def render(lib: Path, d: Path):
    if not (d / "audio.mp3").exists():  # older meetings: the page plays MP3 only (free, local conversion)
        to_mp3(d / "audio.m4a", d / "audio.mp3")
    share_audio(d)
    t =read_json(d / "transcript.json", None) or build(lib, d)
    names = display_names(lib, t)
    data = {"meeting": t["meeting"], "names": names,
            "known": sorted({p["name"] for p in people(lib).values()}),
            "labels": {l: {"person": v.get("person")} for l, v in t["labels"].items()},
            "sentences": t["sentences"], "summary": None, "second": t.get("second")}
    if (d / "summary.md").exists():
        meta = read_json(d / "meta.json", {})
        data["summary"] = {"text": (d / "summary.md").read_text("utf-8"),
                           "stale": meta.get("summary_errata") != errata_digest(d)}
    html = (SKILL_DIR / "assets" / "transcript.html").read_text("utf-8")
    blob = json.dumps(data, ensure_ascii=False).replace("</", "<\\/")
    (d / "index.html").write_text(html.replace("/*__DATA__*/null", blob), "utf-8")


def errata_digest(d: Path) -> str:
    """Fingerprint of the corrections applied so far, to tell whether a summary predates the latest ones."""
    errata = [{k: v for k, v in e.items() if k != "stale"} for e in read_json(d / "errata.json", [])]
    return hashlib.sha256(json.dumps(errata, ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:16]


def summary_sources(text: str, duration: float):
    """Check the {3:12-3:40, 13:53-14:10} at the end of each bullet (the parts of the recording it came from).
    Returns (problems, bullets without a source)."""
    def secs(t):
        n = 0
        for x in t.split(":"):
            n = n * 60 + int(x)
        return n
    bad, missing = [], 0
    for line in text.splitlines():
        line = line.strip()
        if not re.match(r"[-*]\s", line):
            continue
        m = re.search(r"\{([^{}]*)\}$", line)
        if not m:
            missing += 1
            continue
        for part in m.group(1).split(","):
            r = re.fullmatch(r"\s*(\d+(?::\d{1,2}){1,2})-(\d+(?::\d{1,2}){1,2})\s*", part)
            if not r:
                bad.append(f"看不懂時間「{part.strip()}」：{line[:40]}")
            elif not secs(r.group(1)) < secs(r.group(2)) <= duration + 5:
                bad.append(f"時間不對或超過錄音長度「{part.strip()}」：{line[:40]}")
    return bad, missing


def cmd_set_summary(args):
    lib = library(args)
    d = meeting_dir(lib, args.meeting)
    text = sys.stdin.read() if args.file == "-" else Path(args.file).read_text("utf-8-sig")
    if not text.strip():
        die("摘要是空的。")
    bad, missing = summary_sources(text, read_json(d / "meta.json", {}).get("duration_min", 0) * 60)
    if bad:
        die("摘要沒有存，錄音來源的時間有問題：\n" + "\n".join(bad))
    if missing:
        print(f"注意：{missing} 條沒有錄音來源，頁面上不會有播放按鈕（格式見 references/summary.md）", file=sys.stderr)
    (d / "summary.md").write_text(text.strip() + "\n", "utf-8")
    meta = read_json(d / "meta.json", {})
    meta["summary_errata"] = errata_digest(d)
    write_json(d / "meta.json", meta)
    build(lib, d)
    render(lib, d)
    print(d / "index.html")


def cmd_render(args):
    lib = library(args)
    d = meeting_dir(lib, args.meeting)
    build(lib, d)
    render(lib, d)
    print(d / "index.html")


def update_index(lib: Path, d: Path):
    idx = [m for m in read_json(lib / "index.json", []) if m["id"] != d.name]
    meta = read_json(d / "meta.json", {})
    t = read_json(d / "transcript.json", {})
    names = display_names(lib, t) if t else {}
    idx.append({"id": meta["id"], "date": meta["date"], "title": meta["title"], "duration_min": meta["duration_min"],
                "speakers": sorted({names.get(s["speaker"], s["speaker"]) for s in t.get("sentences", [])}),
                "page_url": meta.get("page_url")})
    idx.sort(key=lambda m: (m["date"], m["id"]), reverse=True)
    write_json(lib / "index.json", idx)


def cmd_fetch(args):
    """Download a recording the user linked (cloud sessions have no file picker). Streams to disk; the URL is
    never printed, since signed links carry a token."""
    lib = library(args)
    u = urllib.parse.urlsplit(args.url)
    if u.scheme not in ("https", "http"):
        die("只接受 http(s) 下載連結。")
    m = re.search(r"/file/d/([\w-]+)|[?&]id=([\w-]+)", args.url) if u.netloc == "drive.google.com" else None
    url = f"https://drive.google.com/uc?export=download&id={m.group(1) or m.group(2)}" if m else args.url
    name = args.name or Path(urllib.parse.unquote(u.path)).name or "recording"
    name = re.sub(r'[\\/:*?"<>|]+', "_", name)
    dst = lib / "inbox" / name
    dst.parent.mkdir(parents=True, exist_ok=True)
    req = urllib.request.Request(url, headers={"User-Agent": "meeting-transcript"})
    try:
        with urllib.request.urlopen(req, timeout=120) as r, open(dst.with_suffix(dst.suffix + ".tmp"), "wb") as f:
            kind = r.headers.get("Content-Type", "")
            shutil.copyfileobj(r, f, 1 << 20)
    except urllib.error.HTTPError as e:
        die(f"下載失敗（HTTP {e.code}）。連結可能過期、要登入，或沒有開放給這個連結下載。")
    except urllib.error.URLError as e:
        die(api_error("下載的網站", 0, str(e.reason).encode()))
    tmp = dst.with_suffix(dst.suffix + ".tmp")
    if kind.startswith("text/html"):
        tmp.unlink(missing_ok=True)
        die("下載到的是網頁，不是音檔：連結要登入，或是預覽頁面而不是直接下載的連結"
            "（Google 雲端硬碟的大檔案會先出現確認頁，改用其他方式）。")
    tmp.replace(dst)
    out({"saved": str(dst), "mb": round(dst.stat().st_size / 2**20, 1),
         "next": "跑 probe 確認是音檔；轉好以後提醒使用者把分享連結關掉或刪掉"})


def cmd_list(args):
    out(read_json(library(args) / "index.json", []))


def cmd_set_url(args):
    lib = library(args)
    d = meeting_dir(lib, args.meeting)
    meta = read_json(d / "meta.json", {})
    meta["page_url"] = args.url
    write_json(d / "meta.json", meta)
    update_index(lib, d)


def library_first(argv):
    """--library is the main parser's option, but agents put it after the subcommand ("list --library X") and got
    "unrecognized arguments" (2026-12-17). Move it to the front wherever it is."""
    head, rest, i = [], [], 0
    while i < len(argv):
        a = argv[i]
        if a == "--library" and i + 1 < len(argv):
            head += argv[i:i + 2]
            i += 2
            continue
        (head if a.startswith("--library=") else rest).append(a)
        i += 1
    return head + rest


def main():
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--library", help="會議庫資料夾（預設 ./meeting-library 或 $MEETING_LIBRARY）；放在子指令前後都可以")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("check").set_defaults(fn=cmd_check)
    sub.add_parser("share-ffmpeg", help="把已安裝的 ffmpeg 複製到沙箱讀得到的地方（在沙箱外跑，每台電腦一次）"
                   ).set_defaults(fn=cmd_share_ffmpeg)
    p = sub.add_parser("probe"); p.add_argument("audio"); p.add_argument("--engine", choices=sorted(ENGINES))
    p.set_defaults(fn=cmd_probe)
    p = sub.add_parser("transcribe"); p.add_argument("audio"); p.add_argument("--date", required=True)
    p.add_argument("--title", required=True); p.add_argument("--speakers", type=int)
    p.add_argument("--language", help="ISO 代碼，例如 zh；不填就自動偵測")
    p.add_argument("--boost", action="store_true", help="先放大音量再轉錄（使用者同意才加）")
    p.add_argument("--denoise", action="store_true", help="先降噪再轉錄（使用者同意才加）")
    p.add_argument("--engine", choices=sorted(ENGINES), help="轉文字的服務；不填就用設定視窗選的（MEETING_STT）")
    p.add_argument("--words", help="匯入現成的逐字結果（例如 MCP 或 AI 自己聽的結果），不呼叫轉錄服務")
    p.set_defaults(fn=cmd_transcribe)
    p = sub.add_parser("enhance"); p.add_argument("audio"); p.add_argument("--out")
    p.add_argument("--boost", action="store_true"); p.add_argument("--denoise", action="store_true")
    p.set_defaults(fn=cmd_enhance)
    p = sub.add_parser("errata"); p.add_argument("meeting"); p.add_argument("file"); p.set_defaults(fn=cmd_errata)
    p = sub.add_parser("enroll"); p.add_argument("meeting"); p.add_argument("--label"); p.set_defaults(fn=cmd_enroll)
    p = sub.add_parser("identify"); p.add_argument("meeting")
    p.add_argument("--estimate", action="store_true", help="只報價，不呼叫 pyannoteAI")
    p.add_argument("--response", help=argparse.SUPPRESS)  # a saved pyannoteAI result, for tests
    p.set_defaults(fn=cmd_identify)
    for name in ("setup", "setkey"):
        p = sub.add_parser(name)
        if name == "setkey":
            p.add_argument("service", choices=sorted(KEYS))
        p.add_argument("--env", help=".env 的路徑（預設會議庫上一層的 .env，沒有會議庫時是目前資料夾的 .env）")
        p.add_argument("--timeout", type=float, default=20, help="幾分鐘沒關掉就自動關閉（預設 20）")
        p.add_argument("--wait-desktop", type=float, default=180, help="雲端還沒看到桌面時，等幾秒（預設 180）")
        p.set_defaults(fn=cmd_setup)
    p = sub.add_parser("second"); p.add_argument("meeting")
    p.add_argument("--words", help="匯入現成的逐字結果（不花錢）；不給就用 Gemini 轉")
    p.add_argument("--label", help="第二份的名稱，例如 Gemini"); p.add_argument("--estimate", action="store_true")
    p.set_defaults(fn=cmd_second)
    p = sub.add_parser("serve"); p.add_argument("meeting", nargs="?"); p.set_defaults(fn=cmd_serve)
    p = sub.add_parser("render"); p.add_argument("meeting"); p.set_defaults(fn=cmd_render)
    p = sub.add_parser("set-summary"); p.add_argument("meeting"); p.add_argument("file"); p.set_defaults(fn=cmd_set_summary)
    p = sub.add_parser("set-url"); p.add_argument("meeting"); p.add_argument("url"); p.set_defaults(fn=cmd_set_url)
    sub.add_parser("list").set_defaults(fn=cmd_list)
    p = sub.add_parser("receive", help="開上傳網站：瀏覽器分段傳、這邊接回原檔，存到會議庫的 inbox/")
    p.add_argument("--port", type=int, default=8790); p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--chunk-mb", type=float, default=4, help="每一塊幾 MB（預設 4）")
    p.add_argument("--timeout", type=float, default=60, help="幾分鐘沒傳完就關閉（預設 60）")
    p.set_defaults(fn=cmd_receive)
    p = sub.add_parser("pack", help="把錄音壓成小的 MP3；還是太大才切成幾段")
    p.add_argument("audio"); p.add_argument("--max-mb", type=float, default=30); p.add_argument("--out")
    p.set_defaults(fn=cmd_pack)
    p = sub.add_parser("join", help="把分段接回一個錄音檔")
    p.add_argument("parts", nargs="+"); p.add_argument("--out"); p.set_defaults(fn=cmd_join)
    p = sub.add_parser("cut", help="自己能聽音檔的模型（Antigravity 等）用：切成每段幾分鐘的小 MP3")
    p.add_argument("audio"); p.add_argument("--out", required=True, help="放分段的資料夾，例如 <會議庫>/imports/<日期>_<標題>")
    p.add_argument("--minutes", type=float, default=5, help="每段幾分鐘（預設 5）")
    p.set_defaults(fn=cmd_cut)
    p = sub.add_parser("merge-parts", help="把每段聽寫的 partNN.json 合併成 words.json，時間換成從錄音開頭算")
    p.add_argument("folder"); p.add_argument("--out", help="預設 <資料夾>/words.json")
    p.set_defaults(fn=cmd_merge_parts)
    p = sub.add_parser("fetch"); p.add_argument("url"); p.add_argument("--name", help="存成的檔名（預設用網址裡的檔名）")
    p.set_defaults(fn=cmd_fetch)
    args = ap.parse_args(library_first(sys.argv[1:]))
    global ARGS
    ARGS = args
    args.fn(args)


if __name__ == "__main__":
    main()
