"""TLS/HTTP2 指纹自检 —— 确认请求走的是 Chrome 栈还是 HTTP 客户端栈。

这是「账号环境问题」的诊断工具。结论（2026-12-13 实测）：
  ctx.request  → ja4=t13d5211_...  扩展 11 个  HTTP2 指纹 None（=没有）
  page.fetch   → ja4=t13d1518h2_... 扩展 20 个  HTTP2 指纹 52d84b11...

服务端能靠 TLS 握手分辨「浏览器」和「脚本」，所以所有请求必须走 page.evaluate(fetch)。

用法：
  python verify_tls.py            # 不走代理
  python verify_tls.py hk         # 走 Shifter 香港代理
"""
import json
import os
import sys

sys.stdout.reconfigure(encoding='utf-8', errors='replace')
WEB = r'D:\Axiangmu\muse网页端\web'
os.chdir(WEB)
sys.path.insert(0, WEB)

import envload  # noqa: E402
envload.load()
from region_batch_har import proxy_for, new_sid, pw_proxy  # noqa: E402
from playwright.sync_api import sync_playwright  # noqa: E402

PROBE = 'https://tls.peet.ws/'
UA = ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
      '(KHTML, like Gecko) Chrome/158.0.0.0 Safari/537.36')
REGION = (sys.argv[1] if len(sys.argv) > 1 else '').lower()


def show(tag, j):
    t = j.get('tls') or {}
    h2 = j.get('http2') or {}
    print(f'\n  【{tag}】')
    print(f'    ja3_hash       = {t.get("ja3_hash")}')
    print(f'    ja4            = {t.get("ja4")}')
    print(f'    TLS 扩展数     = {len(t.get("extensions") or [])}')
    print(f'    HTTP2 akamai   = {h2.get("akamai_fingerprint_hash")}')
    print(f'    出口 IP        = {j.get("ip")}')
    return t.get('ja4'), len(t.get('extensions') or []), \
        h2.get('akamai_fingerprint_hash')


def main():
    pw = sync_playwright().start()
    kw = {}
    if REGION:
        kw['proxy'] = pw_proxy(proxy_for(REGION, sid=new_sid(), ttl=900))
        print(f'代理: Shifter {REGION.upper()}')
    br = pw.chromium.launch(channel='chrome', headless=True,
                            args=['--ignore-certificate-errors'])
    ctx = br.new_context(locale='zh-HK', timezone_id='Asia/Hong_Kong',
                         viewport={'width': 1366, 'height': 900},
                         user_agent=UA, **kw)

    print('=' * 90)
    print('TLS / HTTP2 指纹对比')
    print('=' * 90)

    # A. ctx.request（错误做法）
    try:
        r = ctx.request.get(PROBE + 'api/all', timeout=40000)
        ja4a, exta, h2a = show('ctx.request（裸 HTTP 客户端）', r.json())
    except Exception as e:
        print(f'\n  ctx.request 失败 {type(e).__name__}')
        ja4a = exta = h2a = None

    # B. page.evaluate(fetch)（正确做法）
    page = ctx.new_page()
    try:
        page.goto(PROBE, timeout=60000, wait_until='domcontentloaded')
        page.wait_for_timeout(1500)
        j = json.loads(page.evaluate(
            "async () => await (await fetch('/api/all')).text()"))
        ja4b, extb, h2b = show('page.evaluate(fetch)（Chrome 网络栈）', j)
    except Exception as e:
        print(f'\n  page.fetch 失败 {type(e).__name__}')
        ja4b = extb = h2b = None

    print('\n' + '=' * 90)
    print('判定')
    print('=' * 90)
    if ja4a and ja4b:
        if ja4a == ja4b:
            print('  两条路径指纹相同 → TLS 不是问题（当前环境）')
        else:
            print('  ★ 两条路径指纹不同 → 必须用 page.evaluate(fetch)')
            print(f'    ctx.request : {ja4a}  扩展 {exta}  H2 {h2a}')
            print(f'    page.fetch  : {ja4b}  扩展 {extb}  H2 {h2b}')
    if h2b:
        print(f'\n  ✓ 当前 page.fetch 的 HTTP2 指纹正常（{str(h2b)[:24]}...）')

    try:
        ctx.close(); br.close(); pw.stop()
    except Exception:
        pass


if __name__ == '__main__':
    main()
