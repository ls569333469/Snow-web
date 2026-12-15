"""取证：抓界面流程里 register-completion 的完整请求，和我们的接口模式对比。

只读诊断，不改任何生产代码。

用法：python tools/capture_completion.py [hk|direct]
"""
import json
import os
import sys

sys.stdout.reconfigure(encoding='utf-8', errors='replace')
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import muselib as M
from muselib.session import Sess
from muselib.register_ui import register_ui as ui_register
from playwright.sync_api import sync_playwright

REGION = sys.argv[1] if len(sys.argv) > 1 else 'hk'
CAP = []


def on_request(req):
    if '/api/auth/native/' in req.url:
        CAP.append(('req', req.method, req.url.replace('https://muse.ai', ''),
                    dict(req.headers), req.post_data))


def on_response(resp):
    if '/api/auth/native/' in resp.url:
        try:
            body = resp.text()[:600]
        except Exception:
            body = ''
        CAP.append(('resp', resp.status,
                    resp.url.replace('https://muse.ai', ''), None, body))


def show_capture(title):
    print('')
    print('=' * 96)
    print('  %s' % title)
    print('=' * 96)
    for kind, a, url, headers, body in CAP:
        if kind == 'req':
            print('  → %s %s' % (a, url))
            if headers:
                for k in sorted(headers):
                    kl = k.lower()
                    if kl in ('accept', 'accept-language', 'content-type',
                              'origin', 'referer', 'x-hatch-csrf-token',
                              'x-hatch-caa-reg-entry-point',
                              'x-hatch-waterfall-id', 'sec-fetch-site',
                              'sec-fetch-mode', 'sec-fetch-dest',
                              'sec-ch-ua', 'sec-ch-ua-mobile',
                              'sec-ch-ua-platform', 'x-requested-with',
                              'priority', 'cookie'):
                        v = headers[k]
                        if kl in ('x-hatch-csrf-token', 'cookie'):
                            v = str(v)[:40] + '…'
                        print('       %-28s %s' % (k, str(v)[:90]))
                missing = [h for h in ('sec-fetch-site', 'sec-fetch-mode',
                                       'sec-fetch-dest', 'sec-ch-ua',
                                       'x-hatch-waterfall-id',
                                       'x-hatch-caa-reg-entry-point',
                                       'x-hatch-csrf-token', 'origin',
                                       'referer')
                           if h not in {k.lower() for k in headers}]
                print('       缺少常用头: %s' % (missing or '无'))
            if body:
                print('       体: %s' % body[:400])
        else:
            print('    ← [%s] %s' % (a, url))
            print('       %s' % (body or '')[:300].replace('\n', ' '))


def main():
    pw = sync_playwright().start()
    s = Sess(pw, tag='cap_%s' % REGION, headless=True, region=REGION)
    try:
        s.open()
        s.page.on('request', on_request)
        s.page.on('response', on_response)
        print('=' * 96)
        print('  界面流程取证   地区=%s   出口=%s' % (REGION, s.ip))
        print('=' * 96)
        r = ui_register(s)
        print('  界面结果: ok=%s stage=%s' % (r['ok'], r['stage']))
        try:
            print('  页面状态: %s' % s.state())
        except Exception:
            pass
        show_capture('界面流程实际发出的 auth 请求')
    finally:
        try:
            s.close()
        except Exception:
            pass
        pw.stop()

    # 打印我们接口模式的请求构成（从源码常量看，不发请求）
    print('')
    print('=' * 96)
    print('  我们接口模式（muselib/register.py）发送的内容')
    print('=' * 96)
    print('  POST /api/auth/native/register-completion')
    print('  头: X-Hatch-Caa-Reg-Entry-Point=login_home')
    print('      X-Hatch-Waterfall-Id=<会话级 uuid>')
    print('      X-Hatch-CSRF-Token=<从 cookie 重读>')
    print('  体: date_of_birth / first_name / last_name /'
          ' tos_content_version / remember_device')


if __name__ == '__main__':
    main()
