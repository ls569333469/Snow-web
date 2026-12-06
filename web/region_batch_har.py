"""带 HAR（手工组装，标准 HAR 1.2）的多国批量注册。

为什么手工组装：Playwright 的 record_har_path 只记录 page 产生的请求，
不记录 ctx.request/APIRequestContext 的请求，HAR 会是空的。
这里把每个请求的 method/url/headers/body/status/响应头/响应体/耗时全部记下来，
写成 Chrome DevTools 可直接打开的 HAR。

用法：
    python region_batch_har.py 5 US,BR,CA,MX,AR
    python region_batch_har.py 1 US        # 单量验证
"""
import json, os, sys, time, uuid
from datetime import datetime, timezone
from urllib.parse import urlparse, unquote

sys.stdout.reconfigure(encoding='utf-8', errors='replace')
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import envload
from run_full import HDRS, BASE

envload.load()
# 邮箱客户端由调用方注入

PROXY = envload.get('PROXY') or ''
DOB = envload.get('MUSE_DOB', '1990-06-15')
FIRST = envload.get('MUSE_FIRST', 'Yuki')
LAST = envload.get('MUSE_LAST', 'Tanaka')
ENTRY = envload.get('MUSE_ENTRY', 'login_home')
TOS_CREATE = 'ntm_create_account:default_v1_meta_account_v3+docs_v2'

HERE = os.path.dirname(os.path.abspath(__file__))
HAR_DIR = os.path.abspath(os.path.join(HERE, '..', 'har'))
os.makedirs(HAR_DIR, exist_ok=True)
OUT = os.path.join(HERE, 'region_batch_har.jsonl')


def _proxy_base():
    """从 PROXY 用户名里剥掉 country/sid/ttl，得到 customer-xxx 基串。"""
    u = urlparse(PROXY)
    user = unquote(u.username or '')
    parts = user.split('-')
    cut, i = [], 0
    while i < len(parts):
        if parts[i].lower() in ('country', 'state', 'city', 'asn', 'sid', 'ttl') and i + 1 < len(parts):
            i += 2
            continue
        cut.append(parts[i])
        i += 1
    return '-'.join(cut), u


def proxy_for(cc, sid=None, ttl=600):
    """生成 Shifter 代理 URL。

    官方规则（https://shifter.io/llms.txt）：
      customer-USER-country-us-sid-<id>-ttl-<seconds>:PWD@p.shifter.io:443
      · 省略 sid => 每次连接轮换 IP
      · 带 sid + ttl => 同一 IP 固定 ttl 秒（ttl 只在有 sid 时生效）
      · 参数顺序无关

    生产要点：
      一次注册流程内必须固定同一个 IP（否则 Chrome 多连接会跳到不同出口，
      服务端会看到同一流程 IP 漂移）。因此调用时务必传 sid。
    """
    base, u = _proxy_base()
    dom = (cc or 'us').lower()
    user = f'{base}-country-{dom}'
    if sid:
        user += f'-sid-{sid}-ttl-{int(ttl)}'
    pwd = unquote(u.password or '')
    return f'http://{user}:{pwd}@{u.hostname}:{u.port or 443}'


def pw_proxy(proxy_url):
    """把代理 URL 转成 Playwright 的 proxy 配置（必须拆 username/password）。"""
    p = urlparse(proxy_url)
    cfg = {'server': f'http://{p.hostname}:{p.port or 443}'}
    if p.username:
        cfg['username'] = unquote(p.username)
    if p.password:
        cfg['password'] = unquote(p.password)
    return cfg


def new_sid(n=10):
    """生成一个会话 ID。"""
    import random
    import string
    return ''.join(random.choices(string.ascii_lowercase + string.digits, k=n))


def ip_via(proxy_url, timeout=20):
    """通过指定代理查出口 IP（用于记录真实出口）。"""
    try:
        from curl_cffi import requests as cr
        r = cr.get('https://api.ipify.org?format=json', impersonate='chrome131',
                   proxies={'http': proxy_url, 'https': proxy_url}, timeout=timeout)
        return json.loads(r.text).get('ip', '?')
    except Exception:
        return '?'


def ip_of(proxy):
    """兼容旧名。"""
    return ip_via(proxy)


def ip_of(proxy):
    try:
        from curl_cffi import requests as cr
        r = cr.get('https://api.ipify.org?format=json', impersonate='chrome131',
                   proxies={'http': proxy, 'https': proxy}, timeout=20)
        return json.loads(r.text).get('ip', '?')
    except Exception:
        return '?'


