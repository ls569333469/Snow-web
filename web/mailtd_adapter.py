"""mail.td 邮箱客户端（依据官方 API 文档 https://mail.td/api 实现）。

文档要点：
  1. {account_id} 可传 UUID **或完整邮箱地址** —— 直接用地址，省一次查询
  2. 消息详情字段：id / sender / from / subject / address / text_body / html_body
     / size / is_read / attachments / created_at
     ⚠️ Meta 邮件 text_body 常为空，验证码只在 html_body 里
  3. 消息列表分页 30 条/页，最新在前
  4. 频率限制：建箱 1 次/秒；其他接口 10 次/秒；429 要退避
  5. Webhook 签名：HMAC-SHA256(secret, timestamp + "." + raw_body)，
     头是 X-Webhook-Signature: sha256=<hex>，另有 X-Webhook-Timestamp
  6. 邮件过期返回 410

取码策略（实测）：html_body 里除真实验证码外还有无关 6 位数字，
因此必须先用「Confirmation code」这类上下文锚定的正则，最后才用裸 6 位数兜底。
"""
import json
import os
import random
import re
import string
import time

import requests
import urllib3
from playwright.sync_api import sync_playwright

urllib3.disable_warnings()

BASE = 'https://api.mail.td'
ACCT_STORE = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'mailtd_accounts.jsonl')

# ── 官方限频（https://mail.td/api 「Rate limits」）──
#   建箱：1 次/秒
#   其他路由：10 次/秒
# 取略保守的值，留出安全余量
MIN_INTERVAL_CREATE = 1.10      # 秒
MIN_INTERVAL_OTHER = 0.12       # 秒（约 8 次/秒）
MAX_RETRY = 4                   # 429 / 503 最大重试次数

# 验证码提取：按可靠性从高到低
CODE_PATTERNS = [
    r'[Cc]onfirmation\s+code\D{0,12}(\d{6})',
    r'[Vv]erification\s+code\D{0,12}(\d{6})',
    r'[Uu]se\s+code\D{0,12}(\d{6})',
    r'[Ss]ecurity\s+code\D{0,12}(\d{6})',
    r'[Cc]ode[:\s]{0,3}(\d{6})\b',
]


class MailTdError(Exception):
    """mail.td 明确错误（带 http 状态与 error code）。"""

    def __init__(self, status, code, message=''):
        self.status = status
        self.code = code
        super().__init__(f'[{status}] {code} {message}'.strip())


def extract_code(blob):
    """从邮件正文提取 6 位验证码。先上下文锚定，再裸数字兜底。"""
    if not blob:
        return None
    for pat in CODE_PATTERNS:
        m = re.search(pat, blob)
        if m:
            return m.group(1)
    # 兜底：去掉标签与样式后再找（减少 CSS/尺寸数字干扰）
    plain = re.sub(r'<(script|style)[\s\S]*?</\1>', ' ', blob, flags=re.I)
    plain = re.sub(r'<[^>]+>', ' ', plain)
    m = re.search(r'\b(\d{6})\b', plain)
    return m.group(1) if m else None


