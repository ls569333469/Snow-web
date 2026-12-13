"""并行注册（async 版）：一个浏览器进程 + N 个隔离 context 并发。

为什么用 async：
  Playwright 的 sync API 绑定线程，跨线程会报
  "greenlet.error: Cannot switch to a different thread"
  所以并发必须用 async_playwright + asyncio.gather。

用法：python test_parallel_async.py [并发数]
"""
import asyncio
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
from region_batch_har import proxy_for, new_sid, pw_proxy, ip_via  # noqa: E402
from mailtd_adapter import make_mailtd  # noqa: E402
from playwright.async_api import async_playwright  # noqa: E402

N = int(sys.argv[1]) if len(sys.argv) > 1 else 3
LOC, TZ = 'zh-HK', 'Asia/Hong_Kong'
UA = ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
      '(KHTML, like Gecko) Chrome/158.0.0.0 Safari/537.36')

JS = """
async ([path, method, body, extra]) => {
    const headers = Object.assign({
        'Content-Type': 'application/json', 'Accept': '*/*',
        'Accept-Language': navigator.languages.join(','),
    }, extra || {});
    const opt = { method, headers, credentials: 'include',
                  mode: 'same-origin', cache: 'no-store' };
    if (body !== null && body !== undefined) opt.body = body;
    try {
        const r = await fetch(path, opt);
        return {status: r.status, text: await r.text()};
    } catch (e) { return {status: -1, text: 'ERR:' + String(e)}; }
}
"""

BTN_JS = """() => [...document.querySelectorAll(
  'button,div[role=button],[role=button]')]
  .map(e => {const r = e.getBoundingClientRect();
             return {x: Math.round(r.x+r.width/2),
                     y: Math.round(r.y+r.height/2),
                     txt: (e.innerText||'').trim()};})
  .filter(o => o.txt)"""


def log(m):
    print(m, flush=True)


async def state_of(page):
    out = {}
    try:
        html = await page.content()
        for k in ('ccvStatus', 'waitlistStatus', 'hasProvisionedVm',
                  'isTosAccepted'):
            m = re.search(re.escape(k) + r'\\?\"?\s*:\s*\\?\"?([\w]+|null)',
                          html)
            if m:
                out[k] = m.group(1)
    except Exception:
        pass
    return out


async def run_one(idx, browser, _shared):
    t0 = time.time()
    tag = f'[{idx}]'
    res = {'idx': idx, 'ok': False, 'stage': '', 'email': '', 'ip': '',
           'ccv': '', 'waitlist': '', 'vm': '', 'sec': 0}

    mail = make_mailtd()          # ★ 每个任务独立实例，避免并发竞态
    sid = new_sid()
    proxy = proxy_for('hk', sid=sid, ttl=1800)
    try:
        res['ip'] = await asyncio.wait_for(
            asyncio.to_thread(ip_via, proxy), timeout=25)
    except Exception:
        res['ip'] = '?' 

    st, addr, _ = await asyncio.to_thread(mail.create)
    if not addr:
        st, addr, _ = await asyncio.to_thread(mail.create)
    if not addr:
        res['stage'] = 'mail_fail'
        return res
    res['email'] = addr
    log(f'{tag} 邮箱={addr}  出口={res["ip"]}')

    ctx = None
    try:
        ctx = await browser.new_context(
            proxy=pw_proxy(proxy), user_agent=UA,
            viewport={'width': 1366, 'height': 900},
            locale=LOC, timezone_id=TZ)
        await ctx.add_init_script(
            "Object.defineProperty(navigator,'webdriver',{get:()=>undefined});")
        page = await ctx.new_page()
        page.set_default_timeout(30000)

        await page.goto('https://muse.ai/', timeout=90000,
                        wait_until='domcontentloaded')
        await page.wait_for_timeout(2500)

        async def do(method, path, body=None):
            csrf = ''
            for c in await ctx.cookies():
                if c['name'] == 'hatch_native_auth_csrf':
                    csrf = c['value'].split('.')[0]
            h = {'X-Hatch-Caa-Reg-Entry-Point': 'login_home'}
            if csrf:
                h['X-Hatch-CSRF-Token'] = csrf
            payload = None if body is None else json.dumps(body)
            try:
                r = await page.evaluate(JS, [path, method, payload, h])
            except Exception as e:
                return -1, f'EVAL:{type(e).__name__}'
            return r.get('status'), r.get('text') or ''

        s, _ = await do('POST', '/api/auth/native/restart', {})
        if s not in (200, 201):
            res['stage'] = f'restart_{s}'
            return res

        sn = await asyncio.to_thread(mail.snapshot, addr)
        s, _ = await do('POST', '/api/auth/native/send-otp',
                        {'contact_point': addr, 'region': 'HK'})
        log(f'{tag} send-otp [{s}]')
        if s not in (200, 201):
            res['stage'] = f'send_{s}'
            return res

        code, _ = await asyncio.to_thread(mail.wait_code, addr, 180, sn)
        if not code:
            res['stage'] = 'otp_timeout'
            return res
        log(f'{tag} 收到码 {code}')

        async def confirm(c):
            return await do('POST', '/api/auth/native/confirm-otp',
                            {'otp_code': c, 'remember_device': True,
                             'supports_muse_link_transparency': True,
                             'security_key_related_origins': True})

        s, t = await confirm(code)
        j = {}
        try:
            j = json.loads(t)
        except Exception:
            pass
        if j.get('registration_state') != 'completion_required':
            # ★ 失败则重发一次验证码再试（覆盖偶发的码失效/竞态）
            log(f'{tag} confirm 失败 [{s}]，重发验证码重试')
            sn2 = await asyncio.to_thread(mail.snapshot, addr)
            s2, _ = await do('POST', '/api/auth/native/send-otp',
                             {'contact_point': addr, 'region': 'HK'})
            if s2 in (200, 201):
                c2, _ = await asyncio.to_thread(mail.wait_code, addr, 150, sn2)
                if c2:
                    log(f'{tag} 新码 {c2}')
                    s, t = await confirm(c2)
                    try:
                        j = json.loads(t)
                    except Exception:
                        j = {}
        ctos = (j.get('tos') or {}).get('content_version')
        if j.get('registration_state') != 'completion_required':
            res['stage'] = f'confirm_{j.get("registration_state")}'
            log(f'{tag} confirm 原文 [{s}] {t[:220]}')
            return res

        s, _ = await do('POST', '/api/auth/native/register-completion',
                        {'date_of_birth': '1994-06-18',
                         'first_name': 'Chi Hang', 'last_name': 'Wong',
                         'tos_content_version': ctos,
                         'remember_device': True})
        log(f'{tag} register [{s}]')
        if s != 200:
            res['stage'] = f'register_{s}'
            return res

        await asyncio.sleep(1.5)
        s, t = await do('GET', '/api/hatch/ccv-status')
        try:
            res['ccv'] = json.loads(t).get('ccv_status', '')
        except Exception:
            res['ccv'] = f'http{s}'

        # 落地：accept-tos
        await page.goto('https://muse.ai/access', timeout=90000,
                        wait_until='domcontentloaded')
        await page.wait_for_timeout(7000)
        st1 = await state_of(page)
        if st1.get('isTosAccepted') != 'true':
            try:
                bs = await page.evaluate(BTN_JS)
                want = [b for b in bs if re.search(
                    r'繼續|继续|continue|accept|agree', b['txt'], re.I)]
                if want:
                    await page.mouse.click(want[0]['x'], want[0]['y'])
                    await page.wait_for_timeout(7000)
            except Exception:
                pass

        # 触发 vm/wake
        await page.goto('https://muse.ai/', timeout=90000,
                        wait_until='domcontentloaded')
        await page.wait_for_timeout(13000)
        st2 = await state_of(page)
        res['waitlist'] = st2.get('waitlistStatus', '')
        res['vm'] = st2.get('hasProvisionedVm', '')
        res['ok'] = (st2.get('ccvStatus') == 'not_required'
                     and st2.get('waitlistStatus') == 'admitted'
                     and st2.get('hasProvisionedVm') == 'true')
        res['stage'] = 'success' if res['ok'] else 'not_activated'
        log(f'{tag} 结果 ccv={st2.get("ccvStatus")} '
            f'waitlist={st2.get("waitlistStatus")} '
            f'vm={st2.get("hasProvisionedVm")}')

    except Exception as e:
        res['stage'] = f'err:{type(e).__name__}'
        log(f'{tag} 异常 {type(e).__name__}: {str(e)[:90]}')
    finally:
        try:
            if ctx:
                await ctx.close()
        except Exception:
            pass
        res['sec'] = round(time.time() - t0, 1)
    return res


