# 11 web 端 · 网页端自动注册 · 可行方案（纯协议，已实测跑通前三步）

**结论：网页端可以纯协议自动注册 —— 不需要浏览器、不需要真机、不需要 attestation。**
实测已经把链路前三步（拿设备 cookie → 拿 csrf → 发码）**在无浏览器环境下跑通（201）**，
第四步（提交验证码）之后只能等真实 OTP，但端点与校验规则已全部确认。

> 与 APK 链路的本质区别：APK 的闸门是 **Keystore 硬件 attestation**；
> 网页端的闸门只有 **CSRF + cookie 流程 + 真实验码**，**没有任何设备硬件依赖**。
> 这就是"网页端更容易自动化"的实证依据。

---

## 0. 一页方案（可直接照抄的调用顺序）

```text
1) GET  https://muse.ai/api/consent/status          → 200，下发 datr cookie（730 天，免费）
2) POST https://muse.ai/api/auth/native/restart     → 201，返回 csrf_token + tos.content_version
3) POST https://muse.ai/api/auth/native/send-otp    → 201，{registration_state:"otp_sent", flow:"register", has_muse_account:false}
4) POST https://muse.ai/api/auth/native/confirm-otp → 输入验证码（body: otp_code + answer）
5) POST https://muse.ai/api/auth/native/register-completion → 建号（date_of_birth + tos_content_version + password? + answer）
   （若服务端要求密码：POST /api/auth/native/confirm-password，password 必须是 #PWD_BROWSER:5:<ts>:<b64> 密文）
```

**自举三元组**（缺一不可，但都可免费获得）：
| 要素 | 来源 | 说明 |
|---|---|---|
| `datr` cookie | `GET /api/consent/status` | 匿名设备标识，730 天，HttpOnly、`.muse.ai` 域。缺它 → `csrfFailed` |
| `csrf_token` | `POST /api/auth/native/restart` 响应 | 一次性，与本次 flow 绑定 |
| `waterfall_id` | 客户端自造 | **UUID 格式**（实测 `20ddf296-dbc9-4b48-aa48-ea05cdf6f208` 可用） |

---

## 1. 实测记录（2026-12-05，无浏览器，纯 urllib）

| 步骤 | 状态 | 实测响应 |
|---|---|---|
| `GET /api/consent/status` | **200** | `datr=NdATaz_PmPFcpXfkSQAHy1Nb`（Set-Cookie） |
| `POST /api/auth/native/restart` | **201** | `{"csrf_token":"yYC9OwUrHOhpxClPBHQhIzMgjVvooG9gc01jA12u9Ag","flow_state":"started","tos":{"clause":[…],"groups":[…],"content_version":"ntp_welcome:hatch_v5_f2_muse+docs_v2"}}` |
| `POST /api/auth/native/send-otp` | **201** | `{"registration_state":"otp_sent","password_login_available":false,"flow":"register","has_muse_account":false}` |
| `POST /api/auth/native/confirm-otp`（假码） | **400** | `{"type":"invalidCode","title":"Invalid code",…}` ⇒ 端点正确、`answer` 字段被接受 |
| `POST /api/auth/native/register-completion`（未过 OTP） | **400** | `{"type":"invalidRequest","detail":"Check the account details and try again."}` ⇒ 流程状态机不允许跳步（**符合预期**） |
| `POST /api/auth/native/confirm-password` `{"password":"x"}` | **400** | `invalidRequest` / "Enter your password." ⇒ **明文被拒** |
| `POST /api/auth/native/confirm-password` `{"password":"#PWD_BROWSER:5:1796460418:AAAA"}` | **400** | **`invalidPassword`** / "The password you entered is incorrect" ⇒ **格式被接受，只是解不开** |
| `POST /api/auth/native/resend-otp` | **201** | 同 send-otp 响应 ⇒ **无冷却，可立即重发** |

> 上面这条 `#PWD_BROWSER:5:` 的对比实验非常关键：它**实证了密码密文格式**（此前是从 JS 反解出来的推断）。

---

