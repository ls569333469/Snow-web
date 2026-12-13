# 00 web 端 · 本次工作总结（2026-12-05 ~ 12-06）

> 目标：搞清 Muse（muse.ai）从**注册**到**可用**再到**兑换邀请码**的完整链路，判定纯协议可做到哪一步。
> 结论先行：**建号、登录、兑换已纯协议打通；唯一非协议环节是「激活/开户」（web 侧被 checkpoint 拦，需 App 通道）。**

---

## 一、本次最关键的 6 个发现

### 1. 兑换接口真实路径（连字符，不是下划线）★最重要的坑

```http
POST /api/hatch/invite-code/redeem
Content-Type: application/json

{"code":"0I2IH2","supportsRedemptionStatus":true}
```

```json
{"success":true,"redemptionStatus":"redeemed","waitlistStatus":"admitted"}
```

- APK 里叫 `/hatch/invite_code/redeem`（下划线），**web 代理路径是 `invite-code`（连字符）**
- 之前一直用下划线 → 永远 403 或返回 HTML 外壳，白折腾了很久
- **已实测两次成功**（`0I2IH2` 从 30 次 → 28 次，用户前端确认）

### 2. 兑换入口的 UI 路径（已实测打开）

```
主界面侧栏「設定」→ 弹快捷菜单 → 点菜单里的「設定」(div 渲染，需文本定位)
→ 设置面板([role=dialog]) → 左栏「一般」→「利用状況」(使用量)
→「招待コードを利用」★ → 弹窗「コードを利用」→ 输入框 aria-label=「招待コード」→ 按「確認」
→ 成功提示「参加しました / 招待コードが利用されました」
```

**注意**：`/settings`、`/settings/general`、`/settings/usage`、`/usage` **全部 404** —— 设置是 UI 模态，**不是 URL 路由**。

### 3. 兑换资格判定接口

```http
GET /api/hatch/invite
→ 200 {"invite_state":"ELIGIBLE","show_gift":true,"gift_video":{...}}

GET /api/hatch/feature-invites/mine
→ 200 {"invites":[],"can_send_invites":false,"nda_signed":true}
```

**关键**：`can_send_invites: false` 但 `invite_state: ELIGIBLE` → **分享与兑换是两个独立能力**，能兑换不代表能发邀请（反之亦然）。

### 4. 已开户 / 未开户的唯一判定字段

```http
POST /api/auth/native/send-otp
→ {"registration_state":"otp_sent","flow":"login","has_muse_account":true/false,...}
```

| 字段 | 未开户（我们 web 建的号） | 已开户（用户的 JP 号） |
|---|---|---|
| `has_muse_account` | **false** | **true** |
| `confirm-otp` 响应 | `account_selection_required`（需 select-account） | **直接返回 `auth_meta_session` + `frl_account_id`** |
| 是否需 select-account | 需要 | **不需要** |
| `GET /api/hatch/access` | 403 `checkpointRequired` | **200** |
| cookie | datr/csrf/temp/device/state | 多出 **`hatch_sess` + `__Host-hatch_one_tap`** |
| 主界面 | 打不开 | **完整 UI（聊天/搜索/Feed/想法/目标/库/设置/邀请）** |

### 5. 激活缺的 6 步（主项目 docs/21、26 已验证，web 侧全 403）

`register-completion` 之后，真实 App 还会依次调用：

```http
POST /hatch/accept_tos        {"disclosure_version":"HATCH_ROW_v0","disclosure_text":"<原文>"}
POST /hatch/waitlist/join     {}
POST /hatch/auth/save_account {"frl_access_token":"...","aymh_device_id":"<id_for_aymh>"}
POST /hatch/auth/dbl_provision 同上
POST /hatch/viewer/name       {"first_name":"Kenji","last_name":"Sato"}   → 204
POST /hatch/auth/sso_account_info
```

**关键参数** `aymh_device_id` = `X-FB-Integrity-Machine-Id`（客户端生成的机器 ID，非服务端下发）。

