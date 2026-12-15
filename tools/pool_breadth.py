"""实测 Shifter 香港池广度：连续开 N 个新 sid，统计不同 IP / 网段 / ASN。

同时给出我们历史上实际用过的香港 IP 去重数量。
"""
import collections
import json
import re
import sys
import time

sys.stdout.reconfigure(encoding='utf-8', errors='replace')
sys.path.insert(0, __import__('os').path.dirname(
    __import__('os').path.dirname(__import__('os').path.abspath(__file__))))

import requests
import urllib3
urllib3.disable_warnings()

ENV = {}
for line in open('.env', encoding='utf-8'):
    line = line.strip()
    if '=' in line and not line.startswith('#'):
        k, v = line.split('=', 1)
        ENV[k.strip()] = v.strip()

m = re.match(r'http://([^:]+):([^@]+)@(.+)', ENV['PROXY'])
BASE_USER, PWD = m.group(1), m.group(2)
parts = BASE_USER.split('-')
keep, i = [], 0
while i < len(parts):
    if parts[i].lower() in ('country', 'state', 'city', 'asn', 'sid',
                            'ttl') and i + 1 < len(parts):
        i += 2
        continue
    keep.append(parts[i])
    i += 1
BASE = '-'.join(keep)

N = int(sys.argv[1]) if len(sys.argv) > 1 else 20
ips, asns, subnets = [], collections.Counter(), collections.Counter()

print('=' * 84)
print('  Shifter 香港池：连续 %d 个新 sid' % N)
print('=' * 84)

for k in range(N):
    sid = 'b%d%03d' % (int(time.time()) % 100000, k)
    user = '%s-country-hk-sid-%s-ttl-600' % (BASE, sid)
    px = 'http://%s:%s@p.shifter.io:443' % (user, PWD)
    proxies = {'http': px, 'https': px}
    try:
        j = requests.get('https://ipinfo.io/json', proxies=proxies,
                         timeout=25, verify=False).json()
        ip = j.get('ip')
        org = j.get('org') or ''
        asn = org.split()[0] if org.startswith('AS') else '?'
        ips.append(ip)
        asns[asn] += 1
        if ip:
            subnets['.'.join(ip.split('.')[:3]) + '.0/24'] += 1
        print('  %2d  %-16s %-12s %s' % (k + 1, ip, asn, org[:40]))
    except Exception as e:
        print('  %2d  失败 %s' % (k + 1, type(e).__name__))
    time.sleep(0.4)

print('')
print('=' * 84)
print('  统计')
print('=' * 84)
uniq = set(ips)
print('  取样 %d 次，不同 IP %d 个' % (len(ips), len(uniq)))
print('  不同 /24 网段 %d 个:' % len(subnets))
for sn, c in subnets.most_common(30):
    print('    %-18s %d 次' % (sn, c))
print('  不同 ASN %d 个:' % len(asns))
for a, c in asns.most_common():
    print('    %-10s %d 次' % (a, c))

# 历史实际用过的香港 IP
try:
    rows = json.load(open('artifacts/hk_accounts.json', encoding='utf-8'))
    hk = [r for r in rows if (r.get('region') or '') == 'hk'
          and r.get('ip') and r['ip'] not in ('?', 'local')]
    print('')
    print('  历史上 region=hk 的记录里，实际用过的不同 IP：%d 个'
          % len({r['ip'] for r in hk}))
except Exception as e:
    print('  历史统计失败 %s' % e)
