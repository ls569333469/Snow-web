"""region 字段对照：同一香港 IP，三种 region 写法。

A  region=HK（现状）
B  不带 region 字段
C  region=US

若任一成功，说明 403 由 region 字段触发（代码问题）；
若全 403，则该字段不是原因。
"""
import json
import os
import sys
import time

sys.stdout.reconfigure(encoding='utf-8', errors='replace')
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import muselib as M
from muselib.session import Sess
import muselib.register as R
from playwright.sync_api import sync_playwright

ORIG_DO = Sess.do


def make_do(mode):
    def do(self, method, path, body=None, entry='login_home'):
        if body and isinstance(body, dict) and 'contact_point' in body:
            body = dict(body)
            if mode == 'none':
                body.pop('region', None)
            elif mode == 'us':
                body['region'] = 'US'
            elif mode == 'lower':
                body['region'] = 'hk'
        return ORIG_DO(self, method, path, body, entry)
    return do


def run(mode, label):
    Sess.do = make_do(mode)
    pw = sync_playwright().start()
    s = Sess(pw, tag='rg_%s' % mode, headless=True, region='hk')
    try:
        s.open()
        print('=' * 78)
        print('  %s   出口 %s' % (label, s.ip))
        print('=' * 78)
        r = M.register_only(s)
        print('  stage=%s  ok=%s' % (r['stage'], r['ok']))
        return label, r['stage'], s.ip
    except Exception as e:
        print('  异常 %s: %s' % (type(e).__name__, str(e)[:70]))
        return label, 'EXC', s.ip
    finally:
        try:
            s.close()
        except Exception:
            pass
        pw.stop()
        Sess.do = ORIG_DO
        time.sleep(2)


out = []
out.append(run('hkupper', 'A region=HK（现状）'))
out.append(run('none', 'B 不带 region'))
out.append(run('us', 'C region=US'))
out.append(run('lower', 'D region=hk 小写'))

print('')
print('=' * 78)
print('  汇总')
print('=' * 78)
for label, stage, ip in out:
    print('  %-24s %-16s %s' % (label, stage, ip))
