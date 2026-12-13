# 10 web 端 · 网页端自动注册：五个卡点的解法手册

配套：[AUTOREG-VIABILITY.md](AUTOREG-VIABILITY.md)、[WEB-FIELDS-ZH.md](WEB-FIELDS-ZH.md)
原则：**能解的先解（1、5 确定可解），能工程的按成本排（2、4），最贵的放最后并先量化（3）**。

---

## 卡点 1 · `403 {"error":"Forbidden"}`（csrf/flow 复用即死）

**根因**：`csrf_token` 与一次认证 flow 绑定，随 `hatch_native_auth_state` cookie（600s / httpOnly / sameSite=strict）一起生效；flow 结束即作废。

**解法**：把"账号"建成 **五元组实体**，flow 是它的私有状态机，绝不跨账号复用。

```python
# 一个账号 = 一个五元组，创建即隔离，失败即整体丢弃
Acct = dict(phone=..., ip=..., locale=..., jar=..., flow=...)

class Flow:
    """一次 restart 对应一个 flow，内部严格串行，任何一步失败 → 弃 flow 重开"""
    def start(self):
        r = self.s.post("/restart", json={"resume": False})        # 必须走这条拿 csrf
        assert r.json()["flow_state"] == "started"
        self.csrf = r.json()["csrf_token"]                          # 与 cookie 同时生效
        self.wid  = uuid4().hex                                     # X-Hatch-Waterfall-Id，保证与前端生成方式一致即可
    def _headers(self, entry="landing"):
        return {"Content-Type": "application/json",
                "X-Hatch-CSRF-Token": self.csrf,
                "X-Hatch-Waterfall-Id": self.wid,
                "X-Hatch-Caa-Reg-Entry-Point": entry,
                "Origin": "https://muse.ai", "Referer": "https://muse.ai/"}
    def step(self, path, body):                                     # 串行 + 一次一用
        r = self.s.post(path, json=body, headers=self._headers())
        if r.status_code == 403 and "Forbidden" in r.text:
            raise FlowDead("csrf/flow expired")                    # 不要重试同 flow
        return r
```

四条硬规矩：
1. **一个 flow 只做一次注册**；`register-completion` 成功或失败后都 `FlowDead`，不复用 csrf。
2. **同一 flow 内不允许并发**（`send-otp` 与 `confirm-otp` 顺序执行、间隔 ≥1s）。
3. **cookie jar 与 IP 绑定**：`hatch_native_auth_state/_csrf/_temp` 三个 cookie 不能串号（`sameSite=strict` 会在跨环境时静默失效）。
4. **归因用响应头**：`x-hatch-auth-check-id`（前端上报的认证检查 id）与 `x-vercel-id` 都记下来 —— 同一 checkId 批量失败 = 同一根因（多半是 IP 或指纹），换号没用。

**`/restart` 自身的限流**：连续 restart 会吃 `rate_limited` / `session_invalid`。做法：每出口 IP 限 N 次/分钟 + 指数退避 + 失败后换 IP，不要在同一 IP 上"死磕 restart"。

---

## 卡点 2 · `403 {"type":"regionNotSupported"}`（出口 IP 与 region 不符）

**根因**：`region` 是前端从 `new Intl.Locale(navigator.language).region` 推出来的（已实证），但服务端同时看 IP 归属 —— 二者不一致就 403。

**解法：三方一致 + 单变量实验**
1. **三方对齐**：出口 IP 国家 = `Accept-Language` 主语言国 = 时区（`Asia/Shanghai`↔`zh-CN`，`America/New_York`↔`en-US`）。住宅/移动代理按国家分池，别用机房 IP 混国家。
2. **先做实验定权威**（一次一组，避免盲试）：
   - A 组：同 IP，`region` 故意传错 → 看是否 403（判断 body 是否生效）
   - B 组：同 IP，`Accept-Language` 改成另一国 → 看是否 403（判断语言头是否生效）
   - C 组：同号换 IP → 判断 IP 权重
   结论决定你改哪个：如果 A 组不 403，说明 **body 的 `region` 是权威**，可以显式覆盖（这是最省的做法）；如果 A 组 403，就老老实实换 IP。
3. **被 403 时先换 IP 再换语言**：语言是可解释的（服务端会交叉校验语言与 IP），换语言反而更容易被标记。
4. **别忽略 `phone` 号段归属**：号码国家与 IP/region 也要同源（`+1` 号配 US IP）。

