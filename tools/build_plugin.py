"""把 meeting-transcript 的 skill 資料夾打包成兩個 zip：
  meeting-transcript_v<版本>.zip         單一 skill（給「上傳 skill」用）
  meeting-transcript-plugin_v<版本>.zip  外掛（.claude-plugin/plugin.json ＋ skills/meeting-transcript/）
用法：python -I -X utf8 tools/build_plugin.py meeting-transcript dist <版本>
輸出的 zip 已存在就停，不覆寫。"""
import sys, os, json, zipfile

src, outdir, VER = sys.argv[1], sys.argv[2], sys.argv[3]
NAME = 'meeting-transcript'
skill_zip = os.path.join(outdir, '%s_v%s.zip' % (NAME, VER))
plugin_zip = os.path.join(outdir, '%s-plugin_v%s.zip' % (NAME, VER))
for p in (skill_zip, plugin_zip):
    if os.path.exists(p):
        sys.stdout.buffer.write(('%s 已存在，不覆寫\n' % p).encode('utf-8')); sys.exit(2)

# 外掛的 description 用 marketplace.json 裡的短說明：claude.ai 最多收 500 字，SKILL.md 的說明（給 AI 判斷何時觸發）比較長
market = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '.claude-plugin', 'marketplace.json')
DESC = next(p['description'] for p in json.load(open(market, encoding='utf-8'))['plugins'] if p['name'] == NAME)
if len(DESC) > 500:
    sys.stdout.buffer.write(('外掛說明 %d 字，超過 claude.ai 的上限 500 字\n' % len(DESC)).encode('utf-8')); sys.exit(4)

# 版本號和內容雜湊要先用 stamp_version.py 寫好，雲端任務才能核對下載的檔案
import subprocess
r = subprocess.run([sys.executable, '-I', '-X', 'utf8', os.path.join(os.path.dirname(__file__), 'stamp_version.py'), src, VER, '--check'])
if r.returncode:
    sys.exit(3)

files = {}
for d, _, fs in os.walk(src):
    if '__pycache__' in d:
        continue
    for f in fs:
        if f.endswith('.pyc'):
            continue
        full = os.path.join(d, f)
        files[os.path.relpath(full, src).replace('\\', '/')] = open(full, 'rb').read()

os.makedirs(outdir, exist_ok=True)
with zipfile.ZipFile(skill_zip, 'w', zipfile.ZIP_DEFLATED) as z:
    for rel in sorted(files):
        z.writestr('%s/%s' % (NAME, rel), files[rel])
with zipfile.ZipFile(plugin_zip, 'w', zipfile.ZIP_DEFLATED) as z:
    z.writestr('.claude-plugin/plugin.json',
               json.dumps({'name': NAME, 'version': '%s.0.0' % VER, 'description': DESC}, ensure_ascii=False, indent=2).encode('utf-8'))
    for rel in sorted(files):
        z.writestr('skills/%s/%s' % (NAME, rel), files[rel])
sys.stdout.buffer.write(('%s\n%s\n' % (skill_zip, plugin_zip)).encode('utf-8'))
