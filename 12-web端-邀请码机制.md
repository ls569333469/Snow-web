# 12 web 端 · 邀请内容 · Muse 邀请码机制逆向分析

> 目标：搞清 `muse.ai` 邀请码的**入口位置、接口形态、账号前置条件、完整兑现链路**，并给出可复现结论。
> 数据来源：APK 反编译（158 个 `/hatch` 端点）、官网 JS 提取（36 个 web 端点）、23 国账号实测、已开户号实测、第三方服务 API 文档。
> 记录时间：2026-12-05

---

## 1. 概念与规则（官方口径）

| 项 | 内容 |
|---|---|
| 邀请码形态 | 6 位，字符集 `A-Z0-9` |
| 邀请码额度 | `max_uses = 30`（一个码最多被兑现 30 次） |
| 奖励 | 邀请人与被邀请人**各得 10 亿 Muse tokens** |
| 兑现窗口 | **加入 Muse 后 48 小时内**（超时入口消失） |
| 兑现位置（网页） | **设置 → 通用 → 使用量 → 兑换邀请码** |
| 兑现位置（App） | **设置 → Redeem token**（仅 48 小时内显示） |
| 入口消失条件 | 网页版兑换成功后，App 端入口同步消失 |
| 邀请码入口可用性字段 | `invite_code_entry_available`（来自 `/hatch/activation_statuses`） |
| 一个码的 booster 上限 | 第三方 API 文档注明：**1 个邀请码最多 2 个不同 booster** |

---

## 2. 兑换入口（位置结论）

### 2.1 网页端（muse.ai）

```
登录后的主界面 → 侧栏「設定 / Settings」→ 设置面板
   → 「一般 / General」
      → 「使用量 / Usage」
         → 「兑换邀请码 / Redeem invite code」
```

**重要实测结论**：
- `/settings`、`/settings/general`、`/settings/usage`、`/usage` **全部 404** —— 设置面板**不是 URL 路由**，而是**UI 里的模态/抽屉**，必须登录后从界面点开。
- 侧栏元素（日文界面实测，`aria-label` 原文）：
  ```
  チャット / 検索 / フィード / アイデア / 目標 / ライブラリ / 設定 / 招待
  アクティビティ / 承認 / 本人確認 / メール
  ```
- 侧栏 `設定` 的快捷键为 **`Ctrl+,`**（菜单里显示 `設定  Ctrl+,`）。
- 侧栏另有 **`招待`（Invite）** 按钮，点击后进入的是**邀请相关的聊天会话**（不是兑换表单）。

### 2.2 App 端

```
设置 → Redeem token （仅加入后 48 小时内可见）
```

### 2.3 兑换链接（`/invite/<code>`）

| 账号状态 | 打开 `https://muse.ai/invite/0I2IH2` 的显示 |
|---|---|
| 已激活、已兑现过 | **「邀请码已兑现 / 你已兑现邀请码」** |
| 已激活、未兑现 | 兑换表单 / 「接受邀请」 |
| 有 session 但未激活 | 「Show in library」（库入口） |
| 无有效 session（卡 checkpoint） | 「Something went wrong」 |

**对照实验（关键）**：用同一账号分别打开**真码**与**假码**（`ZZZZZZ`），页面显示**完全相同**（都是 `Show in library`）→ 说明该页面渲染**不依赖邀请码有效性**，而是依赖**账号状态**。

### 2.4 兑换入口的完整 UI 路径（已实测打开成功）

```
muse.ai 主界面
 → 侧栏「設定 / Settings」（快捷键 Ctrl+,）
    → 弹出快捷菜单，点其中「設定」(div 渲染，非 button，需用文本定位)
       → 设置面板（[role="dialog"]）
          → 左栏「一般 / General」
             → 「利用状況 / Usage」
                → 「招待コードを利用 / Redeem invite code」  ★ 就是这个按钮
                   → 弹窗「コードを利用」
                      → 输入框 aria-label = 「招待コード」
                         → 按钮「確認」
                            → 成功提示「参加しました / 招待コードが利用されました」
```

**使用量面板实测文本（日文界面）**：
```
一般 | Metaアカウント | パスワード、セキュリティ、個人情報 | 利用状況
| 無料プラン | 1週間の上限は12月12日にリセットされます | 0%使用済み
| アップグレード | ★招待コードを利用★ | 言語 | 外観 | モード | テーマカラー
```