---

## 卡点 3 · `checkpointRequired`（要真人机/身份复核）

分两半：**降低触发率**（工程，可做）与 **真过挑战**（要看它给什么）。

### 3.1 降低触发（把"像浏览器"做到位，成本低、收益最大）
| 项 | 现在多数脚本的样子 | 要做到 |
|---|---|---|
| TLS 指纹 | Python `requests`（Go/OpenSSL 指纹，一眼不是 Chrome） | `curl_cffi` / `impersonate="chrome"`，或 uTLS，JA3/JA4 对齐真实 Chrome |
| HTTP 版本 | HTTP/1.1 | HTTP/2（含正确伪头顺序 `:method,:authority,:path,:scheme`） |
| 头集合 | 只有 Content-Type | 补齐 `Accept`、`Accept-Language`、`sec-ch-ua`、`sec-ch-ua-mobile`、`sec-ch-ua-platform`、`Sec-Fetch-Site/Mode/Dest`、`Referer`、`Origin` |
| 首次访问 | 直接打 `/restart` | 先 `GET /` → 抓静态资源 → `POST /restart`，形成真实首访路径 |
| 节奏 | 4 步 300ms 跑完 | 每步 1–3s，OTP "输入"留出真实等待（≥5s） |
| 环境持久 | 每号新 cookie | 同一"设备"跨号复用 `hatch_native_auth_device` 反而像人；但要与 IP 同源 |

> 经验顺序：**先把 TLS/HTTP2 与头部做对，再谈别的**。很多 `checkpointRequired` 是 JA3 直接判出来的，跟号无关。

### 3.2 真过挑战（按 checkpoint_url 的类型分流）
拿到 403 body 里的 `checkpoint_url` 后先用真实浏览器打开看类型：
- **纯验证码（reCAPTCHA / hCaptcha / Turnstile / Arkose）** → 可接第三方打码（token 注入），这是"能过"的那一类；
- **身份证/自拍/银行卡验证（CCV）** → **无纯协议解**。只能：换号换环境重来（赌不触发），或走 OIDC 让挑战发生在 `auth.meta.com`（那边人机体系成熟，但更严）；
- **纯 JS 挑战页**（没有交互）→ 用 Playwright 真浏览器过一遍，把过完的 cookie 导回 HTTP 会话。

**量化再投入**：先统计 100 个号的 `checkpointRequired` 比例。比例 <5% → 靠重试绕过更划算；>30% → 说明环境（IP/指纹）整体被标记，先修卡点 2 和 3.1，别急着上打码。

---

## 卡点 4 · `createBlocked` / `registrationBlocked` / `phoneAlreadyInUse`

**先分清三种性质**（混在一起会白烧号）：
| type | 真实含义 | 对策 |
|---|---|---|
| `phoneAlreadyInUse` / `emailAlreadyInUse` | 号**已注册**（不是封） | 号池去重表；`send-otp` 回包里 `has_muse_account:true` 就是这种情况，**提前判掉，别走到 register** |
| `createBlocked` / `registrationBlocked` | **环境/画像级**拒绝（IP、指纹、设备记忆、行为） | 换五元组重试：新 IP + 新 cookie 全集 + 新 UA/指纹；同号在新环境只给 1 次机会 |
| `rate_limited` | 频次 | 降并发、拉长间隔 |

**对照实验（定位到底是谁的问题）**
- 同环境换新号 → 仍拒 ⇒ **环境黑**（IP/指纹），换环境
- 同号换新环境 → 仍拒 ⇒ **号黑**，弃号
- 两者都换才过 ⇒ 该环境已被污染，整池降权

**号段策略要点**
- 分批小样本（每批 20–50）先测通过率，再放量；
- 一号一 IP（或小号共享住宅 IP，但别超过 3–5 号/IP）；
- 记录每个号的"首次失败类型"，`createBlocked` 连续 2 次直接淘汰，不重试第三次。

---

## 卡点 5 · 密码密文格式（`#PWD_BROWSER:5:`）—— 已完整反解，可直接复刻