class MailTdAdapter:
    """mail.td 邮箱客户端 + Playwright 浏览器（供 HarFlow 共用）。"""

    def __init__(self, api_token, domain=None, password=None,
                 headless=True, proxy=None):
        self.api_token = api_token
        self.domain = domain or os.environ.get('MAILTD_DOMAIN') or 'nqmo.com'
        self.password = password or os.environ.get('MAILTD_PASSWORD') or ''
        if not self.password:
            raise RuntimeError('缺少 MAILTD_PASSWORD（不再提供内置默认密码）')
        self.headless = headless
        self.proxy = proxy
        self.browser = None
        self.pw = None
        self._accounts = {}
        self._tokens = {}
        self._last_call = {}      # 限流台账：{'create': ts, 'other': ts}
        self._load_accounts()

    # ── 本地邮箱表 ──
    def _load_accounts(self):
        if not os.path.exists(ACCT_STORE):
            return
        try:
            for line in open(ACCT_STORE, encoding='utf-8'):
                line = line.strip()
                if not line:
                    continue
                try:
                    r = json.loads(line)
                except Exception:
                    continue
                a = r.get('address')
                if a and r.get('id'):
                    self._accounts[a] = r['id']
                    if r.get('token'):
                        self._tokens[a] = r['token']
        except Exception:
            pass

    def _save_account(self, address, acc_id, token):
        try:
            rec = {'address': address, 'id': acc_id, 'password': self.password,
                   'token': token, 'domain': address.split('@')[-1],
                   'created_at': time.strftime('%Y-%m-%dT%H:%M:%S')}
            with open(ACCT_STORE, 'a', encoding='utf-8') as f:
                f.write(json.dumps(rec, ensure_ascii=False) + '\n')
        except Exception:
            pass

    # ── 浏览器 ──
    def _pw_proxy(self):
        if not self.proxy:
            return None
        from urllib.parse import urlparse, unquote
        u = urlparse(self.proxy)
        cfg = {'server': f'http://{u.hostname}:{u.port or 80}'}
        if u.username:
            cfg['username'] = unquote(u.username)
        if u.password:
            cfg['password'] = unquote(u.password)
        return cfg

    def __enter__(self):
        self.pw = sync_playwright().start()
        kwargs = dict(channel='chrome', headless=self.headless,
                      args=['--disable-blink-features=AutomationControlled',
                            '--ignore-certificate-errors'])
        p = self._pw_proxy()
        if p:
            kwargs['proxy'] = p
        self.browser = self.pw.chromium.launch(**kwargs)
        return self

    def __exit__(self, *a):
        try:
            if self.browser:
                self.browser.close()
        except Exception:
            pass
        try:
            if self.pw:
                self.pw.stop()
        except Exception:
            pass

    # ── HTTP（全局限流 + 全错误码处理）──
    def _h(self, token=None):
        return {'Authorization': f'Bearer {token or self.api_token}',
                'Content-Type': 'application/json',
                'Accept': 'application/json'}

    def _throttle(self, kind='other'):
        """保证不超过官方限频：建箱 1/s，其他 10/s。"""
        now = time.monotonic()
        gap = MIN_INTERVAL_CREATE if kind == 'create' else MIN_INTERVAL_OTHER
        last = self._last_call.get(kind, 0.0)
        wait = gap - (now - last)
        if wait > 0:
            time.sleep(wait)
        self._last_call[kind] = time.monotonic()

    def _request(self, method, path, kind='other', params=None, json_body=None):
        """统一请求入口。

        错误码（官方文档）：
          400 参数错误 | 401 token 无效 | 403 套餐/归属/PoW
          404 不存在 | 409 地址冲突 | 410 邮件过期
          429 限频     | 503 依赖抖动
        429 / 503 自动退避重试；其余抛 MailTdError 或返回 None。
        """
        url = BASE + path
        last_err = None
        for i in range(MAX_RETRY):
            self._throttle(kind)
            try:
                if method == 'GET':
                    r = requests.get(url, headers=self._h(), params=params,
                                     timeout=40, verify=False)
                elif method == 'POST':
                    r = requests.post(url, headers=self._h(), json=json_body,
                                      timeout=40, verify=False)
                elif method == 'DELETE':
                    r = requests.delete(url, headers=self._h(), timeout=40, verify=False)
                else:
                    raise ValueError(f'unsupported method {method}')
            except Exception as e:
                last_err = e
                time.sleep(min(2.0 * (i + 1), 8.0))
                continue

            st = r.status_code
            if st in (200, 201, 204):
                return r
            if st in (429, 503):
                # 优先按服务端 Retry-After 退避
                ra = r.headers.get('Retry-After')
                delay = None
                if ra:
                    try:
                        delay = float(ra)
                    except Exception:
                        delay = None
                if delay is None:
                    delay = min(1.5 * (2 ** i), 12.0)
                time.sleep(delay)
                last_err = MailTdError(st, 'rate_or_unavailable')
                continue
            if st == 401:
                raise MailTdError(401, 'invalid_or_expired_token',
                                  '检查 .env 的 MAILTD_API_TOKEN')
            if st == 403:
                raise MailTdError(403, 'plan_or_ownership',
                                  r.text[:120])
            if st == 404:
                return None            # 不存在：由调用方决定
            if st == 409:
                raise MailTdError(409, 'conflict', r.text[:120])
            if st == 410:
                return None            # 邮件过期
            if st == 400:
                raise MailTdError(400, 'invalid_input', r.text[:120])
            # 其他未列出的状态
            last_err = MailTdError(st, 'unexpected', r.text[:120])
            time.sleep(1.5)
        if isinstance(last_err, MailTdError):
            raise last_err
        return None

    def _get(self, path, params=None, retries=3):
        """兼容旧签名。"""
        return self._request('GET', path, 'other', params=params)

    # ── 建箱（限频 1 次/秒，由 _request 统一节流）──
    def create(self, local_part=None, platform_code=None, domain=None):
        dom = domain or self.domain
        lp = local_part or ''.join(random.choices(string.ascii_lowercase + string.digits, k=12))
        addr = f'{lp}@{dom}'
        try:
            r = self._request('POST', '/api/accounts', 'create',
                              json_body={'address': addr, 'password': self.password})
        except MailTdError as e:
            return e.status, None, str(e)
        if r is None:
            return -1, None, 'create returned None'
        try:
            j = r.json()
        except Exception:
            return r.status_code, None, r.text
        self._accounts[j.get('address') or addr] = j.get('id')
        self._tokens[j.get('address') or addr] = j.get('token')
        self._save_account(j.get('address') or addr, j.get('id'), j.get('token'))
        return r.status_code, j.get('address') or addr, r.text

    # ── 消息列表（直接用地址当 account_id）──
    def list_messages(self, address, page=1):
        """返回 (status, [MessageSummary])。地址可直接当 account_id。"""
        try:
            r = self._request('GET', f'/api/accounts/{address}/messages',
                              params={'page': str(page)})
        except MailTdError as e:
            return e.status, []
        if r is None:
            return 404, []
        try:
            return r.status_code, (r.json().get('messages') or [])
        except Exception:
            return -2, []

    def messages(self, address, seen=False, limit=20):
        """兼容旧接口：返回 (status, json_text) 形如 {data:{messages:[...]}}。"""
        st, msgs = self.list_messages(address)
        return st, json.dumps({'data': {'messages': msgs[:limit]}}, ensure_ascii=False)

    # ── 消息详情 ──
    def message_detail(self, address, mid):
        try:
            r = self._request('GET', f'/api/accounts/{address}/messages/{mid}')
        except MailTdError:
            return None
        if r is None:
            return None
        try:
            return r.json()
        except Exception:
            return None

    # ── 快照（必须在 send-otp 之前调用）──
    def snapshot(self, address):
        st, msgs = self.list_messages(address)
        return {m['id'] for m in msgs if m.get('id')}

    # ── 等验证码 ──
    def wait_code(self, address, max_wait=200, before_ids=None):
        """返回 (code, extra)。

        before_ids 必须是 send-otp 之前拍的快照；传 None 时在进入时快照（有竞态风险）。
        """
        seen = set(before_ids) if before_ids is not None else self.snapshot(address)
        t0 = time.time()
        while time.time() - t0 < max_wait:
            st, msgs = self.list_messages(address)
            if st == 200:
                # 最新在前；优先取未见过的最新几封
                for m in msgs:
                    mid = m.get('id')
                    if not mid or mid in seen:
                        continue
                    seen.add(mid)
                    # 标题里若有码直接用
                    code = extract_code(m.get('subject') or '')
                    if code:
                        return code, (m.get('subject') or '')[:120]
                    d = self.message_detail(address, mid)
                    if not d:
                        continue
                    blob = ' '.join(str(d.get(k) or '') for k in
                                    ('subject', 'text_body', 'html_body'))
                    code = extract_code(blob)
                    if code:
                        return code, (d.get('subject') or '')[:120]
            time.sleep(2.5)      # 官方限频 10 次/秒，2.5 秒轮询安全
        return None, None


def make_mailtd(headless=True, proxy=None, domain=None):
    """从环境变量构造适配器（回退到项目 config_store）。"""
    import sys
    tok = os.environ.get('MAILTD_API_TOKEN') or ''
    dom = domain or os.environ.get('MAILTD_DOMAIN') or 'nqmo.com'
    pwd = os.environ.get('MAILTD_PASSWORD') or ''
    if not pwd:
        raise RuntimeError('缺少 MAILTD_PASSWORD（不再提供内置默认密码）')
    if not tok:
        try:
            sys.path.insert(0, r'D:\Axiangmu\Snow Auto Register')
            from core.config_store import config_store
            tok = config_store.get_all().get('mailtd_api_token') or ''
        except Exception:
            pass
    if not tok:
        raise RuntimeError('缺少 MAILTD_API_TOKEN')
    return MailTdAdapter(tok, domain=dom, password=pwd, headless=headless, proxy=proxy)
