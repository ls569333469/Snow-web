"""逐个账号核对：profile 是否独立、TLS 指纹是否是 Chrome 栈。

对最近 N 个账号，各自打开自己的 profile，在各自的出口 IP 上：
  ① 打印 profile 目录（应互不相同）
  ② 统计该 profile 的 cookie 名字集合（用于判断是否串号）
  ③ 访问 tls.peet.ws 取 ja4 / 扩展数 / HTTP2 akamai
"""
import json
import os
import sys

sys.stdout.reconfigure(encoding='utf-8', errors='replace')
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import muselib as M
from muselib.session import Sess
from playwright.sync_api import sync_playwright

N = int(sys.argv[1]) if len(sys.argv) > 1 else 3

rows = M.load_results()
recent = rows[-N:]

print('=' * 92)
print('  逐个账号核对（最近 %d 个）' % len(recent))
print('=' * 92)

profiles = []
cookie_sets = []
results = []

for idx, r in enumerate(recent, 1):
    name = r.get('profile') or ''
    prof = os.path.join(M.PROFILES, name)
    print('')
    print('  [%d] %s' % (idx, r.get('email')))
    print('      region   = %s   ip = %s' % (r.get('region'), r.get('ip')))
    print('      profile  = %s' % name)
    print('      目录存在 = %s' % os.path.isdir(prof))
    if not os.path.isdir(prof):
        results.append((r.get('email'), name, 'NO_DIR', None, None))
        continue
    profiles.append(name)

    pw = sync_playwright().start()
    s = None
    try:
        s = Sess(pw, tag=name, headless=True, profile=prof,
                 region=r.get('region') or 'hk')
        s.open()
        print('      出口 IP  = %s' % s.ip)
        ck = s.cookies()
        cookie_sets.append((r.get('email'), set(ck.keys())))
        print('      cookie   = %d 个' % len(ck))

        # TLS 指纹
        ja4 = ext = akamai = None
        try:
            s.page.goto('https://tls.peet.ws/api/all', timeout=60000,
                        wait_until='domcontentloaded')
            s.page.wait_for_timeout(1200)
            j = json.loads(s.page.evaluate(
                "async () => await (await fetch('/api/all')).text()"))
            t = j.get('tls') or {}
            h2 = j.get('http2') or {}
            ja4 = t.get('ja4')
            ext = len(t.get('extensions') or [])
            akamai = h2.get('akamai_fingerprint_hash')
            print('      ja4      = %s' % ja4)
            print('      扩展数   = %s' % ext)
            print('      akamai   = %s' % akamai)
            print('      判定     = %s' % (
                'Chrome 栈 ✅' if str(ja4).startswith('t13d1518h2')
                and akamai else '异常 ⚠'))
        except Exception as e:
            print('      指纹采集失败 %s' % type(e).__name__)
        results.append((r.get('email'), name, 'OK', ja4, akamai))
    except Exception as e:
        print('      打开失败 %s: %s' % (type(e).__name__, str(e)[:60]))
        results.append((r.get('email'), name, 'OPEN_FAIL', None, None))
    finally:
        if s:
            try:
                s.close()
            except Exception:
                pass
        pw.stop()

print('')
print('=' * 92)
print('  汇总')
print('=' * 92)
print('  profile 目录唯一性：%d 个账号 → %d 个不同目录 %s'
      % (len(profiles), len(set(profiles)),
         '✅' if len(set(profiles)) == len(profiles) else '⚠ 有重复'))
print('')
print('  %-30s %-34s %-8s %s' % ('邮箱', 'profile', 'ja4', '判定'))
print('  ' + '-' * 84)
for em, name, st, ja4, ak in results:
    ok = 'Chrome ✅' if (ja4 and str(ja4).startswith('t13d1518h2')
                         and ak) else ('采集失败' if st == 'OK' else st)
    print('  %-30s %-34s %-8s %s'
          % (str(em)[:30], str(name)[:34],
             (str(ja4)[:20] if ja4 else '-'), ok))

if len(cookie_sets) >= 2:
    print('')
    print('  cookie 隔离检查（两两比较名字集合）：')
    for i in range(len(cookie_sets)):
        for j in range(i + 1, len(cookie_sets)):
            a, b = cookie_sets[i], cookie_sets[j]
            same = a[1] == b[1]
            print('    %-24s vs %-24s 名字集合相同=%s（值是否相同需另看）'
                  % (str(a[0])[:24], str(b[0])[:24], same))
