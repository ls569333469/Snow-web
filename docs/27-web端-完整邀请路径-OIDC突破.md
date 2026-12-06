# 27 web 端 · 从注册到完成邀请的完整路径（OIDC 突破）

> 本文记录 2026-12-06 晚间的关键突破：找到一条**不需要 FB/IG 账号**的 web 端激活路径。
> 日期：2026-12-06

---

## 一、核心结论

> **web 端确实存在从「注册」到「完成邀请」的完整路径，入口是 `GET /api/oidc/start`。**
> 它会跳到 `auth.meta.com` 的 Muse 专用登录页，该页提供三种方式，其中
> **「Use mobile number or email」可以只用邮箱创建一个全新的 Meta 账号**（页面原文：`Log in or create a Meta Account`）。
> 完成授权后走 `scope=openid+linking`，理论上把 Meta 身份关联给 Muse 号，
> `has_muse_account` 变 `true`，`/api/hatch/*` 的 403 checkpointRequired 即可解除。

---

## 二、为什么之前所有路都不通（已实测排除）

| 尝试 | 结果 |
|---|---|
| `return_to=/invite/<code>` 注册 | ✅ 注册成功、会设 `hatch_post_login_intent`，但不兑换，仍 403 |
| `POST /api/auth/checkpoint/terminate` | ❌ 4 组参数全试，access 仍 403，还会把 session 变成 401 |
| `POST /api/hatch/token` 借已开通号的 VM 地址 | ❌ `hatch_vm_auth_session_rejected / reason=checkpoint` |
| `POST /api/auth/linking/consume`（带 `frl_access_token`） | ❌ 全部 409 `{"outcome":"rejected"}` |
| `/access/*` 7 个页面 | ❌ 页面 200（SPA 空壳），背后 API 全 403 |
| 等 48H 自动开通 | ❌ 文档实测：接口不受 48H 限制（46 小时的号照样能兑） |
| 55 个 web 号逐个大 `/api/hatch/invite` | ❌ **100% 403 checkpointRequired** |

**结论**：checkpoint 是 `auth.meta.com` 的外部身份体系，协议层绕不过去，**只能走 OIDC 正规关联**。

---

## 三、OIDC 完整链路（实测）

### 3.1 入口与跳转链

```
GET https://muse.ai/api/oidc/start
  → 307 Location: https://auth.meta.com/oidc
      ?app_id=1302642031697155
      &scope=openid%2Blinking              ← 关联权限
      &response_type=code
      &redirect_uri=https%3A%2F%2Fauth.muse.ai%2Foidc%2Fmuse%2F
      &state=<base64:{"csrf_token":"...","redirect_to":"https://muse.ai/oidc/callback"}>
      &prompt=login
      &code_challenge=<PKCE S256>
      &code_challenge_method=S256

浏览器实际经过 5 跳：
  [1] 302  auth.meta.com/oidc?...
  [2] 302  auth.meta.com/?waterfall_id=<uuid>&redirect_uri=...
  [3] 302  www.facebook.com/aymh/redirect-cycle/?t=3&rcs=...     ← 找已登录 FB 账号
  [4] 302  www.instagram.com/aymh/redirect-cycle/?t=3&rcs=...    ← 找已登录 IG 账号
  [5] 200  auth.meta.com/?waterfall_id=...   ← 落到登录页（约 248 KB）
```

`aymh` = Add Your Meta Account。没有已登录的 FB/IG 时，循环 3 次后停在登录页。

### 3.2 登录页提供三种方式（实测渲染结果）

```
Welcome to Muse
├─ Continue with Facebook
├─ Continue with Instagram
└─ Use mobile number or email        ← 关键：不需要 FB/IG 账号
```

点击「Use mobile number or email」后：

```
Log in or create a Meta Account
Mobile number or email  [输入框]
Continue
```

### 3.3 用邮箱创建 Meta 账号（已实测到倒数第二步）

```
① 输入全新邮箱 → 点 Continue
   → 页面：「Enter the confirmation code」
     「Enter the 6-digit code that was sent to <邮箱>」
     「Look for an email from notification@email.meta.com」

② 收到邮件（215 邮箱实测成功 2 次）
   发件人：Meta <security@account.meta.com>
   主题：Confirm your email for your new Meta account
   正文：Confirmation code 391201        ← 验证码格式

③ 填入验证码 → 点 Continue
   → 页面：「Finish creating your account」
     「We'll create your Meta Account using <邮箱>」
     生日（Month / Day / Year）
     密码
     [ ] Save login info
     「By tapping Confirm, you'll create a Meta account and agree to these terms.」
     [Confirm]

④ 填生日 + 密码 → Confirm → 授权 → 回调 muse.ai/oidc/callback
```

### 3.4 已成功的验证码记录

| 邮箱 | 域名 | 验证码 | 结果 |
|---|---|---|---|
| `a3377tc@mail.global-2.kpe.de5.net` | kpe.de5.net | `391201` | ✅ 收到 |
| `6x3vdrqtx5sq1@mail.global-4.kpe.de5.net` | kpe.de5.net | `054089` | ✅ 收到 |
| `notify.nothing688.de5.net` 系列 | nothing688 | — | ❌ 未收到 |
| `yyds-mail-04.cc.cd` | cc.cd | — | ❌ 未收到（疑似限流） |

