#!/usr/bin/env python3
"""全自动：mail.td 邮箱 -> muse.ai 注册 -> 取码 -> confirm -> register.

    python run_full.py                        # 用 .env
    python run_full.py --create 1             # 建号
    python run_full.py --domain end.tw  # 指定邮箱域名
    python run_full.py --entry ntp_landing    # 换注册入口标记
"""
import argparse, base64, json, os, random, re, string, sys, time, uuid
import http.cookiejar, urllib.request, urllib.error

try:
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
except Exception:
    pass

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import envload

try:
    from curl_cffi import requests as curl_requests
except Exception:
    curl_requests = None

BASE = 'https://muse.ai'
UA = ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
      '(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36')
HDRS = {
    'User-Agent': UA, 'Accept': '*/*',
    'Content-Type': 'application/json', 'Origin': BASE, 'Referer': BASE + '/',
    'Sec-Ch-Ua': '"Chromium";v="131", "Not_A Brand";v="24"',
    'Sec-Ch-Ua-Mobile': '?0', 'Sec-Ch-Ua-Platform': '"Windows"',
    'Sec-Fetch-Site': 'same-origin', 'Sec-Fetch-Mode': 'cors', 'Sec-Fetch-Dest': 'empty',
}


def encode_password(plaintext, key_id, public_key, ts=None):
    from nacl.public import PublicKey, SealedBox
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    ts = ts or int(time.time())
    raw = (bytes.fromhex(public_key.strip())
           if re.fullmatch(r'[0-9a-fA-F]{64}', public_key.strip())
           else base64.b64decode(public_key))
    k = os.urandom(32)
    ct = AESGCM(k).encrypt(b'\x00' * 12, plaintext.encode(), str(ts).encode())
    body, tag = ct[:-16], ct[-16:]
    sealed = SealedBox(PublicKey(raw)).encrypt(k)
    blob = bytes([1, key_id]) + len(sealed).to_bytes(2, 'little') + sealed + tag + body
    return f'#PWD_BROWSER:5:{ts}:{base64.b64encode(blob).decode()}'


def rand_password(n=14):
    return ''.join(random.choice(string.ascii_letters + string.digits + '!@#$%^&*') for _ in range(n))


class MuseFlow:
    def __init__(self, region, proxy=None, delay=2, verbose=True):
        self.proxies = {'http': proxy, 'https': proxy} if proxy else None
        self.s = None
        self.op = None
        self.cj = None
        self._reset_session()
        self.wf = str(uuid.uuid4())
        self.region = region
        self.csrf = None
        self.tos_version = None
        self.delay = delay
        self.verbose = verbose

    def _reset_session(self):
        if curl_requests is not None:
            self.s = curl_requests.Session(impersonate='chrome131')
            self.op = None
            self.cj = None
        else:
            self.s = None
            self.cj = http.cookiejar.CookieJar()
            hs = [urllib.request.HTTPCookieProcessor(self.cj)]
            if self.proxies:
                hs.append(urllib.request.ProxyHandler(self.proxies))
            self.op = urllib.request.build_opener(*hs)

    def req(self, path, body=None, entry=None, method='POST'):
        h = dict(HDRS); h['X-Hatch-Waterfall-Id'] = self.wf
        if entry:
            h['X-Hatch-CSRF-Token'] = self.csrf
            h['X-Hatch-Caa-Reg-Entry-Point'] = entry
        t0 = time.time()
        if self.s is not None:
            r = self.s.request(method, BASE + path, headers=h,
                               json=(body if body is not None else {}) if method == 'POST' else None,
                               proxies=self.proxies, timeout=60, allow_redirects=False)
            st, txt = r.status_code, r.text
        else:
            data = json.dumps(body if body is not None else {}).encode()
            req = urllib.request.Request(BASE + path, data=data if method == 'POST' else None,
                                         headers=h, method=method)
            try:
                resp = self.op.open(req, timeout=60)
                st, txt = resp.status, resp.read().decode('utf-8', 'ignore')
            except urllib.error.HTTPError as e:
                st, txt = e.code, e.read().decode('utf-8', 'ignore')
        print(f'  [{time.time()-t0:.1f}s] {method} {path} -> {st}')
        if self.verbose:
            print('      ', txt[:400].replace('\n', ' '))
        if self.delay:
            time.sleep(self.delay)
        return st, txt

    def bootstrap(self):
        self.req('/api/consent/status', method='GET')
        last = None
        for attempt in range(4):
            st, txt = self.req('/api/auth/native/restart')
            if st == 201:
                j = json.loads(txt)
                self.csrf = j['csrf_token']
                self.tos_version = j['tos']['content_version']
                print(f'    csrf={self.csrf[:16]}...  tos_version={self.tos_version}')
                return
            last = (st, txt)
            print(f'    restart 失败({st})，重建会话后重试 {attempt + 1}/3 ...')
            time.sleep(3)
            self.wf = str(uuid.uuid4())
            self._reset_session()
        raise SystemExit(f' restart 连续失败: {last[1][:200]}')