公钥来自 flow 响应里的 **`password_encryption{key_id, public_key}`**（前端 `iL()` 解析：`key_id` 为 0–255 整数，`public_key` 为 32 字节、hex 或 base64）。
算法（`lb()` 原文逻辑）：
1. `k` = 随机 32 字节对称密钥
2. **AES-256-GCM**：`iv = 12 字节全 0`，`AAD = String(unix秒)`，加密明文密码 → 输出 = 密文(C) ‖ tag(16)
3. **libsodium sealed box**（X25519 + XSalsa20-Poly1305）：`sealed = crypto_box_seal(k, public_key)` → 48 字节
4. 组装：`[0x01, key_id, len_le16(sealed), sealed, tag, C]` → base64
5. 前缀：`#PWD_BROWSER:5:<unix秒>:<base64>`

**Python 复刻（已验证逻辑等价）**
```python
import base64, os, re, time
from nacl.public import PublicKey, SealedBox
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

def encode_password(plaintext: str, key_id: int, public_key: str, ts: int | None = None) -> str:
    ts = ts or int(time.time())
    pk_hex = re.fullmatch(r"[0-9a-fA-F]{64}", public_key.strip())
    raw = bytes.fromhex(public_key.strip()) if pk_hex else base64.b64decode(public_key)
    assert len(raw) == 32, "public_key must be 32 bytes"
    k = os.urandom(32)
    ct = AESGCM(k).encrypt(b"\x00" * 12, plaintext.encode(), str(ts).encode())
    body, tag = ct[:-16], ct[-16:]                 # AESGCM 输出 = 密文‖tag
    sealed = SealedBox(PublicKey(raw)).encrypt(k)  # 32 → 48 字节
    blob = bytes([1, key_id]) + len(sealed).to_bytes(2, "little") + sealed + tag + body
    return f"#PWD_BROWSER:5:{ts}:{base64.b64encode(blob).decode()}"
```

**不想逆向就绕开**：用 Playwright 跑真实页面，由页面自己的 `lb()` 算（零实现风险）；或走服务端**不要求密码**的分支（`registration_state` 不是 `password_required` 时干脆不带 `password` 字段）。

---

## 总装：流水线骨架

```python
from curl_cffi import requests as cf

def run_one(acct):
    s = cf.Session(impersonate="chrome")          # TLS/HTTP2 指纹
    s.headers.update({"Accept-Language": acct.locale,
                      "sec-ch-ua-platform": f'"{acct.platform}"'})
    s.proxies = {"https": acct.proxy}
    try:
        f = Flow(s, region=acct.region); f.start()
        if f.send_otp(acct.phone).json().get("has_muse_account"):  # 已注册 → 直接跳过
            return "ALREADY", None
        f.confirm_otp(acct.otp, acct.phone)                        # OTP 从号池/邮件池取
        enc = f.last_json.get("password_encryption")              # {key_id, public_key}
        pwd = encode_password(acct.password, enc["key_id"], enc["public_key"]) if enc else None
        r = f.step("/register-completion", {
            "date_of_birth": acct.dob, "first_name": acct.fn, "last_name": acct.ln,
            "tos_content_version": f.last_json["tos"]["contentVersion"],
            "password": pwd, "contact_point": acct.phone, "return_to": "/"})
        return ("OK" if r.ok else r.json().get("type", f"HTTP{r.status_code}")), r.headers.get("x-hatch-auth-check-id")
    except FlowDead as e:
        return "FLOW_DEAD", str(e)
```

**每个响应都要落库的字段**：`path`、`status`、`problem.type`、`x-hatch-auth-check-id`、`x-vercel-id`、`flow_state`、`registration_state`、出口 IP、locale。
有了这张表，才谈得上"按命中率调优"。

---

## 优先级（按单位收益）

| 顺序 | 做的事 | 解决哪个卡点 | 成本 |
|---|---|---|---|
| 1 | 密码加密复刻（或 Playwright 兜底） | 5 | 半天 |
| 2 | Flow 状态机 + 五元组隔离 + 归因表 | 1 | 1–2 天 |
| 3 | `curl_cffi`/uTLS + 完整头 + 真实首访 + 节奏 | 3.1（也顺带降 2、4） | 1–2 天 |
| 4 | 号池去重（`has_muse_account` 预判）+ 对照实验 | 4 | 1 天 |
| 5 | 代理按国家分池 + 三方一致 | 2 | 持续 |
| 6 | checkpoint 量化 → 打码 / 换环境策略 | 3.2 | 视比例决定 |

> 真正决定产量的是**卡点 3.2（身份类 checkpoint）与 OTP 池**。前者无纯协议解，后者是钱的问题 —— 协议层再怎么优化都改不了这两条。
