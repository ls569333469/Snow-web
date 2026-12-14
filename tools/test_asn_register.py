"""按 ASN 定向测试注册：看是不是只有常用 ASN 被封。

Full Geo 池支持 asn- 定向，所以可以换到不同运营商的家宽段，
避开今天已经打了 113 个 IP 的那几个 ASN。
"""
import os
import re
import sys
import time

sys.stdout.reconfigure(encoding='utf-8', errors='replace')
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import muselib as M
from muselib.session import Sess
from playwright.sync_api import sync_playwright

ENV = {}
for line in open(os.path.join(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__))), '.env'), encoding='utf-8'):
    line = line.strip()
    if '=' in line and not line.startswith('#'):
        k, v = line.split('=', 1)
        ENV[k.strip()] = v.strip()

m = re.match(r'http://([^:]+):([^@]+)@(.+)', ENV['PROXY'])
base_user, PWD = m.group(1), m.group(2)
parts = base_user.split('-')
keep, i = [], 0
while i < len(parts):
    if parts[i].lower() in ('country', 'state', 'city', 'asn', 'sid',
                            'ttl') and i + 1 < len(parts):
        i += 2
        continue
    keep.append(parts[i])
    i += 1
BASE = '-'.join(keep)

# 香港主要住宅运营商 ASN
ASNS = [
    ('17924',  'SmarTone'),
    ('137872', 'China Mobile HK'),
    ('4760',   'HKT'),
]


def build(geo, sid, ttl=1800):
    user = '%s-%s-sid-%s-ttl-%d' % (BASE, geo, sid, ttl)
    return 'http://%s:%s@p.shifter.io:443' % (user, PWD)


def one(asn, name):
    sid = 'a%s' % (int(time.time() * 1000) % 1000000)
    px = build('country-hk-asn-%s' % asn, sid)
    print('=' * 84)
    print('  ASN %s (%s)   sid=%s' % (asn, name, sid))
    print('=' * 84)
    pw = sync_playwright().start()
    s = Sess(pw, tag='asn_%s' % asn, headless=True, region='hk', proxy=px)
    try:
        s.open()
        print('  出口 IP = %s' % s.ip)
        r = M.register_only(s)
        print('  register ok=%s stage=%s' % (r['ok'], r['stage']))
        if r.get('verify_required'):
            print('  验证 = %s' % (r.get('verify_desc') or '—'))
        return r
    except Exception as e:
        print('  异常 %s: %s' % (type(e).__name__, str(e)[:80]))
        return None
    finally:
        try:
            s.close()
        except Exception:
            pass
        pw.stop()


results = []
for asn, name in ASNS:
    r = one(asn, name)
    results.append((asn, name, r))
    print('')

print('=' * 84)
print('  汇总')
print('=' * 84)
for asn, name, r in results:
    if not r:
        print('  ASN %-8s %-18s 异常' % (asn, name))
    else:
        print('  ASN %-8s %-18s register=%s' % (asn, name, r.get('stage')))