def do_flow(f, mail, addr, code, dob, first, last, password, create, entry):
    print('[1] bootstrap(consent/status + restart)')
    f.bootstrap()

    print(f'[2] send-otp -> {addr} (entry={entry}, region={f.region})')
    st, txt = f.req('/api/auth/native/send-otp',
                    {'contact_point': addr, 'region': f.region}, entry)
    if st not in (200, 201):
        print('send-otp 失败'); return
    try:
        j0 = json.loads(txt)
        print('    ', {k: j0.get(k) for k in ('registration_state', 'flow',
                                               'has_muse_account', 'password_login_available')})
    except Exception:
        pass

    if not code:
        if mail is None:
            raise SystemExit('缺验证码：请在 .env 填 MUSE_CODE 或加 --code')
        print('[3] 轮询邮箱取码（长轮询 messages/next?wait=30）...')
        code, rawmsg = mail.wait_code(addr, max_wait=200)
        if not code:
            print('    未取到验证码；原始:', (rawmsg or '')[:200]); return
    print('    验证码 =', code)

    print('[4] confirm-otp')
    st, txt = f.req('/api/auth/native/confirm-otp',
                    {'otp_code': code, 'answer': addr, 'return_to': '/',
                     'remember_device': True, 'supports_muse_link_transparency': True,
                     'security_key_related_origins': True}, entry)
    if st not in (200, 201):
        print('confirm-otp 未通过'); return
    j = json.loads(txt)
    if isinstance(j.get('tos'), dict) and j['tos'].get('content_version'):
        f.tos_version = j['tos']['content_version']
    print('    confirm 响应:', json.dumps(j, ensure_ascii=False)[:1000])

    enc = j.get('password_encryption')
    if enc:
        print('[4b] 服务端要求密码 -> confirm-password')
        pwd = encode_password(password, enc['key_id'], enc['public_key'])
        st, _ = f.req('/api/auth/native/confirm-password', {'password': pwd}, entry)
        print('    confirm-password ->', st)

    if not create:
        print('\n停在 confirm 之后（MUSE_CREATE_ACCOUNT=0），未建号。')
        return

    print('[5] register-completion')
    st, txt = f.req('/api/auth/native/register-completion',
                    {'date_of_birth': dob, 'first_name': first, 'last_name': last,
                     'tos_content_version': f.tos_version, 'remember_device': True},
                    entry)
    print('\n=== 最终结果 ===')
    print('status:', st)
    print('body:', txt[:1500])
    if st in (200, 201):
        print(f'\n账号：{addr}  密码：{password}')


def main():
    envload.load()
    ap = argparse.ArgumentParser()
    ap.add_argument('--api-key', default=None)
    ap.add_argument('--email', default=None)
    ap.add_argument('--code', default=None)
    ap.add_argument('--region', default=None)
    ap.add_argument('--dob', default=None)
    ap.add_argument('--first', default=None)
    ap.add_argument('--last', default=None)
    ap.add_argument('--password', default=None)
    ap.add_argument('--create', type=int, default=None)
    ap.add_argument('--delay', type=float, default=None)
    ap.add_argument('--verbose', type=int, default=None)
    ap.add_argument('--mail-mode', default=None, choices=['browser', 'http'])
    ap.add_argument('--domain', default=None, help='邮箱域名（如 end.tw）')
    ap.add_argument('--entry', default=None, help='X-Hatch-Caa-Reg-Entry-Point')
    ap.add_argument('--stop-before-register', action='store_true')
    a = ap.parse_args()

    api_key = a.api_key or envload.get('MAILTD_API_TOKEN')
    email = a.email or envload.get('MUSE_EMAIL')
    code = a.code or envload.get('MUSE_CODE')
    region = a.region or envload.get('MUSE_REGION', 'JP')
    dob = a.dob or envload.get('MUSE_DOB', '1990-01-01')
    first = a.first or envload.get('MUSE_FIRST', 'Yuki')
    last = a.last or envload.get('MUSE_LAST', 'Tanaka')
    password = a.password or envload.get('MUSE_PASSWORD') or rand_password()
    create = a.create if a.create is not None else envload.get_int('MUSE_CREATE_ACCOUNT', 0)
    if a.stop_before_register:
        create = 0
    delay = a.delay if a.delay is not None else float(envload.get('MUSE_STEP_DELAY', 2) or 0)
    verbose = a.verbose if a.verbose is not None else envload.get_int('MUSE_VERBOSE', 1)
    proxy = envload.get('PROXY') or None
    mode = a.mail_mode or envload.get('MUSE_MAIL_MODE', 'browser')
    base = envload.get('MAILTD_BASE_URL', 'https://api.mail.td')
    entry = a.entry or envload.get('MUSE_ENTRY', 'login_home')

    print('=' * 62)
    print(f'region={region} dob={dob} create={create} delay={delay}s entry={entry} '
          f'proxy={proxy or "-"} mail={mode}')
    print('=' * 62)

    f = MuseFlow(region, proxy=proxy, delay=delay, verbose=bool(verbose))

    if email:
        print(f'[0] 使用已有邮箱: {email}')
        do_flow(f, None, email, code, dob, first, last, password, create, entry)
        return

    if not api_key:
        raise SystemExit('请在 .env 里配置 MAILTD_API_TOKEN，或用 --email')

    from mailtd_adapter import make_mailtd
    dom = a.domain or envload.get('MAILTD_DOMAIN') or None
    local_part = envload.get('MAILTD_LOCAL_PART') or None
    with make_mailtd(domain=dom) as mail:
        print('[0] 创建 mail.td 邮箱...')
        if dom:
            print('    指定域名:', dom)
        st, addr, raw = mail.create(local_part, None, dom)
        print(f'    status={st} address={addr}')
        if not addr:
            print('    原始响应:', raw[:400]); return
        do_flow(f, mail, addr, code, dob, first, last, password, create, entry)


if __name__ == '__main__':
    main()
