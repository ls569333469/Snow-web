"""A/B 对照：走代理 vs 直连，同一浏览器环境下对比 IP 与 TLS/HTTP2 指纹。

目的：判断 403 的差异到底来自「IP 地址本身」还是「代理链路改变了指纹」。
"""
import json
import os
import sys

sys.stdout.reconfigure(encoding='utf-8', errors='replace')
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import muselib as M
from muselib.session import Sess
from playwright.sync_api import sync_playwright

PROBE = 'https://tls.peet.ws/api/all'


def collect(sess, label):
    """在浏览器里取 IP 与指纹，同时看请求头里有没有代理痕迹。"""
    out = {'label': label, 'ip': sess.ip}
    try:
        sess.page.goto(PROBE, timeout=60000, wait_until='domcontentloaded')
        sess.page.wait_for_timeout(1200)
        j = json.loads(sess.page.evaluate(
            "async () => await (await fetch('/api/all')).text()"))
        t = j.get('tls') or {}
        h2 = j.get('http2') or {}
        out['ja4'] = t.get('ja4')
        out['ext'] = len(t.get('extensions') or [])
        out['akamai'] = h2.get('akamai_fingerprint_hash')
        out['h2_sent'] = (h2.get('sent_frames') or [{}])[0].get(
            'frame_type') if h2.get('sent_frames') else None
        out['seen_ip'] = j.get('ip')
        # 服务端看到的头里有没有代理痕迹
        hdrs = j.get('http1') or {}
        out['headers'] = sorted((hdrs.get('headers') or {}).keys())
        out['ua'] = (hdrs.get('headers') or {}).get('user-agent', '')
    except Exception as e:
        out['error'] = '%s: %s' % (type(e).__name__, str(e)[:70])
    return out


def run(label, region):
    pw = sync_playwright().start()
    s = None
    try:
        s = Sess(pw, tag='ab_%s' % label, headless=True, region=region)
        s.open()
        return collect(s, label)
    except Exception as e:
        return {'label': label, 'error': '%s: %s'
                % (type(e).__name__, str(e)[:70])}
    finally:
        if s:
            s.close()
        pw.stop()


a = run('proxy-hk', 'hk')
b = run('direct', 'direct')

print('=' * 88)
print('  A/B 对照')
print('=' * 88)
for r in (a, b):
    print('  ── %s ──' % r.get('label'))
    if r.get('error'):
        print('    错误 %s' % r['error'])
        continue
    print('    Sess 记录的出口 IP = %s' % r.get('ip'))
    print('    tls.peet 看到的 IP = %s' % r.get('seen_ip'))
    print('    ja4                = %s' % r.get('ja4'))
    print('    扩展数             = %s' % r.get('ext'))
    print('    HTTP2 akamai       = %s' % r.get('akamai'))
    print('    UA                 = %s' % str(r.get('ua'))[:70])
    h = [x for x in (r.get('headers') or [])
         if x.lower() in ('via', 'x-forwarded-for', 'forwarded',
                          'proxy-connection', 'x-real-ip')]
    print('    代理痕迹头         = %s' % (h or '无'))
    print('')

print('=' * 88)
print('  比对结论')
print('=' * 88)
if a.get('error') or b.get('error'):
    print('  有一侧失败，无法比对')
else:
    print('  ja4 相同        = %s' % (a.get('ja4') == b.get('ja4')))
    print('  扩展数相同      = %s' % (a.get('ext') == b.get('ext')))
    print('  akamai 相同     = %s' % (a.get('akamai') == b.get('akamai')))
    print('  IP 不同         = %s  （%s vs %s）'
          % (a.get('seen_ip') != b.get('seen_ip'),
             a.get('seen_ip'), b.get('seen_ip')))
