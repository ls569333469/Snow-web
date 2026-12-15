"""清理本地状态：域名冷却、待完成账号、冗余 profile 与 cookie 存档。

保留原则：
  · 可用账号（ok=True）的 profile 与 cookie 存档 —— 这是唯一能复活的资产
  · 最近 3 个 profile / 存档 —— 便于排查
其余全部删除。清理前先把状态 JSON 打个包备份。
"""
import glob
import json
import os
import shutil
import sys
import time
import zipfile

sys.stdout.reconfigure(encoding='utf-8', errors='replace')
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ART = os.path.join(ROOT, 'artifacts')
PROF = os.path.join(ART, 'profiles')

rows = json.load(open(os.path.join(ART, 'hk_accounts.json'),
                      encoding='utf-8'))
usable = [r for r in rows if r.get('ok')]
usable_emails = {r.get('email') for r in usable if r.get('email')}
usable_profiles = {r.get('profile') for r in usable if r.get('profile')}
print('  可用账号 %d 个（%d 个 profile 名）'
      % (len(usable), len(usable_profiles)))

# ── 1) 备份状态 JSON ──
ts = time.strftime('%Y%m%d_%H%M%S')
bak = os.path.join(ART, '_state_backup_%s.zip' % ts)
targets = [f for f in ('mail_domains.json', 'manual_state.json',
                       'invite_ledger.json', 'flow_state.json')
           if os.path.exists(os.path.join(ART, f))]
if targets:
    with zipfile.ZipFile(bak, 'w', zipfile.ZIP_DEFLATED) as z:
        for f in targets:
            z.write(os.path.join(ART, f), f)
    print('  已备份状态到 %s' % os.path.basename(bak))

# ── 2) 清域名冷却 ──
p = os.path.join(ART, 'mail_domains.json')
if os.path.exists(p):
    old = json.load(open(p, encoding='utf-8'))
    json.dump({}, open(p, 'w', encoding='utf-8'))
    print('  域名冷却表：%d 项 → 0 项' % len(old))

# ── 3) 清待完成账号 ──
p = os.path.join(ART, 'manual_state.json')
if os.path.exists(p):
    old = json.load(open(p, encoding='utf-8'))
    json.dump({}, open(p, 'w', encoding='utf-8'))
    print('  待完成账号：%s → 空'
          % (old.get('email') if old.get('email') else '空'))

# ── 4) 清 flow_runs / invite_runs ──
for d in ('flow_runs', 'invite_runs'):
    p = os.path.join(ART, d)
    if os.path.isdir(p):
        n = len(os.listdir(p))
        shutil.rmtree(p, ignore_errors=True)
        print('  %s：删 %d 项' % (d, n))

# ── 5) 清 profile ──
if os.path.isdir(PROF):
    dirs = sorted([d for d in os.listdir(PROF)
                   if os.path.isdir(os.path.join(PROF, d))])
    keep = set(usable_profiles) | set(dirs[-3:])
    removed = 0
    freed = 0
    for d in dirs:
        if d in keep:
            continue
        p = os.path.join(PROF, d)
        try:
            sz = sum(os.path.getsize(os.path.join(dp, f))
                     for dp, _, fs in os.walk(p) for f in fs)
        except Exception:
            sz = 0
        shutil.rmtree(p, ignore_errors=True)
        removed += 1
        freed += sz
    left = len([d for d in os.listdir(PROF)
                if os.path.isdir(os.path.join(PROF, d))])
    print('  profile：%d → %d 个（删 %d，释放 %.1f MB）'
          % (len(dirs), left, removed, freed / 1048576))

# ── 6) 清 cookie 存档 ──
archives = sorted(glob.glob(os.path.join(ART, 'cookies_*.json')))
keep_arch = set()
for r in usable:
    if r.get('profile'):
        keep_arch.add('cookies_%s.json' % r['profile'])
keep_arch |= {os.path.basename(a) for a in archives[-3:]}
removed = 0
for a in archives:
    if os.path.basename(a) in keep_arch:
        continue
    try:
        os.remove(a)
        removed += 1
    except Exception:
        pass
left = len(glob.glob(os.path.join(ART, 'cookies_*.json')))
print('  cookie 存档：%d → %d 份（删 %d）'
      % (len(archives), left, removed))

print('')
print('  完成。artifacts 体积 %.1f MB'
      % (sum(os.path.getsize(os.path.join(dp, f))
             for dp, _, fs in os.walk(ART) for f in fs) / 1048576))
