"""摸清香港的官方协议要求（不碰任何变体）。

步骤：
  ① 全新 profile + Shifter HK + Chrome TLS → 按服务端下发的 tos 原样注册
  ② dump restart / confirm 的完整规则（TOS 版本、条款、要求字段）
  ③ 注册后打开 /access，用 CDP 抓每一次 XHR/fetch
  ④ 点掉页面上的 Continue（如果有），抓它触发的请求
  ⑤ 再查状态，看 waitlistStatus 是否从 null → admitted
"""
import json
import os
import re
import shutil
import sys
import time

sys.stdout.reconfigure(encoding='utf-8', errors='replace')
WEB = r'D:\Axiangmu\muse网页端\web'
os.chdir(WEB)
sys.path.insert(0, WEB)

import envload  # noqa: E402
envload.load()
from region_batch_har import proxy_for, new_sid, pw_proxy, ip_via  # noqa: E402
from mailtd_adapter import make_mailtd  # noqa: E402
from playwright.sync_api import sync_playwright  # noqa: E402

REGION = 'HK'
LOC, TZ = 'zh-HK', 'Asia/Hong_Kong'
ART = os.path.join(os.path.dirname(WEB), 'artifacts')
UA = ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
      '(KHTML, like Gecko) Chrome/158.0.0.0 Safari/537.36')

JS_FETCH = """
async ([path, method, body, extraHeaders]) => {
    const headers = Object.assign({
        'Content-Type': 'application/json', 'Accept': '*/*',
        'Accept-Language': navigator.languages.join(','),
    }, extraHeaders || {});
    const opt = { method, headers, credentials: 'include',
                  mode: 'same-origin', cache: 'no-store' };
    if (body !== null && body !== undefined) opt.body = body;
    try {
        const r = await fetch(path, opt);
        return {status: r.status, text: await r.text()};
    } catch (e) { return {status: -1, text: 'ERR:' + String(e)}; }
}
"""


def log(m):
    print(m, flush=True)


