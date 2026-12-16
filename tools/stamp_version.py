"""把版本號與內容雜湊寫進 meeting-transcript，發版前跑一次：
  python -I -X utf8 tools/stamp_version.py meeting-transcript <版本>
- scripts/meeting.py 的 VERSION = "<版本>"（check 會印出來）
- SKILL.md 的「這份說明是 **v<版本>**」和雲端更新程式裡的 TAG、WANT
WANT 是 SKILL.md 以外所有檔案的內容雜湊（換行一律當 LF 算），雲端任務下載 v<版本> 標籤的檔案後用它核對。
用 --check 只檢查、不改檔（build_plugin.py 會這樣呼叫）。"""
import hashlib, os, re, sys

HASH_NOTE = "CRLF 當 LF；不含 SKILL.md、__pycache__、.pyc"


def tree_hash(src):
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
    lines = ''.join('%s  %s\n' % (hashlib.sha256(files[k].replace(b'\r\n', b'\n')).hexdigest(), k)
                    for k in sorted(files))
    return hashlib.sha256(lines.encode('utf-8')).hexdigest()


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
        h = tree_hash(src)
        bad = []
        if 'VERSION = "%s"' % ver not in m:
            bad.append('meeting.py 的 VERSION 不是 %s' % ver)
        if '這份說明是 **v%s**' % ver not in s:
            bad.append('SKILL.md 的版本不是 v%s' % ver)
        if 'TAG, WANT = "v%s", "%s"' % (ver, h) not in s:
            bad.append('SKILL.md 的 TAG／WANT 跟內容對不上（應該是 v%s, %s）' % (ver, h))
        if bad:
            sys.exit('；'.join(bad) + '。先跑 tools/stamp_version.py %s %s' % (src, ver))
        print('OK v%s %s' % (ver, h))
        return
    rw(mpy, lambda t: sub1(r'(?m)^VERSION = "[^"]*"', 'VERSION = "%s"' % ver, t, 'meeting.py VERSION'))
    h = tree_hash(src)          # after meeting.py changed
    def fix_skill(t):
        t = sub1(r'這份說明是 \*\*v\d+\*\*', '這份說明是 **v%s**' % ver, t, 'SKILL.md 版本')
        t = sub1(r'TAG, WANT = "v\d+", "[0-9a-f]*"', 'TAG, WANT = "v%s", "%s"' % (ver, h), t, 'SKILL.md TAG／WANT')
        t = re.sub(r'`v\d+` 標籤', '`v%s` 標籤' % ver, t)
        return t
    rw(skill, fix_skill)
    print('v%s %s' % (ver, h))


if __name__ == '__main__':
    main()