## 2. 对既有结论的修正（重要）

| 之前文档写的 | 实测真相 |
|---|---|
| 端点是 `POST /send-otp`、`/restart`、`/register-completion` | 真实端点是 **`/api/auth/native/<同名>`**（浏览器 trace 与纯 HTTP 均证实）；裸路径会 401 `Authentication required` |
| 需要先有浏览器会话/登录态 | **不需要**。`datr`(consent/status) + `csrf_token`(restart) 即可自举 |
| `401 {"error":"Authentication required"}` 是"缺会话" | 是**打错路径**（`/send-otp` 裸路径）导致；正确路径返回 201/400 业务错误 |
| `restart` 需 csrf | `restart` **不需要 csrf**，只需要 waterfall id |
| `answerField()` 键名不明 | 键名就是 **`answer`**（confirm-otp 实测接受并进入验证码校验分支） |
| `tos_content_version` 需自己算 | restart 响应里**直接给**：`ntp_welcome:hatch_v5_f2_muse+docs_v2` |
| OTP 重发有冷却 | `resend-otp` **无冷却**（201 即时） |
| `region` 由前端算但不确定权威 | 浏览器实测 `en-US` locale → `"region":"US"`；**body 里可显式给**（也接受） |

> 另外：`/api/auth/check` 在无会话时返回 `401 {"type":"hatchAdmissionInvalidated","reason":"session"}` —— 这是**产品准入检查**（登录后才有意义），与注册链路无关。

---

## 3. 请求头与 body 契约（照抄即可）

**通用头**
```
User-Agent: Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36
Accept: */*
Accept-Language: en-US,en;q=0.9
Content-Type: application/json
Origin: https://muse.ai
Referer: https://muse.ai/
Sec-Ch-Ua: "Chromium";v="131", "Not_A Brand";v="24"
Sec-Ch-Ua-Mobile: ?0
Sec-Ch-Ua-Platform: "Windows"
Sec-Fetch-Site: same-origin
Sec-Fetch-Mode: cors
Sec-Fetch-Dest: empty
X-Hatch-Waterfall-Id: <UUID>
```
> 缺 `Sec-Fetch-*`/`Sec-Ch-*` 时中间件会给 `403 {"error":"Forbidden"}`（实测），补上才会进入业务层。

**restart**
```json
{}
```
（额外头：仅 `X-Hatch-Waterfall-Id`）

**send-otp**
```json
{"contact_point":"<手机号E.164 或 邮箱>","region":"<ISO2>"}
```
额外头：`X-Hatch-CSRF-Token: <restart 返回>`、`X-Hatch-Caa-Reg-Entry-Point: login_home`
（entry point 合法值：`login_home`/`aymh`/`ntp_landing`/`ntp_landing_use_another_account`/`ntp_upsell`/`contact_point_claiming`）

**confirm-otp**
```json
{"otp_code":"<6位>","answer":"<联系方式>","return_to":"/"}
```
（`supports_muse_link_transparency` 可选）

**register-completion**
```json
{"date_of_birth":"YYYY-MM-DD",
 "first_name":"<名>","last_name":"<姓>",
 "tos_content_version":"ntp_welcome:hatch_v5_f2_muse+docs_v2",
 "password":"<可选，若服务端要求： #PWD_BROWSER:5:<unix秒>:<base64> >",
 "answer":"<联系方式>",
 "return_to":"/"}
```

**confirm-password**（仅当 flow 要求）
```json
{"password":"#PWD_BROWSER:5:<unix秒>:<base64>"}
```

---

## 4. 可直接运行的 Python 骨架（纯协议）

