"""走完 /access 落地引导：disclosure → terms → welcome，把 waitlist 解掉。

复用已注册的 profile，逐屏点 Continue，每屏抓 API 请求并读状态。
用法：python walk_onboarding.py [profile目录名]
"""
import json
import os
import re
import sys
import time

sys.stdout.reconfigure(encoding='utf-8', errors='replace')
WEB = r'D:\Axiangmu\muse网页端\web'
os.chdir(WEB)
sys.path.insert(0, WEB)

import envload  # noqa: E402
envload.load()
from region_batch_har import proxy_for, new_sid, pw_proxy  # noqa: E402
from playwright.sync_api import sync_playwright  # noqa: E402

ART = os.path.join(os.path.dirname(WEB), 'artifacts')
REGION = 'HK'
LOC, TZ = 'zh-HK', 'Asia/Hong_Kong'
UA = ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
      '(KHTML, like Gecko) Chrome/158.0.0.0 Safari/537.36')


def log(m):
    print(m, flush=True)


def state(page):
    """从页面 HTML 读关键状态"""
    out = {}
    try:
        html = page.content()
        for k in ('ccvStatus', 'waitlistStatus', 'hasProvisionedVm',
                  'inviteCodeEntryAvailable', 'waitlistAvailable',
                  'hasCompletedHatchActivation', 'onboardingStatus',
                  'isTosAccepted'):
            m = re.search(re.escape(k) + r'\\?\"?\s*:\s*\\?\"?([\w]+|null)',
                          html)
            if m:
                out[k] = m.group(1)
    except Exception:
        pass
    return out


def buttons(page):
    try:
        return page.evaluate("""() => [...document.querySelectorAll(
          'button,div[role=button],[role=button]')]
          .filter(e => {const r = e.getBoundingClientRect();
                        return r.width > 30 && r.height > 15;})
          .map(e => {const r = e.getBoundingClientRect();
                     return {x: Math.round(r.x+r.width/2),
                             y: Math.round(r.y+r.height/2),
                             txt: (e.innerText||'').trim().slice(0,36)};})
          .filter(o => o.txt)""")
    except Exception:
        return []


def main():
    # 找到最新或指定的 profile
    pdirs = sorted([d for d in os.listdir(os.path.join(ART, 'profiles'))
                    if d.startswith('hk_')],
                   reverse=True) if os.path.isdir(os.path.join(ART,
                                                               'profiles')) \
        else []
    if len(sys.argv) > 1:
        target = sys.argv[1]
    elif pdirs:
        target = pdirs[0]
    else:
        log('没有可用的 profile')
        return
    profile = os.path.join(ART, 'profiles', target)

    log('=' * 100)
    log(f'落地引导  profile={target}')
    log('=' * 100)

    sid = new_sid()
    proxy = proxy_for(REGION.lower(), sid=sid, ttl=2400)

    pw = sync_playwright().start()
    ctx = pw.chromium.launch_persistent_context(
        profile, channel='chrome', headless=False, proxy=pw_proxy(proxy),
        user_agent=UA, viewport={'width': 1366, 'height': 900},
        locale=LOC, timezone_id=TZ,
        args=['--start-maximized', '--disable-blink-features=AutomationControlled',
              f'--lang={LOC}'])
    ctx.add_init_script(
        "Object.defineProperty(navigator,'webdriver',{get:()=>undefined});")
    page = ctx.pages[0] if ctx.pages else ctx.new_page()
    page.set_default_timeout(30000)

    net = []
    page.on('request', lambda r: net.append({
        'm': r.method, 'u': r.url.replace('https://muse.ai', ''),
        'b': (r.post_data or '')[:260],
    }) if '/api/' in r.url and 'falco' not in r.url else None)

    log('\n[1] 打开 /access')
    page.goto('https://muse.ai/access', timeout=90000,
              wait_until='domcontentloaded')
    page.wait_for_timeout(9000)
    log(f'  URL = {page.url.replace("https://muse.ai", "")}')
    log(f'  状态 = {state(page)}')

    log('\n[2] 逐屏点 Continue')
    for step in range(10):
        btns = buttons(page)
        cur = page.url.replace('https://muse.ai', '')
        st = state(page)
        log(f'\n  --- step {step + 1}  URL={cur}  {st} ---')

        # 已经落地（有 VM 或已 admitted）就停
        if st.get('waitlistStatus') == 'admitted':
            log('  ★ waitlistStatus = admitted，完成')
            break
        if st.get('hasProvisionedVm') == 'true':
            log('  ★ hasProvisionedVm = true，完成')
            break

        want = [b for b in btns if any(
            k in b['txt'].lower() for k in
            ('continue', '继续', '繼續', 'get started', 'allow',
             'agree', '同意', '接受', 'confirm', 'next', '下一步',
             'try muse', 'open', '开始', '開始', 'join'))]
        log('  按钮: ' + ' | '.join(f'{b["txt"]}' for b in btns[:10]))
        if not want:
            log('  没有可点的推进按钮，停')
            break

        net.clear()
        b = want[0]
        log(f'  点 "{b["txt"]}" ({b["x"]},{b["y"]})')
        try:
            page.mouse.move(b['x'], b['y'])
            page.wait_for_timeout(250)
            page.mouse.click(b['x'], b['y'])
        except Exception as e:
            log(f'    点击失败 {type(e).__name__}')
            break
        page.wait_for_timeout(8000)

        for r in net:
            log(f'    ★ {r["m"]:<5} {r["u"][:88]}')
            if r['b']:
                log(f'         body: {r["b"][:150]}')

    log('\n' + '=' * 100)
    log('最终')
    log('=' * 100)
    page.wait_for_timeout(4000)
    log(f'  URL = {page.url.replace("https://muse.ai", "")}')
    log(f'  状态 = {state(page)}')
    try:
        txt = page.inner_text('body') or ''
        log(f'  页面文本: {txt[:400].replace(chr(10), " | ")}')
    except Exception:
        pass

    out = {'profile': target, 'final_url': page.url,
           'state': state(page), 'buttons': buttons(page)[:15]}
    p = os.path.join(ART, f'onboarding_{target}.json')
    with open(p, 'w', encoding='utf-8') as f:
        json.dump(out, f, ensure_ascii=False, indent=2)
    log(f'\n  已保存 {p}')
    log('  浏览器保持打开，可人工继续点')


if __name__ == '__main__':
    main()