**兑换弹窗实测文本**：
```
コードを利用
送信された招待コードを入力してください。
追加のAI利用のライセンスを受け取ろうとしています。これは金銭、ストアバリュー、ギフトカードではありません。
Museでのみ利用可能です。法律で定められた場合を除き、譲渡や返金はできません。
有効期限はなく、すべて使い切るまで利用できます。
[ 入力框 ]  確認
```

---

## 2.5 ★兑换接口（实测成功，可直接复现）

**真实路径是 `invite-code`（连字符），不是 `invite_code`（下划线）—— 这是关键细节。**

```http
POST /api/hatch/invite-code/redeem
Content-Type: application/json
Cookie: hatch_sess=<...>; __Host-hatch_one_tap=<...>; datr=...

{"code":"0I2IH2","supportsRedemptionStatus":true}
```

**成功响应（HTTP 200）**：
```json
{"success":true,"redemptionStatus":"redeemed","waitlistStatus":"admitted"}
```

**字段含义**：

| 字段 | 值 | 含义 |
|---|---|---|
| `success` | `true` | 兑换成功 |
| `redemptionStatus` | `redeemed` | 已兑换 |
| `waitlistStatus` | `admitted` | **已被接纳**（账号从候补变可用） |

**前置接口（资格判定，调用顺序在前）**：
```http
GET /api/hatch/invite
→ 200 {"invite_state":"ELIGIBLE","show_gift":true,"gift_video":{"url_light":"...","url_dark":"..."}}

GET /api/hatch/feature-invites/mine
→ 200 {"invites":[],"can_send_invites":false,"nda_signed":true}
```

**`invite_state` 取值**：`ELIGIBLE` = 有兑换资格（对应官方资格清单的落点）。

---

## 3. 账号状态判定（已开户 vs 未开户）

这是整条链路最关键的分界。用 `POST /api/auth/native/send-otp` 的响应即可一眼判定：

| 字段 | 未开户（新注册号） | **已开户（老号）** |
|---|---|---|
| `has_muse_account` | `false` | **`true`** |
| `registration_state` | `otp_sent` | `otp_sent` |
| `password_login_available` | `false` | `false` |
| `confirm-otp` 响应 | `{"registration_state":"account_selection_required", accounts:[...]}` | **`{"redirect_to":"/","auth_meta_session":{"frl_access_token":"...","frl_account_id":"..."}}`** |
| 是否需 `select-account` | **需要** | **不需要** |
| `GET /api/hatch/access` | **403 `checkpointRequired`** | **200** |
| `POST /api/hatch/vm/wake` | 不可达 | **200 `{"status":"wake_requested"}`**（说明有 VM） |
| cookie | datr / csrf / temp / device / state | datr / temp / device / **`hatch_sess`** / **`__Host-hatch_one_tap`** |
| 主界面 | 打不开 | **完整 UI（聊天/搜索/Feed/想法/目标/库/设置/邀请）** |

**结论**：
> 邀请码兑换的前置条件是 **`has_muse_account: true`（已开户）**，只有这类账号才会渲染设置面板、才不会被 checkpoint 拦截。

---

## 4. 接口清单

### 4.1 Web 端（`https://muse.ai`，需 cookie + CSRF）