**推断**：前两次成功后触发 Meta 发信限流；`nothing688.de5.net` 可能被拉黑。

---

## 四、邮箱相关的关键坑（可复用）

### 4.1 215 邮箱有 309 个可选域名

```
GET {MAIL215_BASE}/domains  → 309 个
建箱时指定：POST /accounts {"domain": "yyds-mail-04.cc.cd"}
```

**yyds 系列（13 个）**：

```
yyds-mail-01.cc.cd ~ yyds-mail-05.cc.cd
yydsyes.ccwu.cc
yyds.lovie.me
yyds.mcmdo.com
yyds.lkberich.online
yyds.mail.13140905.xyz
yydsmail.cckff.ggff.net
mail1yyds.hbkj.eu.cc
mail.xiaolajiaoyyds.com
```

### 4.2 ⚠️ 215 取码必须调详情接口

```python
# 错误做法：列表项里没有 text 字段
st, txt = mail.messages(addr)
msgs = json.loads(txt)['data']['messages']
text = msgs[0].get('text')        # ← 永远是 None

# 正确做法：再调一次 /messages/{id}
mid = msgs[0]['id']
st2, txt2 = mail._req(f'/messages/{mid}')
data = json.loads(txt2)['data']
text = data.get('text', '')
m = re.search(r'[Cc]onfirmation code\s*(\d{6})', text)
```

**列表字段只有**：`id / inbox_id / inboxId / from / to / subject / seen / size / hasAttachments / createdAt`
**正文 `text` / `html` 只在详情接口里。**

---

## 四·补、⚠️ 最关键的坑：Meta 输入框必须用 native setter

**这个 bug 浪费了大量时间，必须记住。**

### 症状

用 `page.fill()` 或 `element.fill()` 填邮箱后：

- 页面正常跳到「Enter the confirmation code」
- 但**永远收不到验证码邮件**
- 换域名、换国家 IP、换邮箱服务全都没用

### 诊断方法

抓 `auth.meta.com/ajax/bz` 的请求体（Meta 的埋点上报）：

**错误时（fill 无效）**：

```json
{"e":"{\"core\":{\"contactpoint\":null,\"event_category\":\"contactpoint_page_interaction\"...}"}
```

**正确时**：

```json
{"e":"{\"core\":{\"contactpoint\":\"ShinerBugay51@outlook.com\",\"event_category\":\"contactpoint_page_interaction\"...}"}
```

**`contactpoint: null` 意味着邮箱根本没进 React 状态，服务端从未发出验证码。**

### 正确写法

```python
SETTER_JS = """(el, v) => {
    const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set;
    setter.call(el, v);
    el.dispatchEvent(new Event('input', {bubbles: true}));
    el.dispatchEvent(new Event('change', {bubbles: true}));
}"""

inp = page.query_selector('input')
inp.click()
inp.evaluate(SETTER_JS, email)     # ← 必须这样
```

填完可以验证：

```python
v = inp.evaluate('e => e.value')   # 确认值真的进去了
```

### 教训

Meta 的 Comet UI（React 受控组件）**不认 DOM 的 value 直接赋值**，
必须走 `HTMLInputElement.prototype` 的 native setter + 手动派发 `input`/`change` 事件。

**同样的坑也存在于生日控件**（Month/Day/Year）。

---

## 五、还差的两步

### 5.1 Meta 发信限流

前 2 次成功，之后连续失败（换域名、换国家都没用）。
**对策**：等待 15~60 分钟后再试；或换一个从未用过的干净 IP 段。

### 5.2 生日控件是自定义 React 组件

实测在「Finish creating your account」页面：

```
<select> 数量: 0
<input type=text/number> 数量: 0
<input type=password> 数量: 1
```

**Month / Day / Year 不是原生表单元素**，是 Meta 的自定义下拉组件（Comet UI）。
需要：
- 点击打开下拉 → 从列表里选
- 或者找到隐藏的原生元素 / React 受控 setter 写入

**待办**：dump 该区域的 `outerHTML`，定位真实可交互节点。

---

## 六、这条路的成本评估

如果走通，每个 Muse 号需要：

| 步骤 | 耗时 | 备注 |
|---|---|---|
| web 注册 Muse 号 | ~30 秒 | 96%，已有产线 |
| OIDC 跳转 + 登录页 | ~35 秒 | 5 跳 |
| 创建 Meta 账号（邮箱+码+生日+密码） | ~60 秒 | 邮箱可复用 215 |
| 授权 + 回调 | ~20 秒 | |
| **合计** | **~2.5 分钟/号** | 比纯注册慢 5 倍 |

**风险**：
- Meta 对「一个 IP 建多个 Meta 账号」的限制未知
- Meta 的验证码发信限流
- 每个 Muse 号绑定一个独立邮箱（不能复用）

---

## 七、相关文档

| 文档 | 内容 |
|---|---|
| `26-web端-邀请能力边界.md` | 55 个号 100% 403 的完整证据 |
| `25-web端-完整链路.md` | web 通道 6 步注册链路 |
| `12-web端-邀请码机制.md` | 邀请码接口与兑换规则 |
| `17-web端-地区白名单验证.md` | US/CA/BR/MX/AR 可用 |