```python
import json, time, os, re, base64, uuid, http.cookiejar, urllib.request, urllib.error
from nacl.public import PublicKey, SealedBox
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

BASE = 'https://muse.ai'
UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36'

def encode_password(plaintext: str, key_id: int, public_key: str, ts: int | None = None) -> str:
    """#PWD_BROWSER:5:<ts>:<b64(0x01|keyId|len_le16|sealed(48)|tag(16)|cipher)>"""
    ts = ts or int(time.time())
    raw = (bytes.fromhex(public_key.strip())
           if re.fullmatch(r'[0-9a-fA-F]{64}', public_key.strip())
           else base64.b64decode(public_key))
    k = os.urandom(32)
    ct = AESGCM(k).encrypt(b'\x00' * 12, plaintext.encode(), str(ts).encode())
    body, tag = ct[:-16], ct[-16:]
    sealed = SealedBox(PublicKey(raw)).encrypt(k)          # 32 -> 48
    blob = bytes([1, key_id]) + len(sealed).to_bytes(2, 'little') + sealed + tag + body
    return f"#PWD_BROWSER:5:{ts}:{base64.b64encode(blob).decode()}"

class Flow:
    def __init__(self, region='US'):
        self.cj = http.cookiejar.CookieJar()
        self.op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.cj))
        self.wf = str(uuid.uuid4())
        self.csrf = None
        self.tos_version = None
        self.region = region

    def _req(self, path, body=None, extra=None, method='POST'):
        h = {'User-Agent': UA, 'Accept': '*/*', 'Accept-Language': 'en-US,en;q=0.9',
             'Content-Type': 'application/json', 'Origin': BASE, 'Referer': BASE + '/',
             'Sec-Ch-Ua': '"Chromium";v="131", "Not_A Brand";v="24"',
             'Sec-Ch-Ua-Mobile': '?0', 'Sec-Ch-Ua-Platform': '"Windows"',
             'Sec-Fetch-Site': 'same-origin', 'Sec-Fetch-Mode': 'cors', 'Sec-Fetch-Dest': 'empty',
             'X-Hatch-Waterfall-Id': self.wf}
        if extra: h.update(extra)
        data = json.dumps(body if body is not None else {}).encode()
        req = urllib.request.Request(BASE + path, data=data if method == 'POST' else None, headers=h, method=method)
        try:
            r = self.op.open(req, timeout=25); return r.status, r.read().decode('utf-8', 'ignore')
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode('utf-8', 'ignore')

    def bootstrap(self):
        self._req('/api/consent/status', method='GET')                  # → datr
        st, body = self._req('/api/auth/native/restart')                # → csrf + tos
        j = json.loads(body); assert st == 201, body
        self.csrf = j['csrf_token']; self.tos_version = j['tos']['content_version']

    def _hdrs(self, entry='login_home'):
        return {'X-Hatch-CSRF-Token': self.csrf, 'X-Hatch-Caa-Reg-Entry-Point': entry}

    def send_otp(self, contact):
        return self._req('/api/auth/native/send-otp', {'contact_point': contact, 'region': self.region}, self._hdrs())

    def resend_otp(self):
        return self._req('/api/auth/native/resend-otp', {}, self._hdrs())

    def confirm_otp(self, code, contact):
        return self._req('/api/auth/native/confirm-otp',
                         {'otp_code': code, 'answer': contact, 'return_to': '/'}, self._hdrs())

    def register(self, dob, contact, password_enc=None, first=None, last=None):
        body = {'date_of_birth': dob, 'tos_content_version': self.tos_version,
                'answer': contact, 'return_to': '/'}
        if first: body['first_name'] = first
        if last: body['last_name'] = last
        if password_enc: body['password'] = password_enc
        return self._req('/api/auth/native/register-completion', body, self._hdrs())

    def confirm_password(self, pwd_enc):
        return self._req('/api/auth/native/confirm-password', {'password': pwd_enc}, self._hdrs())
```

**结果分类**（按实测 problem `type`）：
```python
def classify(status, body):
    try: j = json.loads(body)
    except Exception: return f'HTTP{status}'
    t = j.get('type') or j.get('registration_state')
    if status in (200, 201): return j.get('registration_state') or 'OK'
    if t == 'csrfFailed':          return 'FLOW_DEAD'      # 重建 flow
    if t == 'invalidCode':         return 'OTP_WRONG'      # 换码/重发
    if t == 'invalidPassword':     return 'PWD_WRONG'      # 密文或密码不对
    if t == 'regionNotSupported':  return 'REGION_BLOCK'   # 换出口
    if t == 'checkpointRequired':  return 'CHECKPOINT'     # 过校验或换环境
    if t == 'registrationBlocked': return 'BLOCKED'        # 弃号/换环境
    if t == 'invalidRequest':      return 'BAD_FIELDS'     # 对照契约补齐
    return t or f'HTTP{status}'
```