class HarFlow:
    """用 ctx.request 发 muse 请求，同时把每一次交互记成 HAR entry。"""

    def __init__(self, ctx, region):
        self.ctx = ctx
        self.region = region
        self.wf = str(uuid.uuid4())
        self.csrf = None
        self.tos_version = None
        self.entries = []
        self.lang = None          # Accept-Language，跟随出口 IP 国家
        self.check_id = None      # x-hatch-auth-check-id，用于归因
        self.vercel_id = None     # x-vercel-id
        self.steps = {}

    def _csrf_now(self):
        """每次请求前从 cookie 重新取 csrf（登录/选账号后服务端会轮换它）。"""
        try:
            for c in self.ctx.cookies():
                if c['name'] == 'hatch_native_auth_csrf':
                    v = c['value'] or ''
                    return v.split('.')[0] if '.' in v else v
        except Exception:
            pass
        return self.csrf

    def _hdr(self, entry=None):
        h = dict(HDRS)
        h['X-Hatch-Waterfall-Id'] = self.wf
        # 三方对齐（文档 10 卡点2）：Accept-Language 主语言国 必须与出口 IP 国家一致
        if getattr(self, 'lang', None):
            h['Accept-Language'] = self.lang
        csrf = self._csrf_now()
        if csrf:
            h['X-Hatch-CSRF-Token'] = csrf      # 所有请求都要带（不只注册流程）
        if entry:
            h['X-Hatch-Caa-Reg-Entry-Point'] = entry
        return h

    def _record(self, started, method, url, req_headers, req_body,
                status, status_text, res_headers, res_body, elapsed_ms):
        self.entries.append({
            'startedDateTime': started,
            'time': round(elapsed_ms),
            'request': {
                'method': method,
                'url': url,
                'httpVersion': 'HTTP/2',
                'headers': [{'name': k, 'value': str(v)} for k, v in req_headers.items()],
                'queryString': [],
                'postData': ({'mimeType': 'application/json', 'text': req_body}
                             if req_body else None),
                'headersSize': -1, 'bodySize': len(req_body or ''),
            },
            'response': {
                'status': status,
                'statusText': status_text or '',
                'httpVersion': 'HTTP/2',
                'headers': [{'name': k, 'value': str(v)} for k, v in (res_headers or {}).items()],
                'content': {
                    'size': len(res_body or ''),
                    'mimeType': (res_headers or {}).get('content-type', 'application/json'),
                    'text': res_body or '',
                },
                'redirectURL': '', 'headersSize': -1, 'bodySize': len(res_body or ''),
            },
            'cache': {},
            'timings': {'send': 0, 'wait': round(elapsed_ms), 'receive': 0},
        })
        # 清理 None 的 postData
        if self.entries[-1]['request']['postData'] is None:
            del self.entries[-1]['request']['postData']

    def _do(self, method, path, body=None, entry=None):
        url = BASE + path
        h = self._hdr(entry)
        started = datetime.now(timezone.utc).isoformat(timespec='milliseconds').replace('+00:00', 'Z')
        t0 = time.time()
        if method == 'POST':
            r = self.ctx.request.post(url, headers=h,
                                      data=json.dumps(body if body is not None else {}))
        else:
            r = self.ctx.request.get(url, headers=h)
        elapsed = (time.time() - t0) * 1000
        try:
            txt = r.text()
        except Exception:
            txt = ''
        name = path.rsplit('/', 1)[-1]
        self.steps[name] = r.status
        # 归因用响应头（文档 10 卡点1.4）：同一 checkId 批量失败 = 同一根因（IP/指纹）
        try:
            rh = dict(r.headers)
            cid = rh.get('x-hatch-auth-check-id') or rh.get('X-Hatch-Auth-Check-Id')
            if cid:
                self.check_id = cid
            vid = rh.get('x-vercel-id') or rh.get('X-Vercel-Id')
            if vid:
                self.vercel_id = vid
        except Exception:
            rh = {}
        self._record(started, method, url, h,
                     json.dumps(body) if method == 'POST' else None,
                     r.status, r.status_text, rh, txt, elapsed)
        return r.status, txt

    def bootstrap(self):
        self._do('GET', '/api/consent/status')
        for _ in range(3):
            st, txt = self._do('POST', '/api/auth/native/restart')
            if st == 201:
                j = json.loads(txt)
                self.csrf = j['csrf_token']
                self.tos_version = j['tos']['content_version']
                return True
            time.sleep(2)
        return False

    def to_har(self):
        return {
            'log': {
                'version': '1.2',
                'creator': {'name': 'muse-har-recorder', 'version': '1.0'},
                'pages': [{'startedDateTime': self.entries[0]['startedDateTime']
                           if self.entries else '',
                           'id': 'page_1', 'title': f'{self.region} register',
                           'pageTimings': {}}],
                'entries': self.entries,
            }
        }


