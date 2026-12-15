"""检查账号之间是否串 cookie：对比同名 cookie 的值指纹。

重点看 datr / ig_did / hatch_native_auth_device 这类身份型 cookie，
它们每个账号必须不同。相同就说明串号了。
"""
import glob
import hashlib
import json
import os
import sys

sys.stdout.reconfigure(encoding='utf-8', errors='replace')
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

NAME = 'artifacts/hk_accounts.json'
rows = json.load(open(NAME, encoding='utf-8'))
recent = rows[-6:]

WATCH = ('datr', 'ig_did', 'hatch_native_auth_device',
         'hatch_native_auth_temp', 'hatch_sess', 'ps_l', 'ps_n', 'wd',
         'hatch_native_auth_csrf')


def fp(v):
    if not v:
        return '-'
    return hashlib.sha256(str(v).encode()).hexdigest()[:10]


print('=' * 100)
print('  从 cookie 存档比对：同名 cookie 的值指纹（前 10 位哈希）')
print('=' * 100)
print('  %-30s %-12s %s' % ('邮箱', 'profile', ' | '.join(WATCH[:5])))
print('  ' + '-' * 96)

seen = {k: {} for k in WATCH}
for r in recent:
    prof = r.get('profile') or ''
    p = os.path.join('artifacts', 'cookies_%s.json' % prof)
    if not os.path.exists(p):
        print('  %-30s %-12s （无存档）' % (str(r.get('email'))[:30], prof[:12]))
        continue
    d = json.load(open(p, encoding='utf-8'))
    jar = d.get('cookies_full') or d.get('cookies') or []
    vals = {}
    if isinstance(jar, list):
        for c in jar:
            if isinstance(c, dict):
                vals[c.get('name')] = c.get('value')
    else:
        vals = jar or {}
    cells = []
    for k in WATCH[:5]:
        f = fp(vals.get(k))
        cells.append(f)
        if f != '-':
            seen[k].setdefault(f, []).append(str(r.get('email'))[:24])
    print('  %-30s %-12s %s'
          % (str(r.get('email'))[:30], prof[:12], ' | '.join(cell for cell in cells)))

print('')
print('=' * 100)
print('  撞值检查（同一个值指纹出现在多个账号 = 串号）')
print('=' * 100)
for k in WATCH:
    dup = {f: ems for f, ems in seen[k].items() if len(ems) > 1}
    if not dup:
        print('  %-26s ✅ 全部不同' % k)
    else:
        print('  %-26s ⚠ 有重复：' % k)
        for f, ems in dup.items():
            print('       %s → %s' % (f, ', '.join(ems)))

print('')
print('=' * 100)
print('  profile 目录里实际落盘的 cookie 文件（Chrome 自己写的）')
print('=' * 100)
for r in recent:
    prof = r.get('profile') or ''
    base = os.path.join('artifacts', 'profiles', prof)
    if not os.path.isdir(base):
        continue
    files = []
    for dirpath, _, names in os.walk(base):
        for n in names:
            if 'Cookies' in n or 'cookies' in n:
                files.append(os.path.join(dirpath, n))
    info = []
    for f in files:
        try:
            info.append('%s %.1fKB' % (os.path.basename(f),
                                       os.path.getsize(f) / 1024))
        except Exception:
            pass
    print('  %-14s %s' % (prof[:14], ', '.join(info) or '（无 Cookies 文件）'))