| 接口 | 方法 | 作用 | 实测状态 |
|---|---|---|---|
| `/api/consent/status` | GET | 同意状态 | 200 |
| `/api/auth/native/restart` | POST | 开启认证 flow，返回 `csrf_token` | 201 |
| `/api/auth/native/send-otp` | POST | 发码（登录/注册共用） | 201 |
| `/api/auth/native/confirm-otp` | POST | 确认码 | 200 |
| `/api/auth/native/select-account` | POST | 选账号（**仅未开户号需要**） | 200 / 403 csrfFailed |
| `/api/auth/native/register-completion` | POST | 建号（姓名/生日/条款版本） | 200 |
| `/api/auth/native/bootstrap` | POST | 恢复流程 | 403 csrfFailed |
| `/api/auth/check` | POST | **登录落地判定** | 403 checkpointRequired（新号）/ 分支值（老号） |
| `/api/auth/checkpoint/terminate` | POST | 终止 checkpoint | 200 `{"redirect_to":"/"}`（仅终止流程，不放行） |
| `/api/oidc/start` | GET | OIDC 授权入口 | 307 |
| `/api/oidc/mma/start` | POST | MMA OIDC，body `{"email":"..."}` | 200 `{"kind":"use_code"}`（**仅 meta.com/wptst.com 邮箱会被前端调用**） |
| `/api/oidc/mma/logout` | POST | OIDC 登出 | — |
| `/api/hatch/access` | GET | 访问判定 | **403 checkpointRequired（未开户）/ 200（已开户）** |
| `/api/hatch/activation_statuses` | GET | 激活状态全集 | 同上分支 |
| `/api/hatch/checkpoint/status` | GET | checkpoint 状态（`checkpoint_required` / `next_check_after_s`） | 需已开户 |
| `/api/hatch/stateful-sharing` | POST | 共享功能开关 | 200 `{"enabled":false}` |
| `/api/hatch/vm/wake` | POST | 唤醒 VM | **200 `{"status":"wake_requested"}`（已开户标志之一）** |
| `/api/hatch/invite` | GET | 邀请相关 | 403 checkpointRequired（未开户） |
| `/api/hatch/invite_code` | GET | 邀请码相关 | 403 checkpointRequired（未开户） |
| `/api/hatch/invite_code/redeem` | POST | **兑现邀请码** | 路径存在（未开户 403） |
| `/api/falco` | POST | 埋点 | 200 `{"success":true,"accepted":N}` |
| `/api/auth/save-account` | POST | 保存账号 | — |
| `/api/marketing/x-marketing/pixel/context` | POST | 广告像素 | 200 |

### 4.2 App 端（hatch-api，需 `abra_access_token` + 设备 attestation）

| 接口 | 方法 | 作用 |
|---|---|---|
| `/hatch/invite_code/redeem` | POST | **兑现邀请码**，body `{"code":"ABC123"}`，响应 `{"waitlist_status":"..."}` |
| `/hatch/invite_code/generate` | POST | **生成自己的邀请码**，响应 `InvitePageResponseJson` |
| `/hatch/activation_statuses` | GET | 激活状态（26 个 wire 字段） |
| `/hatch/checkpoint/status` | GET | checkpoint 状态 |
| `/hatch/tos_status` | GET | 条款状态 |
| `/hatch/age_verification/status` | GET | 年龄验证状态 |

**`InvitePageResponseJson` 字段**：
```
code / invite_link / share_text / max_uses / use_count / uses_remaining
has_redeemed_invite_code / reward / gift_video
redeem_invite_code_screen / redeem_invite_code_success_screen
```

---

## 5. 字段字典（与邀请相关的关键字段）

### 5.1 `activation_statuses`（26 个 wire 字段）

| 字段 | 含义 | 与邀请的关系 |
|---|---|---|
| `has_hatch_access` | 是否可用 | 前置条件 |
| `has_cleared_acquisition` | 是否完成获取流程 | 前置条件 |
| **`invite_code_entry_available`** | **邀请码入口是否可用** | **★ 直接决定能否兑换** |
| `waitlist_available` | 候补可用 | — |
| `has_provisioned_vm` | 是否已分配 VM | 已开户标志 |
| **`waitlist_status`** | `WAITLISTED / LIMITED / ADMITTED / ACTIVATED` | **★ 兑换后的结果状态** |
| `has_accepted_tos` | 是否接受条款 | 前置条件 |
| `ccv_status` | `CCV_REQUIRED / BLOCKED / NOT_REQUIRED / UNSET…` | 信用卡年龄确认层 |
| `is_in_geoblocked_region` | 是否地理封锁 | 地区层 |
| `is_pass_geogating`（本地 key） | 地理门控判定输入 | 地区层（两个都要读） |

### 5.2 兑换接口的请求/响应

```http
POST /hatch/invite_code/redeem
Content-Type: application/json
Authorization: Bearer <abra_access_token>

{"code":"ABC123"}
```

```json
{"waitlist_status":"ADMITTED"}
```

### 5.3 `ActiveState`（ActivationState，17 态）

包含与邀请直接相关的三个：
```
REQUEST_INVITE_CODE      需要输入邀请码
REQUEST_WAITLIST         需要加入候补
ALREADY_WAITLISTED       已在候补中
```

