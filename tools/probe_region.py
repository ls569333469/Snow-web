"""判断当前出口 IP 在 Muse 眼里是否属于「开放地区」。

原理：未开放地区的账号在 /access 会看到
        "Muse isn't available in your country or region yet" + Join waitlist
      而开放地区直接给条款/准入。

不过注册前拿不到账号页面，所以用另一种更便宜的代理判断：
  访问 muse.ai 首页，看是否出现 region 相关的提示文案。

用法：
  python tools/probe_region.py            用系统网络（走 TUN 规则）
"""
import os
import sys

sys.stdout.reconfigure(encoding='utf-8', errors='replace')
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import muselib as M
from playwright.sync_api import sync_playwright

KEYS = ('not available in your country', 'isn\u2019t available in your',
        'isn\'t available in your', 'country or region', 'waitlist',
        '等候名單', '等候名单', '尚未在', '未在你的國家')


def probe(region):
    pw = sync_playwright().start()
    s = M.Sess(pw, tag='regionprobe', headless=True, region=region)
    try:
        s.open(goto=False)
        s.page.goto('https://muse.ai/', timeout=90000,
                    wait_until='domcontentloaded')
        s.page.wait_for_timeout(7000)
        txt = (s.page.inner_text('body') or '')
        low = txt.lower()
        hits = [k for k in KEYS if k.lower() in low]
        print('  出口 IP = %s' % s.ip)
        print('  URL     = %s' % s.url_path())
        print('  命中关键词 = %s' % (hits or '无'))
        print('  判定     = %s' % ('未开放地区（会进候补）' if hits else '未见地区限制'))
        print('')
        print('  页面前 200 字：')
        print('   %s' % txt[:200].replace('\n', ' | '))
    finally:
        s.close()
        pw.stop()


if __name__ == '__main__':
    probe(sys.argv[1] if len(sys.argv) > 1 else 'direct')