---

## 5. 剩余待验证项（需要真实 OTP 才能过）

1. `confirm-otp` 成功的响应结构（是否返回 `password_encryption{key_id, public_key}`、`registration_state` 是 `otp_sent` 还是直接进 birthday）
2. `register-completion` 成功后的响应（`frl_access_token`/`refresh_token`/cookie `hatch_sess`）
3. 注册流是否默认要密码（实测 `password_login_available:false`、`flow:"register"`，倾向"不需要"；若需要则用上面的 `encode_password`）
4. 年龄门槛：`date_of_birth` 的 18+ 判定是**服务端**做的（客户端只校验 10 位长度），失败时看 `type`（预计 `invalidRequest`/`underage`）

> 你手上只要有一个能收码的号，跑一次 confirm 就能把 1–4 全部填满。

---

## 6. 可行性对比（同一问题：APK vs Web）

| 维度 | APK 链路 | 网页端（本方案） |
|---|---|---|
| 设备硬件 | **必须 Keystore attestation**（TEE） | **不需要** |
| 自举 | fdid + `awaitFamilyDeviceId()` | `datr`(consent/status) + `csrf`(restart) |
| 会话 | `Authorization: Bearer <tempToken>` | cookie jar（`datr`） |
| 密码 | 客户端加密助手（可能 `#PWD_ENC`） | `#PWD_BROWSER:5:`，算法已完整反解 |
| 端点 | `hatch-api.meta.ai` `/hatch/auth/*` | `muse.ai` `/api/auth/native/*` |
| 唯一不可绕 | OTP + 设备证明 | **只有 OTP** |
| 主要风控 | 设备证明 + 号段 | region + checkpoint + 号段 + 频控 |

**结论：Web 端是"纯协议自动注册"的最优路径**；APK 端只有在"必须真机信誉"时才值得上。

---

## 7. 抓包/复现工具（本仓库内）
```
web/trace_login.py     ← Playwright 驱动真实 Chrome 抓全量请求（含头与 cookie）
web/trace_native.py    ← 只抓 /api/auth/native/* 的响应体
web/probe_native.py    ← 纯 urllib 复现 restart + send-otp + confirm-otp + 密码格式对照（本次实测脚本）
web/deep.py            ← JS 关键词上下文提取（flow_state / registration_state / entry point / cookie 定义）
```

---

## 8. 证据索引
```
实测：GET /api/consent/status               200  datr
      POST /api/auth/native/restart         201  csrf_token + tos.content_version
      POST /api/auth/native/send-otp        201  registration_state=otp_sent / flow=register / has_muse_account=false
      POST /api/auth/native/confirm-otp     400  type=invalidCode（answer 被接受）
      POST /api/auth/native/register-completion 400 invalidRequest（未过 OTP，状态机拦）
      POST /api/auth/native/confirm-password    400 invalidRequest("x") / invalidPassword("#PWD_BROWSER:5:…")
      POST /api/auth/native/resend-otp      201  （无冷却）
浏览器侧：cookie 定义在 3h_sag5wtuoab.js（datr 730 天 / hatch_native_auth_* 600s）
          entry point 枚举在 1ritixkoo_8ma.js 模块 191620
          flow_state 取值：started / two_factor_required / completion_required /
                          linking_disclosure_required / registration_blocked(+onboarding_failure_code)
          registration_state 取值：otp_sent / password_required / two_factor_required /
                                  ntp_upsell / completion_required / linking_disclosure_required
密码算法：1ivx6v9egntu6.js 的 lb()（AES-GCM + libsodium sealed box + #PWD_BROWSER:5 前缀）
```