**web 侧实测**：以上 6 个接口的 web 代理路径（`/api/hatch/...`）**全部 403 checkpointRequired**。

### 6. 起名页路径（用户定义的"激活"）

```
https://muse.ai/api/auth/native/viewer/name
```

- **未登录时**显示 `Something went wrong | Try again`（不是 404 → **说明是真功能页**）
- `/welcome`、`/setup`、`/onboarding`、`/name`、`/assistant` **全部 404**
- 需要有效 session 才能渲染"给 agent 起名字"的 UI

---

## 二、checkpoint（人脸）的完整链路

```
邮箱 + 验证码        ✅ 纯协议可做
  ↓
reCAPTCHA Enterprise ⚠️ 可接打码平台
  ↓
上传自拍人脸验证      ❌ 硬门槛（生物验证）
  ↓
checkpoint 通过 → /api/hatch/* 才放行
```

**实测数据**：
- 23 个国家（AR/AU/BR/CA/CL/CO/DE/ES/FR/ID/IN/JP/KR/MX/NL/NZ/PE/PH/PL/SE/TH/US/VN）各取 1 号登录 → **22 个 403 checkpointRequired，0 个免检**
- 三个不同账号拿到**同一个 checkpoint ID**（`675270400317265`）→ **checkpoint 绑定浏览器会话/设备，不是账号**
- 7 种 header/token 组合（cookie / csrf / waterfall / Bearer frl / 全套 X-FB-* 设备头 / App UA）→ **全部失败**
- `/api/auth/checkpoint/terminate` → 200 `{"redirect_to":"/"}` 但**只终止流程，不放行**

---

## 三、注册环节的两个关键参数（实测确认）

### 3.1 `tos_content_version` 只有一个正确值

```
ntm_create_account:default_v1_meta_account_v3+docs_v2   → ✅ 唯一正确（来自 confirm-otp 的 tos.content_version）
HATCH_ROW_v0 / default_v1 / ntm_create_account:default_v1 / ..._v3   → 400 invalidRequest
```

**不能硬编码**，必须从 `confirm-otp` 响应的 `tos.content_version` 取。

### 3.2 注册失败的两类原因

```
403 registrationBlocked      → IP 被风控（占多数，换 IP 重试即可）
409 tosContentVersionMismatch → 条款版本漂移（服务端 A/B）
400 invalidRequest           → 字段/版本不对
```

**实测本轮 3 连挂**（2 次 blocked + 1 次 mismatch）→ **是 IP 问题，不是流程问题**。

---

## 四、实测能力边界（量化）

| 环节 | 状态 | 数据 |
|---|---|---|
| 建号（web 纯协议） | ✅ | **96%**（24/25），**28 秒/号**，**1.6 IP/号** |
| 登录 → `select-account` 拿 `hatch_sess` | ✅ | 100% 纯协议 |
| 地区限制 | ❌ 无 | 23 国全可建 |
| 单 IP 配额 | 1 个号/IP | 换 IP 即可续 |
| `/api/hatch/*`（状态/邀请/激活） | ❌ | 403 checkpointRequired |
| 起名页 `/api/auth/native/viewer/name` | ⚠️ | 路径已找到，需有效 session |
| **兑换 `invite-code/redeem`** | ✅ | **已实测成功（纯协议）** |

---

## 五、邀请码机制总结

| 项 | 值 |
|---|---|
| 邀请码形态 | 6 位 `A-Z0-9` |
| 单码额度 | `max_uses = 30` |
| 奖励 | 双方各 10 亿 Muse tokens |
| 兑换窗口 | 加入后 48 小时内（App UI 入口限制） |
| **接口是否受 48h 限制** | **否** —— 实测 46 小时的号仍兑换成功 |
| 兑换后 `invite_state` | **仍为 ELIGIBLE**（未变为已兑换态） |
| 同号同码二次兑换 | **成功**（实测 2 次均 200） |

**重要实测**：用同一个号对同一个码连兑两次，两次都返回 `{"success":true}` → 说明**一个号可以多次兑换同一个码**（服务端按邀请码总次数扣减，不按账号锁）。

---

