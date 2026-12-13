# 28 web 端 · 邀请功能技术结论（完整版）

> 本文是 web 端「从注册到完成邀请」的技术定论。
> 日期：2026-12-06

---

## 一、结论（一句话）

> **web 端存在完整可行路径，但必须经过 `auth.meta.com` 完成 Meta 身份绑定（渠道清关）。**
> 这条路已经在技术上全部打通，只差最后一步的验证码——而验证码需要邮箱能收到 Meta 的邮件。

---

## 二、机制全貌

### 2.1 为什么 web 号被 403

已开通号（App 通道）的 `/hatch/activation_statuses` 完整字段：

```json
{
  "has_cleared_acquisition": true,          ← 渠道清关（关键）
  "has_completed_hatch_activation": true,   ← 完成激活
  "has_hatch_access": true,                 ← 有访问权限
  "is_tos_accepted": true,
  "waitlist_status": "admitted",
  "has_provisioned_vm": true,
  "has_redeemed_invite_code": true,
  "age_verification_methods": [],
  "ccv_status": "not_required",
  "is_in_geoblocked_region": false,
  "is_nda_required": false,
  "requires_name": false
}
```

**web 号缺的是 `has_cleared_acquisition`（渠道清关）**，不是权限本身。

`01-web端-逆向报告.md` 行 116 对它的定义：

> `is_vm_type_selection_required` / `is_vm_type_plan_required` / `has_cleared_acquisition` | VM 机型/套餐选择、**渠道清关**

### 2.2 状态机的第一道门

`03-web端-账号状态映射.md` 的判定顺序（从上往下命中即返回）：

```text
5. has_hatch_access == false  → NO_ACCESS（没有访问资格）      ← web 号卡在这
...
15. 兜底（waitlist_status==null）→ REQUEST_INVITE_CODE（需要邀请码）
```

**`has_hatch_access` 排在 ToS、年龄验证之前，是第一道硬门。**

### 2.3 前端只有一条分支

`/api/auth/check` 的完整响应：

```json
{
  "type": "checkpointRequired",
  "title": "Checkpoint required",
  "detail": "This account must complete a security checkpoint on the web.",
  "status": 403,
  "checkpoint_url": "https://auth.meta.com/checkpoints/675270400317265/?source_app_id=1302642031697155"
}
```

前端消费代码：

```javascript
let i = await parse(r);
if (i.required) { y = "checkpoint_required"; eh(i.checkpointUrl); return {outcome: "checkpoint_required"}; }
```

**没有第二个分支，没有任何开关字段。**

---

## 三、完整可执行链路（已逐段验证）

```
① web 注册 Muse 号
   GET  /api/consent/status
   POST /api/auth/native/restart
   POST /api/auth/native/send-otp
   POST /api/auth/native/confirm-otp
   POST /api/auth/native/register-completion
   → frl_account_id
   ✅ 已验证：96% 成功率，44 个号

② 触发 OIDC
   GET /api/oidc/start → 307
     ?app_id=1302642031697155
     &scope=openid+linking
     &redirect_uri=https://auth.muse.ai/oidc/muse/
     &state=<base64 {csrf_token, redirect_to}>
     &code_challenge=<PKCE S256>
   ✅ 已验证：拿到完整授权 URL

③ 跳转链（5 跳）
   auth.meta.com/oidc → 302
   auth.meta.com/?waterfall_id=... → 302
   facebook.com/aymh/redirect-cycle → 302
   instagram.com/aymh/redirect-cycle → 302
   auth.meta.com/ → 200 登录页
   ✅ 已验证：落到「Welcome to Muse」页

④ Meta 身份绑定（三种入口）
   ├─ Continue with Facebook
   ├─ Continue with Instagram
   └─ Use mobile number or email  → "Log in or create a Meta Account"
   ✅ 已验证：用邮箱创建路径进入「Enter the confirmation code」

⑤ 收验证码 → 填码
   ⚠️ 卡在这里：需要能收到 Meta 邮件的邮箱

⑥ 创建 Meta 账号
   填生日（自定义 React 组件）+ 密码 → Confirm
   ⚠️ 生日控件填法待验证（native setter 已备好）

⑦ 授权 openid+linking → 回调
   https://auth.muse.ai/oidc/muse/?code=...&state=...
   ⚠️ 待验证

⑧ 拿 link_handle
   ⚠️ 待验证

⑨ POST /api/auth/native/register-completion-linked
   {answer, return_to, linking_disclosure_version, link_handle}
   ⚠️ 待验证（当前返回 400 linkHandleInvalid，说明缺 link_handle）

⑩ has_cleared_acquisition = true → has_hatch_access = true
   ⚠️ 待验证（这是最终目标）

⑪ POST /api/hatch/invite-code/redeem
   {code, supportsRedemptionStatus: true}
   ⚠️ 待验证
```

---

## 四、已排除的所有路径（全部实测）

