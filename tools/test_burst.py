"""验证：大量并发请求是否会把 Shifter 的粘性 IP 打散。

模拟 Chrome 打开一个页面的情形（几十个并发连接），前后对比同一个 sid 的出口 IP。
若是则说明「开页动作本身」就会换 IP，注册流程必须避免中途开页或改用其它绑定方式。
"""
import concurrent.futures as cf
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


def build(sid, ttl=2400):
    user = '%s-country-hk-sid-%s-ttl-%d' % (BASE, sid, ttl)
    return 'http://%s:%s@p.shifter.io:443' % (user, PWD)


def ip_of(px, timeout=25):
    try:
        return requests.get('https://ipinfo.io/json',
                            proxies={'http': px, 'https': px},
                            timeout=timeout, verify=False).json().get('ip')
    except Exception as e:
        return 'ERR:%s' % type(e).__name__


def burst(px, n=40):
    """并发 N 个请求，模拟页面加载。"""
    def one(_):
        try:
            r = requests.get('https://ipinfo.io/json',
                             proxies={'http': px, 'https': px},
                             timeout=20, verify=False)
            return r.status_code
        except Exception:
            return 'ERR'
    with cf.ThreadPoolExecutor(max_workers=n) as ex:
        res = list(ex.map(one, range(n)))
    ok = sum(1 for r in res if r == 200)
    return ok, n


sid = 'burst%d' % (int(time.time()) % 1000000)
px = build(sid)
print('=' * 76)
print('  sid = %s' % sid)
print('=' * 76)
before = ip_of(px)
print('  并发前 IP   = %s' % before)

ok, n = burst(px, 40)
print('  并发 40 个请求：成功 %d/%d' % (ok, n))

after = ip_of(px)
print('  并发后 IP   = %s' % after)
print('  → IP 是否保持 = %s' % ('是 ✅' if before == after else '否 ⚠ 被打散'))

print('')
print('  再等 30 秒，看是否继续漂移：')
for k in range(3):
    time.sleep(10)
    cur = ip_of(px)
    print('    +%2ds  %-16s %s' % ((k + 1) * 10, cur,
                                  '同' if cur == after else '← 又变了'))
