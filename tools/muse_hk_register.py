"""Muse 香港通道注册 —— 完整生产脚本（已验证跑通）

完整链路：
  ① 全新 Chrome profile + Shifter 香港代理 + Chrome 真实 TLS
  ② 4 步 API 注册 → ccv_status = not_required
  ③ POST /api/hatch/accept-tos → isTosAccepted = true
  ④ 重新加载触发 POST /api/hatch/vm/wake → waitlistStatus = admitted, VM 已分配

三个条件全部达成才算可用账号：
  ccvStatus = not_required  且  waitlistStatus = admitted  且  hasProvisionedVm = true

用法：
  python muse_hk_register.py                 # 跑 1 个
  python muse_hk_register.py --count 3       # 跑 3 个
  python muse_hk_register.py --count 5 --headless
  python muse_hk_register.py --recheck <profile名>   # 只复查已有 profile

关键经验（踩过的坑，别再踩）：
  · 每发一个请求前必须从 cookie 重读 CSRF —— 服务端会轮换，用旧值 403 csrfFailed
  · 必须用全新 profile，不能复用 context
  · 必须走 page.evaluate(fetch)，不能用 ctx.request（TLS 指纹会暴露）
  · tos_content_version 必须用 confirm-otp 返回的值，不能覆盖成巴西变体
  · 香港属 nux_type=ROW，accept-tos 要带 disclosure_version
"""
import argparse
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

PROJECT = os.path.dirname(WEB)
ART = os.path.join(PROJECT, 'artifacts')
PROFILES = os.path.join(ART, 'profiles')
RESULT_FILE = os.path.join(ART, 'hk_accounts.json')

REGION = 'HK'
LOC, TZ = 'zh-HK', 'Asia/Hong_Kong'
UA = ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
      '(KHTML, like Gecko) Chrome/158.0.0.0 Safari/537.36')