async def main():
    log('=' * 96)
    log(f'并行注册  并发 {N} 路（async，单浏览器 + N context）')
    log('=' * 96)

    mail = make_mailtd()
    t_all = time.time()

    async with async_playwright() as pw:
        br = await pw.chromium.launch(
            channel='chrome', headless=True,
            args=['--disable-blink-features=AutomationControlled'])
        log('  浏览器已启动')

        results = await asyncio.gather(
            *[run_one(i + 1, br, mail) for i in range(N)],
            return_exceptions=False)

        try:
            await br.close()
        except Exception:
            pass

    total = round(time.time() - t_all, 1)

    log('\n' + '=' * 96)
    log('汇总')
    log('=' * 96)
    log(f'  {"#":<3}{"邮箱":<22}{"出口IP":<18}{"ccv":<14}'
        f'{"waitlist":<11}{"vm":<7}{"耗时":<7}结果')
    for r in sorted(results, key=lambda x: x.get('idx', 0)):
        mark = '★' if r.get('ok') else ' '
        log(f' {mark}{r.get("idx", 0):<3}{r.get("email", "")[:21]:<22}'
            f'{r.get("ip", "")[:17]:<18}{r.get("ccv", ""):<14}'
            f'{r.get("waitlist", ""):<11}{r.get("vm", ""):<7}'
            f'{r.get("sec", 0):<7}'
            f'{"可用" if r.get("ok") else r.get("stage", "")}')

    ok = sum(1 for r in results if r.get('ok'))
    log(f'\n  可用 {ok}/{len(results)}   总耗时 {total}s')
    if total > 0:
        log(f'  吞吐 ≈ {round(ok / total * 60, 1)} 个/分钟'
            f'   （推算 {round(ok / total * 3600)} 个/小时）')
    ips = {r.get('ip') for r in results if r.get('ip')}
    log(f'  出口 IP 去重 {len(ips)}/{len(results)}'
        f'  {"  ✅ 隔离正常" if len(ips) == len(results) else "  ⚠ 有重复"}')

    with open(os.path.join(os.path.dirname(WEB), 'artifacts',
                           'parallel_async.json'), 'w',
              encoding='utf-8') as f:
        json.dump({'n': N, 'total_sec': total, 'ok': ok,
                   'results': results}, f, ensure_ascii=False, indent=2)


if __name__ == '__main__':
    asyncio.run(main())
