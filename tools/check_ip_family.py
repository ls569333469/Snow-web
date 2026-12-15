"""检测经 Shifter 代理访问时，出口是 IPv4 还是 IPv6。

Muse 明确提示：IPv6 访问暂不支持注册，必须切到 IPv4 网络。
所以先确认我们这条链路对端看到的地址族。
"""
import re
import sys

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

sid = 'fam%d' % (__import__('time').time() % 1000000)
user = '%s-country-hk-sid-%s-ttl-1200' % (BASE, sid)
PX = 'http://%s:%s@p.shifter.io:443' % (user, PWD)
proxies = {'http': PX, 'https': PX}


def probe(url, label):
    try:
        r = requests.get(url, proxies=proxies, timeout=20, verify=False)
        txt = (r.text or '').strip()[:70]
        fam = 'IPv6' if ':' in txt else ('IPv4' if '.' in txt else '?')
        print('  %-34s [%s] %-5s %s' % (label, r.status_code, fam, txt))
        return fam, txt
    except Exception as e:
        print('  %-34s 失败 %s' % (label, type(e).__name__))
        return None, None


print('=' * 84)
print('  经 Shifter 香港代理 sid=%s' % sid)
print('=' * 84)
probe('https://api.ipify.org?format=json', 'ipify（IPv4 优先）')
probe('https://api64.ipify.org?format=json', 'api64（v4/v6 都返回）')
probe('https://ipv4.icanhazip.com', 'icanhazip（仅 IPv4）')
probe('https://ipv6.icanhazip.com', 'icanhazip（仅 IPv6）')
probe('https://v6.ident.me', 'ident.me（仅 IPv6）')

print('')
print('=' * 84)
print('  不经代理（系统 / VPN）对照')
print('=' * 84)
for url, label in (('https://ipv4.icanhazip.com', 'icanhazip（仅 IPv4）'),
                   ('https://ipv6.icanhazip.com', 'icanhazip（仅 IPv6）')):
    try:
        r = requests.get(url, timeout=15, verify=False)
        txt = (r.text or '').strip()[:60]
        print('  %-34s [%s] %s' % (label, r.status_code, txt))
    except Exception as e:
        print('  %-34s 失败 %s' % (label, type(e).__name__))