JS_FETCH = """
async ([path, method, body, extraHeaders]) => {
    const headers = Object.assign({
        'Content-Type': 'application/json',
        'Accept': '*/*',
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


def read_state(page):
    """从页面 HTML 读四个关键状态"""
    out = {}
    try:
        html = page.content()
        for k in ('ccvStatus', 'waitlistStatus', 'hasProvisionedVm',
                  'isTosAccepted'):
            m = re.search(re.escape(k) + r'\\?\"?\s*:\s*\\?\"?([\w]+|null)',
                          html)
            if m:
                out[k] = m.group(1)
    except Exception:
        pass
    return out


def find_buttons(page, keys):
    try:
        btns = page.evaluate("""() => [...document.querySelectorAll(
          'button,div[role=button],[role=button],a')]
          .filter(e => {const r = e.getBoundingClientRect();
                        return r.width > 25 && r.height > 12;})
          .map(e => {const r = e.getBoundingClientRect();
                     return {x: Math.round(r.x+r.width/2),
                             y: Math.round(r.y+r.height/2),
                             txt: (e.innerText||'').trim().slice(0,40)};})
          .filter(o => o.txt)""")
    except Exception:
        return []
    return [b for b in btns
            if any(k in b['txt'].lower() for k in keys)]


def register_one(idx, total, headless=False):
    """注册一个账号，返回结果 dict"""
    tag = time.strftime('%Y%m%d_%H%M%S')
    profile = os.path.join(PROFILES, f'hk_{tag}_{idx}')
    sid = new_sid()
    proxy = proxy_for('hk', sid=sid, ttl=2400)

    res = {'idx': idx, 'ts': tag, 'profile': os.path.basename(profile),
           'sid': sid, 'ok': False, 'stage': '', 'ccv': '',
           'waitlist': '', 'vm': '', 'tos': '', 'email': '', 'ip': ''}

    log('=' * 100)
    log(f'[{idx}/{total}] 香港注册    profile={os.path.basename(profile)}')
    log('=' * 100)

    res['ip'] = ip_via(proxy)
    log(f'  出口 IP = {res["ip"]}')

    mail = make_mailtd()
    st, addr, _ = mail.create()
    if not addr:
        res['stage'] = 'mail_create_failed'
        log('  ✗ 邮箱创建失败')
        return res
    res['email'] = addr
    log(f'  邮箱    = {addr}')

    os.makedirs(profile, exist_ok=True)
    pw = sync_playwright().start()
    ctx = None
    try:
        ctx = pw.chromium.launch_persistent_context(
            profile, channel='chrome', headless=headless,
            proxy=pw_proxy(proxy), user_agent=UA,
            viewport={'width': 1366, 'height': 900},
            locale=LOC, timezone_id=TZ,
            args=['--start-maximized',
                  '--disable-blink-features=AutomationControlled',
                  f'--lang={LOC}'])
        ctx.add_init_script(
            "Object.defineProperty(navigator,'webdriver',"
            "{get:()=>undefined});")
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.set_default_timeout(30000)

        def read_csrf():
            for c in ctx.cookies():
                if c['name'] == 'hatch_native_auth_csrf':
                    return c['value'].split('.')[0]
            return ''

        def do(method, path, body=None):
            csrf = read_csrf()          # ★ 每次重读
            h = {'X-Hatch-Caa-Reg-Entry-Point': 'login_home'}
            if csrf:
                h['X-Hatch-CSRF-Token'] = csrf
            payload = None if body is None else json.dumps(body)
            try:
                r = page.evaluate(JS_FETCH, [path, method, payload, h])
            except Exception as e:
                r = {'status': -1, 'text': f'EVAL:{type(e).__name__}'}
            return r.get('status'), r.get('text') or ''

        # ---- ① 开页 ----
        page.goto('https://muse.ai/', timeout=90000,
                  wait_until='domcontentloaded')
        page.wait_for_timeout(4000)
        log(f'  [1] 开页: {page.url[:70]}')

        # ---- ② 4 步注册 ----
        s, t = do('POST', '/api/auth/native/restart', {})
        log(f'  [2] restart [{s}]')
        if s not in (200, 201):
            res['stage'] = f'restart_{s}'
            return res

        # ★ 快照必须在 send-otp 之前拍，否则邮件先到就会被当成"旧邮件"跳过
        sn = mail.snapshot(addr)
        s, t = do('POST', '/api/auth/native/send-otp',
                  {'contact_point': addr, 'region': REGION})
        log(f'  [3] send-otp [{s}]   （基线快照 {len(sn)} 封）')
        if s not in (200, 201):
            res['stage'] = f'send_otp_{s}'
            return res

        code, meta = mail.wait_code(addr, max_wait=200, before_ids=sn)
        log(f'  [4] 收到码 {code}')
        if not code:
            res['stage'] = 'otp_timeout'
            return res

        s, t = do('POST', '/api/auth/native/confirm-otp',
                  {'otp_code': code, 'remember_device': True,
                   'supports_muse_link_transparency': True,
                   'security_key_related_origins': True})
        j = {}
        try:
            j = json.loads(t)
        except Exception:
            pass
        ctos = (j.get('tos') or {}).get('content_version')
        res['tos'] = ctos or ''
        log(f'  [5] confirm [{s}] state={j.get("registration_state")} '
            f'tos={ctos}')
        if j.get('registration_state') != 'completion_required':
            res['stage'] = f'confirm_state_{j.get("registration_state")}'
            return res

        s, t = do('POST', '/api/auth/native/register-completion',
                  {'date_of_birth': '1994-06-18',
                   'first_name': 'Chi Hang', 'last_name': 'Wong',
                   'tos_content_version': ctos,
                   'remember_device': True})
        log(f'  [6] register [{s}]')
        if s != 200:
            res['stage'] = f'register_{s}'
            return res

        # ---- ③ ccv 确认 ----
        time.sleep(2)
        s, t = do('GET', '/api/hatch/ccv-status')
        log(f'  [7] ccv-status [{s}] {(t or "")[:60]}')
        try:
            res['ccv'] = json.loads(t).get('ccv_status', '')
        except Exception:
            res['ccv'] = f'http{s}'
        if res['ccv'] != 'not_required':
            res['stage'] = 'ccv_not_pass'
            return res

        # ---- ④ accept-tos ----
        log('  [8] 走 /access → accept-tos')
        page.goto('https://muse.ai/access', timeout=90000,
                  wait_until='domcontentloaded')
        page.wait_for_timeout(9000)
        st1 = read_state(page)
        log(f'      {st1}')

        if st1.get('isTosAccepted') != 'true':
            want = find_buttons(page, ('continue', '继续', '繼續',
                                       '同意', 'agree', 'accept', '接受'))
            if want:
                log(f'      点 "{want[0]["txt"]}"')
                page.mouse.click(want[0]['x'], want[0]['y'])
                page.wait_for_timeout(9000)
                st1 = read_state(page)
                log(f'      → {st1}')
            else:
                log('      没找到接受按钮')

        # ---- ⑤ 触发 vm/wake ----
        log('  [9] 重载触发 vm/wake')
        page.goto('https://muse.ai/', timeout=90000,
                  wait_until='domcontentloaded')
        page.wait_for_timeout(15000)
        st2 = read_state(page)
        res['waitlist'] = st2.get('waitlistStatus', '')
        res['vm'] = st2.get('hasProvisionedVm', '')
        log(f'      {st2}')

        # 若还没 admitted，再试一次重载
        if st2.get('waitlistStatus') != 'admitted':
            page.reload(wait_until='domcontentloaded')
            page.wait_for_timeout(15000)
            st2 = read_state(page)
            res['waitlist'] = st2.get('waitlistStatus', '')
            res['vm'] = st2.get('hasProvisionedVm', '')
            log(f'      重载后 {st2}')

        ok = (st2.get('ccvStatus') == 'not_required'
              and st2.get('waitlistStatus') == 'admitted'
              and st2.get('hasProvisionedVm') == 'true')
        res['ok'] = ok
        res['stage'] = 'success' if ok else 'not_fully_activated'

        log('')
        log(f'  结果: ccv={st2.get("ccvStatus")} '
            f'waitlist={st2.get("waitlistStatus")} '
            f'vm={st2.get("hasProvisionedVm")}')
        log(f'  {"★★★ 完全可用 ★★★" if ok else "⚠ 未完全激活"}')

    except Exception as e:
        res['stage'] = f'error:{type(e).__name__}'
        log(f'  异常 {type(e).__name__}: {str(e)[:120]}')
    finally:
        try:
            if ctx:
                ctx.close()
        except Exception:
            pass
        try:
            pw.stop()
        except Exception:
            pass
    return res


def save(results):
    old = []
    if os.path.exists(RESULT_FILE):
        try:
            old = json.load(open(RESULT_FILE, encoding='utf-8'))
        except Exception:
            old = []
    old.extend(results)
    with open(RESULT_FILE, 'w', encoding='utf-8') as f:
        json.dump(old, f, ensure_ascii=False, indent=2)
    return len(old)


def recheck(profile_name):
    """只复查某个已有 profile 的状态"""
    profile = os.path.join(PROFILES, profile_name)
    if not os.path.isdir(profile):
        log(f'profile 不存在: {profile}')
        return
    pw = sync_playwright().start()
    ctx = pw.chromium.launch_persistent_context(
        profile, channel='chrome', headless=False,
        proxy=pw_proxy(proxy_for('hk', sid=new_sid(), ttl=1200)),
        user_agent=UA, viewport={'width': 1366, 'height': 900},
        locale=LOC, timezone_id=TZ,
        args=['--start-maximized', f'--lang={LOC}'])
    ctx.add_init_script(
        "Object.defineProperty(navigator,'webdriver',{get:()=>undefined});")
    page = ctx.pages[0] if ctx.pages else ctx.new_page()
    page.goto('https://muse.ai/', timeout=90000,
              wait_until='domcontentloaded')
    page.wait_for_timeout(12000)
    log(json.dumps(read_state(page), ensure_ascii=False, indent=2))
    log(f'URL = {page.url}')
    log('浏览器保持打开')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--count', type=int, default=1)
    ap.add_argument('--headless', action='store_true')
    ap.add_argument('--recheck', default='')
    ap.add_argument('--keep-profile', action='store_true')
    args = ap.parse_args()

    os.makedirs(PROFILES, exist_ok=True)

    if args.recheck:
        recheck(args.recheck)
        return

    all_res = []
    for i in range(1, args.count + 1):
        r = register_one(i, args.count, headless=args.headless)
        all_res.append(r)
        total = save([r])
        log(f'  已写入 {RESULT_FILE}（累计 {total} 条）')
        if args.count > 1 and i < args.count:
            wait = 30
            log(f'\n  等 {wait}s 再跑下一个…\n')
            time.sleep(wait)

    log('\n' + '=' * 100)
    log('汇总')
    log('=' * 100)
    log(f'  {"#":<3}{"邮箱":<32}{"ccv":<14}{"waitlist":<12}{"vm":<7}结果')
    for r in all_res:
        mark = '★' if r['ok'] else ' '
        log(f' {mark}{r["idx"]:<3}{r["email"]:<32}{r["ccv"]:<14}'
            f'{r["waitlist"]:<12}{r["vm"]:<7}'
            f'{"可用" if r["ok"] else r["stage"]}')
    ok = sum(1 for r in all_res if r['ok'])
    log(f'\n  可用: {ok}/{len(all_res)}')

    if not args.keep_profile:
        log('\n  提示：profile 已保留在 artifacts/profiles/，'
            '可用 --recheck 复查或手动删除')


if __name__ == '__main__':
    main()