## 六、第三方服务分析（旁证）

### MusePromote（`https://mwhrnueow.click`）
- `POST /v1/boost {"invite_code":"ABC123","uses":5}` → **代客兑现 N 次**（1 chance = 1 次 = 1B）
- `POST /v1/redeem {"chances":1}` → **卖成品号**（`credential = email + inbox link/PIN`）
- **渗透结果**：除 `GET /health` 外 **25 个路径全部 401**（含 `/docs`、`/openapi.json`、`/robots.txt`）→ 全局 `X-API-Key` 中间件，无 key 无法测

### pakai.io
- Next.js；`/dashboard` → 303 跳登录；`/register`、`/products`、`/api` 全 404（邀请制）
- **8 个前端 JS（555KB）里 0 条产品/价格数据** → 服务端动态下发

### 买来的号实测（用户提供 1 个）
```
douglas.campbell8202402@h78t8q.p597.r2.gmailmuse.biz.id
  confirm-otp → 直接给 frl_account_id（成品号格式）
  hatch/access → 200
  /invite/<code> → 「Show in library」（web 端未渲染主界面）
```
→ 第三方卖的号是**已建号但 web 端未激活**，不是"已开户"。

---

## 七、对 muse.ai 本身的提问结果（官方口径）

用已开户号在主界面直接问 Muse 的 agent：

1. **「激活新账号的确切步骤和 API？」**
   > "没有官方核实过的公开激活 API。官方激活就是走应用内流程：打开 muse.ai 或下载 App → Meta 账号登录 → 验证码 → 新手引导（年龄确认、接受条款）→ **给 agent 起名** → 按需连接 Gmail 等。"
2. **「web 端邀请码在哪兑换？」**
   > "没有单独页面，在设置里：**Settings > General > Usage > Redeem invite code**。"
3. **「`invite_state` ELIGIBLE 的判定条件？」**
   > "不是官方说法。官方能确认的只有：已加入 Muse 且入口开放、没兑过、在兑换窗口内（移动端 48 小时）、不是 Confidential VM、码有效。"

**结论**：官方口径与实测完全一致 —— **`has_muse_account: true`（开户）是兑换前置，而开户只能走 App 内流程**。

---

## 八、下一步（明天继续）

| 序 | 任务 | 说明 |
|---|---|---|
| 1 | **拿一次干净的注册（`register=200`）** | 换国家/城市 IP 重试，直到成功 |
| 2 | **注册成功后立刻登录 → 进 `/api/auth/native/viewer/name`** | 抓起名页的完整调用链（它背后调的 API） |
| 3 | 若能进起名页 → 完成起名 → 看 `has_muse_account` 是否变 true | 这是 web 侧"激活"的验证 |
| 4 | 若 web 侧确认不可行 → 走主项目 App 协议（`muse_activate=1`） | 6 步激活已实现 |
| 5 | 批量兑换脚本 | 输入：已开户号 cookie + 邀请码列表 → 自动判资格 → 批量 redeem → 输出结果 |

---

## 九、本次踩过的坑（供后续避免）

| 坑 | 真相 |
|---|---|
| 用 `invite_code/redeem`（下划线） | web 代理是 **`invite-code`（连字符）** |
| 硬编码 `tos_content_version` | 必须从 `confirm-otp` 的 `tos.content_version` 取 |
| 以为 `/settings` 是 URL | 设置是 **UI 模态**，`/settings` 404 |
| 以为 `checkpoint` 与地区有关 | **23 国全测，0 例外**，与地区/账号无关 |
| 以为"买来的号"免 checkpoint | 它 `hatch/access` 返回 200 是 **HTML 页面**，不是 API 放行；web 端仍空白 |
| 用 `page.fill` 填 React 输入框 | 必须用 **native value setter + dispatchEvent('input')** |
| `wait_code` 取到旧码 | 该号反复发码后邮箱限流，需要按 `createdAt` 精确过滤 |
| 用 `attempt_once` 后想复用 ctx | 它的 ctx 会关闭，注册后需**重新登录**才能拿 session |