def main():
    tag = time.strftime('%Y%m%d_%H%M%S')
    profile = os.path.join(ART, 'profiles', f'hk_rules_{tag}')
    sid = new_sid()
    proxy = proxy_for(REGION.lower(), sid=sid, ttl=2400)

    log('=' * 100)
    log(f'香港官方规则探测   profile={os.path.basename(profile)}')
    log('=' * 100)
    log(f'  出口 IP = {ip_via(proxy)}')

    mail = make_mailtd()
    st, addr, _ = mail.create()
    log(f'  邮箱    = {addr}')

    os.makedirs(profile, exist_ok=True)
    pw = sync_playwright().start()
    ctx = pw.chromium.launch_persistent_context(
        profile, channel='chrome', headless=True, proxy=pw_proxy(proxy),
        user_agent=UA, viewport={'width': 1366, 'height': 900},
        locale=LOC, timezone_id=TZ,
        args=['--disable-blink-features=AutomationControlled',
              f'--lang={LOC}'])
    ctx.add_init_script(
        "Object.defineProperty(navigator,'webdriver',{get:()=>undefined});")
    page = ctx.pages[0] if ctx.pages else ctx.new_page()
    page.set_default_timeout(30000)

    # 抓所有请求
    net = []
    page.on('request', lambda r: net.append({
        'm': r.method, 'u': r.url, 'body': (r.post_data or '')[:300]
    }) if '/api/' in r.url or 'muse.ai' in r.url else None)

    page.goto('https://muse.ai/', timeout=90000, wait_until='domcontentloaded')
    page.wait_for_timeout(4000)

    def read_csrf():
        for c in ctx.cookies():
            if c['name'] == 'hatch_native_auth_csrf':
                return c['value'].split('.')[0]
        return ''

    csrf = ''

    def do(method, path, body=None):
        nonlocal csrf
        cur = read_csrf()
        if cur:
            csrf = cur
        h = {'X-Hatch-Caa-Reg-Entry-Point': 'login_home'}
        if csrf:
            h['X-Hatch-CSRF-Token'] = csrf
        payload = None if body is None else json.dumps(body)
        try:
            r = page.evaluate(JS_FETCH, [path, method, payload, h])
        except Exception as e:
            r = {'status': -1, 'text': f'EVAL:{type(e).__name__}'}
        return r.get('status'), r.get('text') or ''

    # ---------- ① 规则：restart ----------
    log('\n' + '=' * 100)
    log('① restart —— 服务端下发的规则')
    log('=' * 100)
    s, t = do('POST', '/api/auth/native/restart', {})
    j = {}
    try:
        j = json.loads(t)
    except Exception:
        pass
    log(f'  status={s}')
    log(f'  csrf_token={"有" if j.get("csrf_token") else "无"}')
    log(f'  flow_state={j.get("flow_state")}')
    tos = j.get('tos') or {}
    log(f'  tos.content_version = {tos.get("content_version")}')
    log(f'  tos.groups = {len(tos.get("groups") or [])} 组')
    for g in (tos.get('groups') or [])[:4]:
        docs = [d.get('label') for d in (g.get('documents') or [])]
        log(f'    - {g.get("token")}: {docs}')
    log(f'  其它字段: {[k for k in j if k not in ("tos", "csrf_token")]}')
    log(f'  条款正文片段: {json.dumps(tos.get("clause"), ensure_ascii=False)[:260]}')

    # ---------- ② 注册 ----------
    log('\n' + '=' * 100)
    log('② 按服务端下发的 tos 原样注册（不传任何变体）')
    log('=' * 100)
    s, t = do('POST', '/api/auth/native/send-otp',
              {'contact_point': addr, 'region': REGION})
    log(f'  send-otp [{s}] {(t or "")[:140]}')

    sn = mail.snapshot(addr)
    code, meta = mail.wait_code(addr, max_wait=200, before_ids=sn)
    log(f'  code={code}')

    s, t = do('POST', '/api/auth/native/confirm-otp',
              {'otp_code': code, 'remember_device': True,
               'supports_muse_link_transparency': True,
               'security_key_related_origins': True})
    j2 = {}
    try:
        j2 = json.loads(t)
    except Exception:
        pass
    ctos = (j2.get('tos') or {}).get('content_version')
    log(f'  confirm [{s}] state={j2.get("registration_state")}')
    log(f'  服务端要求 tos = {ctos}   ← 原样使用，不覆盖')
    log(f'  requires_name = {j2.get("requires_name")}')

    s, t = do('POST', '/api/auth/native/register-completion',
              {'date_of_birth': '1994-06-18',
               'first_name': 'Chi Hang', 'last_name': 'Wong',
               'tos_content_version': ctos,
               'remember_device': True})
    log(f'  register [{s}] {(t or "")[:160]}')
    built = s == 200

    # ---------- ③ 落地页 + 抓请求 ----------
    log('\n' + '=' * 100)
    log('③ 打开 /access，抓页面发出的所有 API 请求')
    log('=' * 100)
    net.clear()
    page.goto('https://muse.ai/access', timeout=90000,
              wait_until='domcontentloaded')
    page.wait_for_timeout(10000)
    log(f'  落地 URL: {page.url.replace("https://muse.ai", "")}')
    log(f'  期间 API 请求 {len(net)} 条:')
    seen = set()
    for r in net:
        key = (r['m'], r['u'].split('?')[0])
        if key in seen:
            continue
        seen.add(key)
        u = r['u'].replace('https://muse.ai', '')
        log(f"    {r['m']:<5} {u[:100]}")
        if r['body']:
            log(f"          body: {r['body'][:140]}")

    # 页面状态
    try:
        html = page.content()
        log('\n  页面内嵌状态:')
        for k in ('ccvStatus', 'waitlistStatus', 'hasProvisionedVm',
                  'inviteCodeEntryAvailable', 'waitlistAvailable',
                  'hasCompletedHatchActivation', 'onboardingStatus'):
            m = re.search(re.escape(k) + r'\\?\"?\s*:\s*\\?\"?([\w]+|null)',
                          html)
            if m:
                log(f'    {k} = {m.group(1)}')
    except Exception:
        pass

    # ---------- ④ 找并点 Continue ----------
    log('\n' + '=' * 100)
    log('④ 找页面上的 Continue / 继续 按钮并点击，抓它发的请求')
    log('=' * 100)
    btns = page.evaluate("""() => [...document.querySelectorAll(
      'button,div[role=button],[role=button],a')]
      .filter(e => {
        const r = e.getBoundingClientRect();
        return r.width > 30 && r.height > 15;
      })
      .slice(0, 40)
      .map(e => {
        const r = e.getBoundingClientRect();
        return {x: Math.round(r.x+r.width/2), y: Math.round(r.y+r.height/2),
                txt: (e.innerText||'').trim().slice(0,40)};
      })
      .filter(o => o.txt)""")
    log(f'  可点按钮 {len(btns)} 个:')
    for b in btns[:15]:
        log(f"    ({b['x']},{b['y']}) \"{b['txt']}\"")

    targets = [b for b in btns
               if any(k in b['txt'].lower() for k in
                      ('continue', '继续', '繼續', 'get started', '开始',
                       '開始', 'agree', '同意', 'accept', '接受'))]
    log(f'  命中目标按钮 {len(targets)} 个')

    net.clear()
    for b in targets[:3]:
        log(f'  点击 ({b["x"]},{b["y"]}) "{b["txt"]}"')
        try:
            page.mouse.click(b['x'], b['y'])
        except Exception as e:
            log(f'    点击失败 {type(e).__name__}')
            continue
        page.wait_for_timeout(8000)
        log(f'    点击后 URL: {page.url.replace("https://muse.ai", "")}')
        log(f'    期间请求 {len(net)} 条:')
        for r in net:
            u = r['u'].replace('https://muse.ai', '')
            log(f"      {r['m']:<5} {u[:100]}  {r['body'][:100]}")

    # ---------- ⑤ 最终状态 ----------
    log('\n' + '=' * 100)
    log('⑤ 最终状态')
    log('=' * 100)
    page.wait_for_timeout(5000)
    log(f'  URL: {page.url.replace("https://muse.ai", "")}')
    try:
        html = page.content()
        for k in ('ccvStatus', 'waitlistStatus', 'hasProvisionedVm',
                  'inviteCodeEntryAvailable', 'waitlistAvailable',
                  'hasCompletedHatchActivation'):
            m = re.search(re.escape(k) + r'\\?\"?\s*:\s*\\?\"?([\w]+|null)',
                          html)
            if m:
                log(f'    {k} = {m.group(1)}')
    except Exception:
        pass
    try:
        txt = page.inner_text('body') or ''
        log(f'  页面文本: {txt[:400].replace(chr(10), " | ")}')
    except Exception:
        pass

    out = {'account': addr, 'built': built, 'final_url': page.url,
           'tos': ctos, 'buttons': btns[:20],
           'api_calls': [{'m': r['m'], 'u': r['u']} for r in net]}
    p = os.path.join(ART, f'hk_rules_{tag}.json')
    with open(p, 'w', encoding='utf-8') as f:
        json.dump(out, f, ensure_ascii=False, indent=2)
    log(f'\n  已保存 {p}')


if __name__ == '__main__':
    main()
