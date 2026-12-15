"""会话：一个账号 = 一个独立 profile + 一个独立出口 IP。

所有请求都通过 page.evaluate(fetch) 发出 —— 走 Chrome 真实 TLS/HTTP2 栈。
用 ctx.request 或裸 HTTP 客户端会被识别（ja4 不同、HTTP2 指纹为空）。
"""
import json
import os
import re
import time
import uuid

from .config import (ART, PROFILES, LOC, TZ, UA, log, ensure_dirs,
                     region_meta)
from .mail import Mailbox
from .proxy import new_proxy, pw_proxy

JS = """
async ([path, method, body, extra]) => {
    const headers = Object.assign({}, extra || {});
    const opt = { method, headers, credentials: 'include', mode: 'same-origin' };
    if (body !== null && body !== undefined) {
        headers['Content-Type'] = 'application/json';
        opt.body = JSON.stringify(body);
    }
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

STATE_KEYS = ('ccvStatus', 'waitlistStatus', 'hasProvisionedVm',
              'isTosAccepted', 'inviteCodeEntryAvailable')


class Sess:
    """一个账号的浏览器会话。

    用法：
        s = Sess(pw, tag='acct1')
        s.open()                        # 起 profile + 代理，打开首页
        ...                             # 调 do() / 各阶段函数
        s.close()
    """

    def __init__(self, pw, tag='acct', headless=True, profile=None,
                 proxy=None, region='hk', ttl=2400):
        cc, self.loc, self.tz = region_meta(region)
        self.region = (region or 'hk').lower()
        self.region_code = cc
        self.pw = pw
        self.tag = tag
        self.headless = headless
        self.mail = Mailbox()
        self.profile = profile or os.path.join(
            PROFILES, f'{tag}_{time.strftime("%Y%m%d_%H%M%S")}')
        self.email = ''
        if self.region == 'direct':
            # 直连：不挂代理，用本机出口 IP。仅用于诊断「是不是代理 IP 的问题」
            # 已按用户要求禁用直连：所有流量必须经 Shifter 代理。
            # 直连会走本机网络（含 TUN/VPN），出口不可控、也无法复现。
            raise RuntimeError(
                'direct 模式已禁用：所有请求必须经 Shifter 代理。\n'
                '请用 --region hk / us / jp 等真实代理地区。')
        elif proxy:
            # 外部传入代理：sid 未知，出口 IP 待查（open() 时查真实值）
            self.proxy, self.sid, self.ip = proxy, '', None
        else:
            self.proxy, self.sid, self.ip = new_proxy(self.region, ttl)
        self.ctx = None
        self.page = None
        # 会话级请求追踪 id，官方前端每个请求都带
        self.waterfall = str(uuid.uuid4())

    # ── 生命周期 ──
    def open(self, goto=True, tries=3):
        ensure_dirs()
        os.makedirs(self.profile, exist_ok=True)
        last = None
        for i in range(tries):
            try:
                kw = {}
                launch_args = [
                    '--disable-blink-features=AutomationControlled',
                    f'--lang={self.loc}']
                if self.proxy:
                    kw['proxy'] = pw_proxy(self.proxy)
                else:
                    # 未指定代理时必须显式关掉代理，否则 Chrome 会继承本机
                    # 系统代理（如 127.0.0.1:7900），出口就不是本机了
                    launch_args.append('--no-proxy-server')
                self.ctx = self.pw.chromium.launch_persistent_context(
                    self.profile, channel='chrome', headless=self.headless,
                    user_agent=UA, **kw,
                    viewport={'width': 1366, 'height': 900},
                    locale=self.loc, timezone_id=self.tz,
                    args=launch_args)
                break
            except Exception as e:
                last = e
                log(f'    浏览器启动失败 {type(e).__name__}，'
                    f'重试 {i + 1}/{tries}')
                time.sleep(3 + i * 2)
        if self.ctx is None:
            raise last or RuntimeError('浏览器启动失败')
        self.ctx.add_init_script(
            "Object.defineProperty(navigator,'webdriver',{get:()=>undefined});")
        self.page = (self.ctx.pages[0] if self.ctx.pages
                     else self.ctx.new_page())
        self.page.set_default_timeout(45000)
        if goto:
            self.goto_home()
        if self.ip in (None, '?', ''):
            try:
                from .proxy import ip_check
                real = ip_check(self.proxy)
                if real:
                    self.ip = real
            except Exception:
                pass
        log(f'    profile = {os.path.basename(self.profile)}')
        log(f'    出口 IP = {self.ip or "未查到"}')
        return self

    def goto_home(self, tries=3):
        """打开首页。代理偶发慢，重试几次。"""
        for i in range(tries):
            try:
                self.page.goto('https://muse.ai/', timeout=90000,
                               wait_until='domcontentloaded')
                self.page.wait_for_timeout(4000)
                return True
            except Exception as e:
                log(f'    开页失败 {type(e).__name__}，重试 {i + 1}/{tries}')
                self.page.wait_for_timeout(3000)
        return False

    def close(self):
        try:
            if self.ctx:
                self.ctx.close()
        except Exception:
            pass

    # ── cookie / CSRF ──
    def csrf(self):
        """每次请求前都要重读：服务端会轮换，register 后还会删掉。"""
        try:
            for c in self.ctx.cookies():
                if c['name'] == 'hatch_native_auth_csrf':
                    return (c['value'] or '').split('.')[0]
        except Exception:
            pass
        return ''

    def cookies(self):
        try:
            return {c['name']: c['value'] for c in self.ctx.cookies()}
        except Exception:
            return {}

    def has_session(self):
        return 'hatch_sess' in self.cookies()

    # ── 请求 ──
    def do(self, method, path, body=None, entry='login_home'):
        h = {'X-Hatch-Caa-Reg-Entry-Point': entry,
             'X-Hatch-Waterfall-Id': self.waterfall}
        csrf = self.csrf()
        if csrf:
            h['X-Hatch-CSRF-Token'] = csrf
        try:
            r = self.page.evaluate(JS, [path, method, body, h])
        except Exception as e:
            return -1, f'EVAL:{type(e).__name__}'
        return r.get('status'), r.get('text') or ''

    def json_do(self, method, path, body=None, entry='login_home'):
        st, t = self.do(method, path, body, entry)
        try:
            return st, json.loads(t)
        except Exception:
            return st, {}

    # ── 页面状态 ──
    def state(self):
        out = {}
        try:
            html = self.page.content()
            for k in STATE_KEYS:
                m = re.search(
                    re.escape(k) + r'\\?\"?\s*:\s*\\?\"?([\w]+|null)', html)
                if m:
                    out[k] = m.group(1)
        except Exception:
            pass
        return out

    def usable(self, st=None):
        """三个条件全部达成才算可用账号。"""
        st = st if st is not None else self.state()
        return (st.get('ccvStatus') == 'not_required'
                and st.get('waitlistStatus') == 'admitted'
                and st.get('hasProvisionedVm') == 'true')

    def buttons(self):
        try:
            return self.page.evaluate(BTN_JS)
        except Exception:
            return []

    def click_text(self, pattern):
        """点第一个文本匹配的按钮，返回点到的文本或空串。"""
        for b in self.buttons():
            if re.search(pattern, b['txt'], re.I):
                self.page.mouse.click(b['x'], b['y'])
                return b['txt']
        return ''

    def url_path(self):
        try:
            return self.page.url.replace('https://muse.ai', '')
        except Exception:
            return ''