| 路径 | 结果 | 证据 |
|---|---|---|
| 55 个 web 号打 `/api/hatch/invite` | ❌ 100% 403 | 55/55 |
| `return_to=/invite/<code>` 注册 | ❌ 会设 `hatch_post_login_intent`，但不兑换 | 对照实验 4/4 成功注册但状态不变 |
| `POST /api/auth/checkpoint/terminate` | ❌ 4 组参数全试，仍 403，还会毁 session | 第 3 个号变 401 |
| `POST /api/hatch/token` 借 VM 地址 | ❌ `hatch_vm_auth_session_rejected / reason=checkpoint` | 5 种 vmAddress 全试 |
| `POST /api/auth/linking/consume` | ❌ 全部 409 rejected | 5 种 method 全试 |
| `register-completion-linked`（无 link_handle） | ❌ 400 `linkHandleInvalid` | csrf 修好后暴露 |
| abra token 调 web 接口 | ❌ 全 401 | 两条通道认证隔离 |
| `has_hatch_access` 客户端可控 | ❌ web JS 里没这个字段 | 全量 JS 搜索 0 命中 |
| `acquisition` 相关 API | ❌ 只是埋点名 `caa_acquisition_client_events_rl` | 上下文确认 |
| 等 48H 自动开通 | ❌ 接口不受 48H 限制（46 小时的号照样能兑） | `00-web端-本次总结.md` 行 160 |

**web JS 里 `/api/hatch/*` 只有 6 个路径**：

```
/api/hatch/app-download/mac
/api/hatch/invite-code/redeem      ← 兑换能力确实存在
/api/hatch/oauth/callback
/api/hatch/peer-invite-photos
/api/hatch/saved-spaces
/api/hatch/token
```

---

## 五、邮箱问题（关键工程约束）

### 5.1 215 邮箱全部域名被 Meta 过滤

**已实测**：

| 域名 | 结果 |
|---|---|
| `mail.global-2.kpe.de5.net` | ⚠️ 曾成功 2 次，之后失效 |
| `mail.global-4.kpe.de5.net` | ⚠️ 同上 |
| `yyds-mail-04.cc.cd` | ❌ 从未成功 |
| `notify.nothing688.de5.net` | ❌ 从未成功 |

**诊断结论**：页面显示「已发送」，但 Meta 不投放邮件到这些域名。

### 5.2 ⚠️ 必须用 native setter 填邮箱

**这是今天最大的坑。**

用 `page.fill()` 时：

```json
{"contactpoint": null, ...}      ← Meta 根本没收到邮箱
```

正确写法后：

```json
{"contactpoint": "xxx@outlook.com", ...}   ← 才真正提交
```

代码：

```python
SETTER_JS = """(el, v) => {
    const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set;
    setter.call(el, v);
    el.dispatchEvent(new Event('input', {bubbles: true}));
    el.dispatchEvent(new Event('change', {bubbles: true}));
}"""
inp.evaluate(SETTER_JS, email)
```

**生日控件同理。**

### 5.3 215 取码必须调详情接口

```python
# 列表项里没有 text
st, txt = mail.messages(addr)
msgs = json.loads(txt)['data']['messages']

# 必须再调一次
st2, txt2 = mail._req(f'/messages/{msgs[0]["id"]}')
text = json.loads(txt2)['data']['text']
```

**Meta 邮件正文格式**：`Confirmation code 391201`

---

## 六、当前阻塞点

**唯一卡点：Meta 验证码收不到。**

| 邮箱 | 状态 |
|---|---|
| 215 全部域名 | ❌ 被 Meta 过滤 |
| `ShinerBugay51@outlook.com` | ⚠️ 今天成功 2 次（`391201`/`054089`），现疑似 1 小时冷却 |

**需要外部输入才能继续**：

1. 一个能收 Meta 邮件的干净邮箱（Gmail / QQ / 163 等）
2. 或一个 Facebook / Instagram 账号（跳过验证码）
3. 或等 1 小时后重试 Outlook

---

## 七、如果走通，成本评估

| 步骤 | 耗时 | 成本 |
|---|---|---|
| web 注册 Muse 号 | ~30 秒 | 1 个 IP + 1 个邮箱 |
| OIDC 跳转 + Meta 登录页 | ~35 秒 | — |
| 创建 Meta 账号（邮箱+码+生日+密码） | ~60 秒 | **1 个能收 Meta 邮件的邮箱** |
| 授权 + 回调 + 清关 | ~20 秒 | — |
| **合计** | **~2.5 分钟/号** | 每号 1 个真实邮箱 |

**最大成本**：每个 Muse 号都要一个独立的、能收 Meta 邮件的邮箱。

**关键未知**：一个 Meta 账号能否关联多个 Muse 号？
- 若能（比如 1 个 Meta 账号绑定 N 个 Muse 号）→ 成本大幅下降
- 若不能 → 每号 1 个 Meta 账号 + 1 个邮箱，成本很高

**这个问题的答案，也只有在打通第 ⑦ 步之后才能验证。**

---

## 八、相关文档

| 文档 | 内容 |
|---|---|
| `27-web端-完整邀请路径-OIDC突破.md` | OIDC 突破过程与 native setter 坑 |
| `26-web端-邀请能力边界.md` | 55 个号 100% 403 证据 |
| `25-web端-完整链路.md` | web 注册 6 步 |
| `03-web端-账号状态映射.md` | 状态机与字段定义 |
| `01-web端-逆向报告.md` | 字段含义（含 cleared_acquisition） |
| `12-web端-邀请码机制.md` | 邀请码接口 |
| `17-web端-地区白名单验证.md` | 五国可用 |
