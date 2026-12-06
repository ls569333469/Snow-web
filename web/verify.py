"""精确核对账号总数与凭证覆盖，按文件逐个列出。"""
import json
import os
import sys

sys.stdout.reconfigure(encoding='utf-8', errors='replace')
WEB = r'D:\Axiangmu\muse网页端\web'
os.chdir(WEB)

DATA_FILES = ['region_v2.jsonl', 'region_v2_td.jsonl', 'region_s4.jsonl',
              'region_batch.jsonl', 'region_batch_har.jsonl']

all_ok = {}
print('=' * 70)
print('按文件统计')
print('=' * 70)
for name in DATA_FILES:
    p = os.path.join(WEB, name)
    if not os.path.exists(p):
        print(f'  {name:<24} 不存在')
        continue
    total = 0
    ok = []
    for line in open(p, encoding='utf-8'):
        line = line.strip()
        if not line:
            continue
        total += 1
        try:
            r = json.loads(line)
        except Exception:
            continue
        if r.get('result') == 'OK' and r.get('addr'):
            ok.append(r['addr'])
    uniq = set(ok)
    print(f'  {name:<24} 行={total:<5} OK={len(ok):<5} 唯一={len(uniq)}')
    for a in uniq:
        all_ok.setdefault(a, name)

print()
print(f'合并去重后账号总数: {len(all_ok)}')

# 凭证
creds = set()
p = os.path.join(WEB, 'login_creds.jsonl')
if os.path.exists(p):
    for line in open(p, encoding='utf-8'):
        line = line.strip()
        if not line:
            continue
        try:
            c = json.loads(line)
        except Exception:
            continue
        if c.get('result') == 'OK' and c.get('cookies', {}).get('hatch_sess'):
            creds.add(c.get('email'))

have = [a for a in all_ok if a in creds]
miss = [a for a in all_ok if a not in creds]
print(f'有 hatch_sess 凭证: {len(have)}')
print(f'缺凭证: {len(miss)}')
if miss:
    print('  缺凭证清单（前 20）:')
    for a in miss[:20]:
        print(f'    {a}')

# 按域名分布
import collections
doms = collections.Counter(a.split('@')[-1] for a in all_ok)
print()
print('按邮箱域名分布:')
for d, n in doms.most_common(15):
    print(f'  @{d:<28} {n}')
