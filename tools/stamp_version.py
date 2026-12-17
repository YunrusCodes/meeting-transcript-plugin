"""把版本號與內容雜湊寫進 meeting-transcript，發版前跑一次：
  python -I -X utf8 tools/stamp_version.py meeting-transcript <版本>
- scripts/meeting.py 的 VERSION = "<版本>"（check 會印出來）
- SKILL.md 的「這份說明是 **v<版本>**」和雲端取檔程式（mt_get.py）裡的 TAG、FILES
FILES 是 SKILL.md 以外每個檔案的 sha256（換行一律當 LF 算），雲端任務下載或抄寫後用它逐檔核對。
用 --check 只檢查、不改檔（build_plugin.py 會這樣呼叫）。"""
import hashlib, os, re, sys

def file_hashes(src):
    files = {}
    for d, _, fs in os.walk(src):
        if '__pycache__' in d:
            continue
        for f in fs:
            if f.endswith('.pyc'):
                continue
            rel = os.path.relpath(os.path.join(d, f), src).replace('\\', '/')
            if rel != 'SKILL.md':
                files[rel] = open(os.path.join(d, f), 'rb').read()
    return {k: hashlib.sha256(files[k].replace(b'\r\n', b'\n')).hexdigest() for k in sorted(files)}


def files_block(ver, hs):
    return 'TAG = "v%s"\nFILES = {\n%s}\n' % (ver, ''.join('    "%s": "%s",\n' % kv for kv in hs.items()))


FILES_RE = r'TAG = "v\d+"\nFILES = \{\n(?:    "[^"]+": "[0-9a-f]+",\n)*\}\n'


def sub1(pattern, repl, text, what):
    new, n = re.subn(pattern, repl, text)
    if n != 1:
        sys.exit('%s：找到 %d 處，應該是 1 處' % (what, n))
    return new


def rw(path, fn):
    raw = open(path, 'rb').read()
    crlf = b'\r\n' in raw
    text = raw.decode('utf-8').replace('\r\n', '\n')
    new = fn(text)
    if new != text:
        if crlf:
            new = new.replace('\n', '\r\n')
        open(path, 'wb').write(new.encode('utf-8'))
    return new != text


def main():
    src, ver = sys.argv[1], sys.argv[2]
    check = '--check' in sys.argv
    mpy, skill = os.path.join(src, 'scripts', 'meeting.py'), os.path.join(src, 'SKILL.md')
    if check:
        m = open(mpy, encoding='utf-8').read()
        s = open(skill, encoding='utf-8').read()
        s = s.replace('\r\n', '\n')
        hs = file_hashes(src)
        bad = []
        if 'VERSION = "%s"' % ver not in m:
            bad.append('meeting.py 的 VERSION 不是 %s' % ver)
        if '這份說明是 **v%s**' % ver not in s:
            bad.append('SKILL.md 的版本不是 v%s' % ver)
        if files_block(ver, hs) not in s:
            bad.append('SKILL.md 的 TAG／FILES 跟檔案對不上')
        if bad:
            sys.exit('；'.join(bad) + '。先跑 tools/stamp_version.py %s %s' % (src, ver))
        print('OK v%s，%d 個檔案' % (ver, len(hs)))
        return
    rw(mpy, lambda t: sub1(r'(?m)^VERSION = "[^"]*"', 'VERSION = "%s"' % ver, t, 'meeting.py VERSION'))
    hs = file_hashes(src)       # after meeting.py changed
    def fix_skill(t):
        t = sub1(r'這份說明是 \*\*v\d+\*\*', '這份說明是 **v%s**' % ver, t, 'SKILL.md 版本')
        t = sub1(FILES_RE, lambda m: files_block(ver, hs), t, 'SKILL.md TAG／FILES')
        t = re.sub(r'`v\d+` 標籤', '`v%s` 標籤' % ver, t)
        return t
    rw(skill, fix_skill)
    print('v%s，%d 個檔案' % (ver, len(hs)))


if __name__ == '__main__':
    main()
