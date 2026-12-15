"""验证 Shifter sid 粘性：同一 sid 连续多次请求，出口 IP 是否保持不变。

这直接决定注册流程是否可能中途换 IP —— 发码、确认、建号三步必须同一 IP。
"""
import re
import sys
import time

sys.stdout.reconfigure(encoding='utf-8', errors='replace')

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


def ip_of(user, tries=1):
    px = 'http://%s:%s@p.shifter.io:443' % (user, PWD)
    proxies = {'http': px, 'https': px}
    for _ in range(tries):
        try:
            j = requests.get('https://ipinfo.io/json', proxies=proxies,
                             timeout=25, verify=False).json()
            return j.get('ip')
        except Exception:
            time.sleep(1)
    return None


SID = 'stick%d' % (int(time.time()) % 1000000)
print('=' * 78)
print('  A) 同一 sid + ttl=2400，连续 5 次（间隔 5 秒）')
print('=' * 78)
user = '%s-country-hk-sid-%s-ttl-2400' % (BASE, SID)
seen = []
for k in range(5):
    ip = ip_of(user)
    seen.append(ip)
    print('  %d  %s' % (k + 1, ip))
    time.sleep(5)
uniq = {x for x in seen if x}
print('  → 不同 IP 数 = %d %s' % (len(uniq), '✅ 粘性正常' if len(uniq) == 1
                                 else '⚠ 粘性失败'))

print('')
print('=' * 78)
print('  B) 同一 sid 但每次新建 TCP + 换 User-Agent 头（模拟换连接）')
print('=' * 78)
seen2 = []
for k in range(3):
    px = 'http://%s:%s@p.shifter.io:443' % (user, PWD)
    proxies = {'http': px, 'https': px}
    try:
        j = requests.get('https://ipinfo.io/json', proxies=proxies,
                         timeout=25, verify=False,
                         headers={'User-Agent': 'curl/8.%d' % k,
                                  'Connection': 'close'}).json()
        seen2.append(j.get('ip'))
        print('  %d  %s' % (k + 1, j.get('ip')))
    except Exception as e:
        print('  %d  失败 %s' % (k + 1, type(e).__name__))
    time.sleep(3)
uniq2 = {x for x in seen2 if x}
print('  → 不同 IP 数 = %d %s' % (len(uniq2), '✅ 粘性正常' if len(uniq2) == 1
                                 else '⚠ 粘性失败'))

print('')
print('=' * 78)
print('  C) 同一 sid 分别经 http 与 https 隧道各查一次')
print('=' * 78)
for scheme in ('https', 'http'):
    px = 'http://%s:%s@p.shifter.io:443' % (user, PWD)
    try:
        url = ('https://ipinfo.io/json' if scheme == 'https'
               else 'http://ipinfo.io/json')
        j = requests.get(url, proxies={'http': px, 'https': px},
                         timeout=25, verify=False).json()
        print('  %-5s → %s' % (scheme, j.get('ip')))
    except Exception as e:
        print('  %-5s → 失败 %s' % (scheme, type(e).__name__))