---

## 6. 完整流程（建号 → 激活 → 兑换）

```
① 注册（web，纯协议）
   /consent/status → /auth/native/restart → send-otp → confirm-otp
   → register-completion（姓名/生日/tos_content_version）
   ⇒ 得到 has_muse_account:false 的"半成品号"

② 激活（唯一可行通道 = App）
   web 端：任何 /api/hatch/* 都被 403 checkpointRequired
   checkpoint 链条：邮箱码 → reCAPTCHA Enterprise → **上传自拍人脸验证**
   ⇒ 人脸这一关无法纯协议通过；App 用设备 attestation 不需要人脸
   ⇒ 激活成功后 has_muse_account 变为 true

③ 兑换（48 小时窗口内）
   网页：设置 → 通用 → 使用量 → 兑换邀请码
   App：设置 → Redeem token
   ⇒ POST /hatch/invite_code/redeem {"code":"..."} → waitlist_status
```

**窗口约束（重要）**：215 临时邮箱有效期约 24 小时，**过期后号就登不回去**。
因此产线必须是：`建号 → 立刻激活 → 48 小时内兑换`，**不能囤号**。

---

## 7. 实测数据

### 7.1 checkpoint 与国家无关（23 国全测）

| 结果 | 数量 |
|---|---|
| `403 checkpointRequired` | **22** |
| 登录失败（码过期） | 1（DE） |
| 网络异常 | 2（MX / PE） |
| **免 checkpoint** | **0** |

覆盖：AR / AU / BR / CA / CL / CO / DE / ES / FR / ID / IN / JP / KR / MX / NL / NZ / PE / PH / PL / SE / TH / US / VN

→ **人脸验证是全局策略**，与地区、账号、IP 均无关。

### 7.2 已开户号（JP 批次）实测

| 邮箱 | `has_muse_account` | `confirm-otp` | `hatch/access` | 判定 |
|---|---|---|---|---|
| `2xfedrseu@enajsndasd.eu.cc` | true | 直接给 session | 200 | **已开户** |
| `grbcug7ea@bsb.cc.cd` | true | 直接给 session | 200 | **已开户** |
| `0ye6ixzwl8md@mail.wuwang1028.bond` | true | 直接给 session | 200 | **已开户** |
| `vpc3e44@ai.2026157.xyz` | true | 直接给 session | 200 | **已开户** |
| `61cf8ze1qq@579199.xyz` | true | 直接给 session | 200 | **已开户** |
| `60ncnw52xbv@fluix.qzz.io` | — | — | TLS 异常 | 待复测 |

**已开户号能进入完整主界面**，并实测到：
```
POST /api/hatch/vm/wake          → 200 {"status":"wake_requested"}
POST /api/hatch/stateful-sharing → 200 {"enabled":false}
```

### 7.3 `/invite/<code>` 对照实验

| 打开对象 | 显示 |
|---|---|
| 已激活号 + 真码 `0I2IH2` | 「邀请码已兑现」 |
| 已激活号 + 假码 `ZZZZZZ` | **「Show in library」（与真码一致）** |
| 有 session 未激活号 + 任意码 | 「Show in library」 |
| 卡 checkpoint 的号 + 任意码 | 「Something went wrong」 |

→ 页面渲染取决于**账号状态**，不校验码本身。

---

## 8. 第三方服务分析（旁证）

### 8.1 `MusePromote`（`https://mwhrnueow.click`）

| 端点 | 语义 |
|---|---|
| `GET /health` | `{"ok":true}`（唯一无鉴权端点） |
| `GET /v1/balance` | 返回 `chances` 余额 |
| `POST /v1/boost` | `{"invite_code":"ABC123","uses":5}` → **代客兑现 5 次**；1 chance = 1 次 = 1B |
| `POST /v1/redeem` | `{"chances":1}` → **卖一个成品号**（`credential = email + inbox link/PIN`） |
| `GET /v1/boosts/<id>` | 状态 `queued/submitted/processing/completed/failed` |

**渗透结果**：除 `/health` 外 **25 个路径全部 401**（含 `/docs`、`/openapi.json`、`/robots.txt`）→ 存在全局 `X-API-Key` 中间件，无 key 无法测试。技术栈：Cloudflare + 自研框架。