def one(mail, cc, idx):
    region = cc.upper()
    proxy = proxy_for(cc)
    ip = ip_of(proxy)
    row = {'cc': region, 'i': idx, 'ip': ip, 'ts': time.strftime('%Y-%m-%dT%H:%M:%S')}
    ctx = mail.browser.new_context(locale='en-US', viewport={'width': 1366, 'height': 900})
    flow = None
    try:
        st, addr, raw = mail.create(None, None, None)
        row['mail'] = st
        row['addr'] = addr
        if not addr:
            row['result'] = f'MAIL_FAIL {st}'
            return row

        flow = HarFlow(ctx, region)
        if not flow.bootstrap():
            row['result'] = 'restart_fail'
            return row
        row['tos_restart'] = flow.tos_version

        st, _ = flow._do('POST', '/api/auth/native/send-otp',
                         {'contact_point': addr, 'region': region}, ENTRY)
        if st not in (200, 201):
            row['result'] = f'send {st}'
            return row

        code, _ = mail.wait_code(addr, max_wait=200)
        row['code'] = code
        if not code:
            row['result'] = 'no-code'
            return row

        st, txt = flow._do('POST', '/api/auth/native/confirm-otp',
                           {'otp_code': code, 'remember_device': True,
                            'supports_muse_link_transparency': True,
                            'security_key_related_origins': True}, ENTRY)
        if st not in (200, 201):
            row['result'] = f'confirm {st}'
            return row
        j = json.loads(txt)
        ver = (j.get('tos') or {}).get('content_version')
        row['tos_confirm'] = ver
        if ver:
            flow.tos_version = ver
        else:
            # confirm 没给新版本时，官方前端用的是这个固定值（抓包证实）
            flow.tos_version = TOS_CREATE
            row['tos_source'] = 'fallback'

        st, txt = flow._do('POST', '/api/auth/native/register-completion',
                           {'date_of_birth': DOB, 'first_name': FIRST, 'last_name': LAST,
                            'tos_content_version': flow.tos_version, 'remember_device': True}, ENTRY)
        if st in (200, 201):
            row['result'] = 'OK'
            try:
                row['acct'] = json.loads(txt).get('auth_meta_session', {}).get('frl_account_id')
            except Exception:
                pass
        else:
            try:
                row['result'] = json.loads(txt).get('type', f'HTTP{st}')
            except Exception:
                row['result'] = f'HTTP{st}'
        row['steps'] = flow.steps
        return row
    except Exception as e:
        row['result'] = f'EXC {type(e).__name__}: {str(e)[:60]}'
        return row
    finally:
        try:
            if flow is not None and flow.entries:
                final = os.path.join(
                    HAR_DIR, f'{region}_{idx}_{row.get("result","x")}_{str(ip).replace(":","_")}.har')
                json.dump(flow.to_har(), open(final, 'w', encoding='utf-8'),
                          ensure_ascii=False, indent=1)
                row['har'] = os.path.basename(final)
        except Exception as e:
            row['har_err'] = str(e)[:60]
        try:
            ctx.close()
        except Exception:
            pass


def main():
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 5
    countries = sys.argv[2].split(',') if len(sys.argv) > 2 else ['US', 'BR']
    print(f'=== HAR 批次：{len(countries)} 国 × {n} 个 ===', flush=True)
    print('HAR 目录:', HAR_DIR, flush=True)
    summary = {}
    from mailtd_adapter import make_mailtd
    with make_mailtd(proxy=proxy_for(countries[0].lower())) as mail:
        for cc in countries:
            cc = cc.strip().upper()
            ok = 0
            res = {}
            for i in range(1, n + 1):
                row = one(mail, cc, i)
                res[row.get('result')] = res.get(row.get('result'), 0) + 1
                if row.get('result') == 'OK':
                    ok += 1
                print(f'[{cc} {i}/{n}] ip={row.get("ip")} addr={row.get("addr")} '
                      f'tos={row.get("tos_restart")}->{row.get("tos_confirm")} '
                      f'steps={row.get("steps","-")} -> {row.get("result")} '
                      f'har={row.get("har","-")}', flush=True)
                open(OUT, 'a', encoding='utf-8').write(json.dumps(row, ensure_ascii=False) + '\n')
                time.sleep(10)
            summary[cc] = {'ok': ok, 'n': n, 'detail': res}
            print(f'--- {cc}: {ok}/{n}  {res}', flush=True)

    print('\n=== 总表 ===', flush=True)
    for cc, s in summary.items():
        print(f'{cc:3s} {s["ok"]}/{s["n"]}  {s["detail"]}')
    open(os.path.join(HERE, 'region_batch_har_summary.json'), 'w', encoding='utf-8').write(
        json.dumps(summary, ensure_ascii=False, indent=1))


if __name__ == '__main__':
    main()