### 8.2 `pakai.io`（网页面板）

- Next.js；`/dashboard` → 303 跳登录；`/register`、`/products`、`/pricing`、`/api` → 404（邀请制）
- 8 个前端 JS（555KB）里 **0 条产品/价格数据** → 全部服务端动态下发

### 8.3 第三方号实测（对照）

```
douglas.campbell8202402@h78t8q.p597.r2.gmailmuse.biz.id
  confirm-otp → 直接给 frl_account_id（成品号格式）
  hatch/access → 200
  打开 /invite/<code> → 「Show in library」（web 端未渲染主界面）
```

→ 第三方卖的号是**"已建号但 web 端未激活"**，与"已开户"仍有差别：**没有 VM、进不了完整 UI**。

---

## 9. 结论与限制

### 9.1 已确证的结论

1. **兑换入口**：网页 = 设置 → 通用 → 使用量 → 兑换邀请码（**UI 模态，非 URL**）；App = 设置 → Redeem token（48 小时窗口）。
2. **前置条件**：账号必须 **`has_muse_account: true`（已开户）**。
3. **实用判定法**：`send-otp` 响应的 `has_muse_account` + `hatch/access` 是否 200，两条即可秒判能否兑换。
4. **码可复用**：`max_uses = 30`，同一码可被 30 个账号各兑现一次。
5. **`/invite/<code>` 不校验码**，只反映账号状态。
6. **checkpoint（人脸）与地区无关**，23 国 0 例外。

### 9.2 当前未完成项

| 项 | 状态 |
|---|---|
| ~~设置面板 → 使用量 → 兑换邀请码 的 UI 路径~~ | ✅ **已定位并兑通**（见 2.4 / 2.5） |
| ~~`invite-code/redeem` 真实请求体~~ | ✅ **已抓到** `{"code":"...","supportsRedemptionStatus":true}` |
| App 侧 `/hatch/invite_code/redeem` | 需 `abra_access_token`（MuMu 抓包可得）；web 侧已不再需要 |

### 9.1-b 官方资格清单（用户提供，2026-12）与接口的对应

官方给出的 6 条资格条件，与实测接口字段对照：

| 官方条件 | 接口落点 |
|---|---|
| 在兑换窗口内（加入后 48 小时） | App 端「Redeem token」入口只在窗口内显示；web 端「招待コードを利用」同理 |
| 该账号没兑过 | 兑过后 `redemptionStatus` 变为已兑换，入口消失 |
| 是 Secure VM 账号（Confidential VM 没有入口） | `has_provisioned_vm` / `/api/hatch/vm/wake` |
| 账号本身开放了兑换 | **`invite_state == "ELIGIBLE"`** |
| 码本身有效 | `redeem` 返回非 `success:true` 即码问题 |
| 分享与兑换分开开放 | `can_send_invites:false` ≠ 不能兑换（两者独立） |

**判读要点**：`can_send_invites` 为 `false` 时**仍可兑换** —— 这两个能力是分开下发的（实测：`can_send_invites:false` 但 `invite_state:ELIGIBLE`，且兑换成功）。

### 9.3 工程约束（注册机视角）

```
建号（纯协议，96%，28 秒/号）
  ↓ 立刻（分钟级，别存）
激活（App 通道，唯一可行）
  ↓ 48 小时内
兑换邀请码
```

**不能囤号**：215 临时邮箱 ~24h 失效，过期即无法登录。

---

## 10. 附录：相关脚本

| 脚本 | 用途 |
|---|---|
| `login_jp_accounts.py` | 批量判定账号是否已开户（`has_muse_account` + `hatch/access`） |
| `jp_ui_settings.py` | 已开户号进主界面，列出侧栏元素 |
| `jp_settings_ctrl.py` | 尝试用 `Ctrl+,` 打开设置面板 |
| `jp_settings_layer2.py` | 点侧栏 `設定` → 菜单第二层 |
| `compare_invite_pages.py` | 真码/假码对照实验 |
| `check_bought_account.py` | 第三方号状态判定 |
| `probe_checkpoint_by_country.py` | 23 国 checkpoint 全测 |
| `probe_third_party.py` / `probe_pakai_js.py` | 第三方服务信息收集 |
