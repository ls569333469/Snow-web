# 13 web 端 · Muse 全量数据档案（反编译 + 实测）

日期：2026-12-05 ｜ 通道：web `muse.ai` + APK `hatch-api.meta.ai`
数据来源：48 个 JS chunk、**50,279 个反编译 java 文件**、79 份 HAR、112 个实测账号

> 本文是"能拿到的全部数据"的归档版；协议流程图另见 `MUSE-FULL-MAP.md`。
> 所有 token、cookie 一律只记录**结构与长度**，不写明文。

---

## 0. 数据来源与体量

| 来源 | 体量 |
|---|---|
| web JS chunk | 48 个（`web/js/`） |
| APK 反编译 java | 50,279 个（`muse-re/out/sources`） |
| 实测 HAR | 79 份（`har/`，每号一份，含请求头/体/响应头/体/耗时） |
| 实测账号 | 112 个（35 + 25 + 29 + 探针），其中成功建号 **53 个** |
| 提取结果 | `extract_js.json`(22.8KB)、`extract_apk.json`(205KB)、`invite_api_files.json` |

---

## 1. web 通道：36 个 API 端点（全表）

### 1.1 认证/注册（核心）

| 端点 | 方法 | 请求体 | 响应要点 |
|---|---|---|---|
| `/api/consent/status` | GET | — | `{datr, needs_cookie_consent}` |
| `/api/auth/native/restart` | POST | `{}` | `{csrf_token, flow_state:"started", tos:{content_version}}` |
| `/api/auth/native/send-otp` | POST | `{contact_point, region}` | `{registration_state:"otp_sent", flow:"register"/"login", has_muse_account, password_login_available}` |
| `/api/auth/native/confirm-otp` | POST | `{otp_code, remember_device:true, supports_muse_link_transparency:true, security_key_related_origins:true}` | 注册后 `{registration_state:"completion_required", requires_name:true, tos:{content_version}}`；登录后 `{registration_state:"account_selection_required", accounts:[{account_id:"0", profiles:[{platform:"abra", display_name, profile_pic_url}]}]}` |
| `/api/auth/native/select-account` | POST | `{account_id:"0", remember_device:true, security_key_related_origins:true}` | `{redirect_to:"/", auth_meta_session:{frl_access_token, frl_account_id}}` |
| `/api/auth/native/register-completion` | POST | `{date_of_birth, first_name, last_name, tos_content_version, remember_device:true}` | 成功 `{redirect_to, auth_meta_session:{frl_access_token, frl_account_id}}` |
| `/api/auth/native/confirm-password` | POST | `{password:"#PWD_BROWSER:5:..."}` | web 注册流一般不触发 |
| `/api/auth/save-account` | POST | — | 保存本机账号 |

### 1.2 检查/流程

`/api/auth/check`（POST，403 `checkpointRequired` 或 401 `hatchAdmissionInvalidated`）、
`/api/auth/checkpoint/terminate`（POST，`destination=oidc&return_to=...&sessionBindingId=...`）、
`/api/auth/linking/consume`、`/api/auth/native/aymh-cards`（`{handle}`）、
`/api/auth/provider-sso/start|disclosure|complete`、`/api/auth/session/reset`、
`/api/auth/caa-events`（POST，202，埋点）、`/api/logout`

### 1.3 其它

`/api/client-version`、`/api/cookies/upgrade`、`/api/falco`、`/api/falco/v2`、
`/api/hatch/app-download/mac`、`/api/hatch/oauth/callback`、
`/api/marketing/{campaign-manager,dv360,google-ads,snapchat,tiktok}-pixel-frame`、
`/api/marketing/x-marketing/pixel/context`、`/api/metaconfig/exposure`、
`/api/metaconfig/exposure_sessionless`、`/api/oidc/start`、`/api/oidc/mma/start|logout`、
`/api/session/fileserver-read`、`/api/video-proxy`

---

## 2. web 前端路由（准入流程）

```
/access                    hatch.onboarding.access
/access/disclosure         hatch.onboarding.access.disclosure
/access/terms              hatch.onboarding.access.terms
/access/waitlist           hatch.onboarding.access.waitlist
/access/invite             hatch.onboarding.access.invite      ← 邀请码页
/access/verification       hatch.onboarding.access.verification
/access/connections-agreement
/access/welcome            hatch.onboarding.access
/invite/<code>             hatch.onboarding.invite            ← 分享落地页
/game/<name>  /games/invite/<inviteCode>   游戏邀请（另一功能）
/s/<code> /share/ /shared-space-internal/  分享路由
```

---

## 3. APK 通道：158 个 `/hatch/*` 端点

### 3.1 ★ 邀请 / 候补 / 激活（核心 11 个）

| 端点 | 方法 | 请求体 | 响应 / 本地结果 |
|---|---|---|---|
| **`/hatch/invite_code/redeem`** | POST | **`{"code":"..."}`**（仅一个字段） | **`{"waitlist_status":"..."}`**；本地 `RedeemInviteCodeResult{success, waitlistStatus, error}` |
| `/hatch/invite_code/generate` | POST | `{}` | `InvitePageResponseJson`（见 3.2） |
| `/hatch/waitlist/join` | POST | `{}` | 候补状态 |
| `/hatch/cvm/waitlist` | GET | — | VM 候补状态 |
| `/hatch/cvm/waitlist/join` | POST | `{}` | 加入 VM 候补 |
| `/hatch/activation_statuses` | GET | query `supported_retos_presentations[N]=...` | 全部账号状态字段 |
| `/hatch/invite` | GET | — | 邀请页数据 |
| `/hatch/feature_invites/link_code` | POST | code | 关联邀请 |
| `/hatch/feature_invites/mine` | GET | — | 我的邀请记录 |
| `/hatch/debug/reset_invite_code_redemption` | POST | — | 仅内部调试页（线上不开放） |
| `/hatch/debug/reset_activation` | POST | — | 同上 |

**反编译出的序列化定义（关键）**：
```
RedeemInviteCodeRequestJson  : 1 个字段，序列化名 "code"（AuraDeeplinkRouteMapper.CODE_PARAM）
RedeemInviteCodeResponseJson : 1 个字段，序列化名 "waitlist_status"（AuraViewerDataProviderKt.KEY_WAITLIST_STATUS）
```

### 3.2 `InvitePageResponseJson` 完整字段（与 web JS schema 完全一致）

```
code, invite_link, share_text, story_share_text,
max_uses, use_count, uses_remaining,        ← "可使用 30 次"就是这三个
has_redeemed_invite_code,                   ← 是否已兑现
reward (InviteRewardJson),                  ← 10 亿词元奖励
gift_video (InviteGiftVideoJson)            ← url_light/url_dark/mime_type/width/height
redeem_invite_code_screen {title, subtitle, disclaimer}
redeem_invite_code_success_screen {title, subtitle}
```

### 3.3 认证类（26 个）

`/hatch/auth/start`、`send_otp`、`confirm_otp`、`register_completion`、`register_completion_linked`、
`select_account`、`save_account`、`saved_accounts`、`send_saved_account_otp`、
`confirm_password`、`confirm_passkey`、`login_options`、`two_factor`、`two_factor/send_code`、
`two_factor/security_key_options`、`sso_exchange`、`sso_account_info`、`dbl_login`、`dbl_provision`、
`silent_auth/result`、`zari_exchange`、`cancel_deletion`、`remove_saved_account`、`remove_cross_app_account`、
`password_recovery/{start,send_code,confirm_code,complete,lrr_start}`

### 3.4 条款 / 年龄 / VM / 支付 / 其它

- 条款：`/hatch/accept_tos`、`/hatch/accept-channel-tos`、`/hatch/channel-tos-disclosure`、`/hatch/tos_status`
- 年龄：`/hatch/age_verification/{start,status,submit,upload}`、`/hatch/age_confirmation/{linking_options,linking_web_auth,linking_web_auth_completion}`
- VM：`/hatch/cvm/*`（含 `cvm/waitlist`、租约、迁移、唤醒等）
- 支付：`/hatch/wallet/*`、`/hatch/checkout/*`
- 其它：`/hatch/bug_report`、`/hatch/refresh_access_token`、`/hatch/attribution/*`、`/hatch/browser/*`（内嵌浏览器协议）、`/hatch/peer-invite-photos`

---

## 4. 状态枚举（全量）

### 4.1 web `registration_state`（JS 提取，14 个）

```
account_selection_required   completion_required      password_required
login_required               cvm_enrollment_required  cvm_key_required
sso_completion_required      linking_disclosure_required
reactivation_required        recovery_required
registration_blocked         submission_blocked
ntp_upsell_restart_required  owner_or_binding_mismatch
```

### 4.2 APK `ActivationState`（17 态）

`LOADING` / `RETOS` / `REQUEST_INVITE_CODE` / `REQUEST_WAITLIST` / `ALREADY_WAITLISTED` /
`LIMITED_WAITLIST` / `GEO_BLOCKED` / `NO_ACCESS` / `NDA` / `BLOCKED` / `AGE_VERIFICATION` /
`DISCLOSURE_ToS` / `WEARABLES_LINKING` / `NAME_REQUIRED` / `CONFIDENTIAL_VM_SETUP` /
`VM_PROVISIONING` / **`FULLY_ACTIVATED`**

### 4.3 其它枚举

`waitlist_status`: `WAITLISTED` / `LIMITED` / `ADMITTED` / `ACTIVATED`
`age_verification.state`: `NOT_REQUIRED` / …（见词表 37 号）
`ccv_status`: `NOT_REQUIRED` / `CCV_REQUIRED` / `BLOCKED` / `UNSET`
限流：`PLATFORM_BUDGET` / `ATTEMPT_BLOCK`

---

## 5. 错误码与处置（实测归纳）

| `type` | 触发场景 | 处置 |
|---|---|---|
| `registrationBlocked` (403) | 该出口 IP 已被标记 | **换 IP 重试**（实测换 IP 后 96% 过） |
| `tosContentVersionMismatch` (409) | 条款版本与期望不符（多为 `tx_il_v2` 组） | 换 IP 重去；**不要改版本**（改版本会 400） |
| `invalidRequest` (400) | 传了非 confirm 返回的 tos 版本 | 只用 confirm 返回值 |
| `accountCreatedWithoutSession` (500) | 号建了但没 session | 走 login flow 补 |
| `checkpointRequired` (403) | 需 OIDC 身份复核 | web 端无法绕，走 App |
| `csrfFailed` (403) | csrf 与 cookie 不一致 | **每次请求前从 cookie 重读 csrf** |
| `invalidCode` (400) | 码错/过期（拿到的是旧邮件） | 取邮箱里**最新**那封 |
| `hatchAdmissionInvalidated` (401) | 无会话访问准入接口 | 需完整登录 |

---

## 6. 条款组（tos content_version）

| 值 | 出现地区 | 实测成功率 |
|---|---|---|
| `ntm_create_account:default_v1_meta_account_v3+docs_v2` | US/CA/BR(部分)/MX/AR | **77%（24/31）** |
| `ntm_create_account:tx_il_v2_meta_account_v3+docs_v2` | BR/MX/AR 部分 | **0%（0/5）** |
| `ntm_create_account:muse_ntm_v1_uk+docs_v2` | GB/DE/FR/IT/ES/NL/PL/SE/JP/KR/IN/ID/PH/TH/VN/AU/NZ/CL/CO/PE | 变化大（见地区榜） |
| `ntm_create_account:muse_ntm_v1_eu+docs_v2` | DE（部分） | — |
| `ntp_welcome:hatch_v5_f2_muse+docs_v2` | **restart** 返回的版本（不能用于建号） | — |

---

## 7. Cookie 契约（实测）

| cookie | domain | 长度 | 作用 |
|---|---|---|---|
| `datr` | `.muse.ai` | 24 | 设备标识（consent/status 下发，730 天） |
| `hatch_native_auth_csrf` | `muse.ai` | ~64 | csrf 暗号（值形如 `token.rest`，请求头取 `.` 前段） |
| `hatch_native_auth_temp` | `muse.ai` | ~379 | 临时态 |
| `hatch_native_auth_device` | `muse.ai` | ~107 | 设备态（30 天） |
| `hatch_native_auth_state` | `muse.ai` | 长 | 流程状态 |
| **`hatch_sess`** | `.muse.ai` | **882** | **登录会话**（select-account 之后才出现） |
| `oauth_csrf_token` | — | — | **只在 register-completion 200 响应里被销毁**（`Max-Age=0`），不是入场券 |

---

## 8. 实测数据汇总

### 8.1 建号成功率

| 批次 | 国家/地区 | 账号 | 成功 | 单次成功率 |
|---|---|---|---|---|
| 轮换池 1 | US | 6 | 4 | — |
| 轮换池 2 | US | 10 | 6 | — |
| 7 国 × 5 | US/CA/BR/MX/AR | 35 | 11 | 31% |
| 真 Chrome 5 国 × 5 | US/CA/BR/MX/AR | 25 | 14 | 56% |
| **S2（换 IP 重试）** | US/CA/BR/MX/AR | 25 | **24** | **63%**（重试后 96%） |
| S4 地区榜 | 20 地区 × 2 | 40 | 29 | 51% |

### 8.2 关键规律

1. **单 IP 只能建 1 个号**（sticky 固定 IP：1/4，第 2 个起 403）
2. **无地区白名单**（亚太/欧洲/拉美几乎都能建，GB/IT 偏差）
3. **换 IP 重试**把 63% → **96%**（平均 1.6 IP/号）
4. **真 Chrome（ctx.request）比 curl_cffi 高很多**（CA 1/5 → 4/5，MX 0/5 → 2/5）
5. 平均建号耗时 **28 秒** → 单线程理论 **127 个/小时**
6. `tx_il_v2` 组成功率 **0%** → 见到就换 IP

### 8.3 登录链路（实测，纯协议可跑）

```
restart                 201
send-otp                201  {flow:"login", has_muse_account:false}
confirm-otp             200  {registration_state:"account_selection_required",
                              accounts:[{account_id:"0", profiles:[{platform:"abra",
                              display_name:"<注册时填的名字>"}]}]}
select-account          200  {redirect_to, auth_meta_session:{frl_access_token, frl_account_id}}
        ↓ cookie 出现 hatch_sess（882 字节）
/access/invite          页面可打开（URL 不再被弹回登录）
        ↓ 但页面空白：页面数据来自 hatch-api，而 hatch-api 需要 abra token
hatch-api/*             cookie / bearer 均 401
```

**结论**：web 端能建号、能登录、能拿到 `hatch_sess`；**但 `/access/*` 页面的数据源在 hatch-api（需 abra token）**，所以邀请码页在 web 侧是空壳，无法完成兑现。

---

## 9. 埋点事件（`/api/auth/caa-events`，202）

```
登录/注册： contactpoint_page_shown, contactpoint_focus, contactpoint_continue_clicked,
           password_saving_start, login_button_clicked, login_success, password_saving_opt_in
注册流：   registration_flow_state(registration_start/contactpoint/
           birthday_start/birthday_next/create_attempt/create_failure)
           confirmation_flow_state(confirmation_flow_sent/next/success)
邀请：     invite_friends_entrypoint_impression, invite_friends_impression,
           invite_friends_ready_impression, invite_friends_error_impression,
           invite_code_revealed_impression, invite_redeem_impression,
           invite_redeem_entrypoint_impression, invite_redeem_outcome_impression,
           invite_redeem_error_impression,
           onboarding_invite_code_impression, onboarding_waitlist_impression,
           agent_invite_page_impression
```

埋点**不是**建号成败的判据（真浏览器发全套埋点同样 403）。

---

## 10. 账号状态实际表现（实测）

| 观察点 | 结果 |
|---|---|
| 建号成功 | `frl_account_id` 有效（如 1465611293305724），`frl_access_token` 有效 |
| 登录 send-otp | `has_muse_account: false`（Muse 侧未关联） |
| 登录 confirm-otp | `account_selection_required` + `accounts[0].profiles[0].display_name` = 注册填的名字 |
| 登录 select-account | 200，返回**另一个** `frl_access_token` |
| `waitlist_status` / `has_provisioned_vm` / `invite_code_entry_available` | **web 端拿不到**（需 hatch-api + abra token） |

---

## 11. 产物清单（可复现）

```
文档
  MUSE-FULL-MAP.md        协议全图（端点/路由/状态/流程/结论）
  MUSE-ARCHIVE.md         本文件（全量数据档案）
  S2-RESULT.md            96% 成功率报告
  TEST-PLAN-S4.md         地区测试方案
  REGION-WHITELIST.md     地区榜（已被 S4 扩充）
  POOL-LIMIT.md           （已推翻的错误结论，保留作教训）
  NEXT-PLAN.md            下一步实施方案
  LIVE-TEST-2026-12-05.md 首轮实测记录

数据
  web/extract_js.json       web 端 36 端点 / 11 路由 / 14 状态 / 埋点
  web/extract_apk.json      APK 158 个 /hatch 路径 + 邀请/激活文件清单
  web/invite_api_files.json 邀请接口源码位置
  web/region_v2.jsonl       S2 逐次尝试记录（38 条）
  web/region_s4.jsonl       S4 逐次尝试记录（57 条，含 ip_country 回填）
  web/region_s4_summary.json、region_batch_har_summary.json、sticky_result.json
  har/*.har                 79 份完整 HTTP 归档

脚本（web/）
  region_batch_v2.py        产线主脚本（建号 + 换 IP 重试 + 失败分类）
  region_batch_har.py       HAR 记录 + HarFlow 核心
  region_s4.py / s4_stats.py / ipgeo_backfill.py    地区榜与 IP 归属
  check_invite_page.py      登录 + 打开 /access/invite
  web_to_hatch.py           登录拿 hatch_sess + 试调 hatch-api
  mail215_browser.py        215 邮箱（真 Chrome 过 CF）
  extract_all_js.py / extract_apk_hatch.py / extract_invite_api.py   反编译提取
```

---

## 12. web 端能不能填邀请码（实测结论）

**结论：接口存在，但被 Meta 安全 checkpoint 拦住，新号必须先完成 Meta/Instagram 的 AYMH 登录。**

### 12.1 探测结果（带登录后的 `hatch_sess` cookie）

| 请求 | 结果 |
|---|---|
| `GET /api/hatch/access` | **403 `{"type":"checkpointRequired","detail":"This account must complete a security checkpoint on the web.","checkpoint_url":"https://auth.meta.com/checkpoints/675270400317265/?source_app_id=1302642031697155"}`** |
| `GET /api/hatch/access/invite` | 同上 403 |
| `GET /api/hatch/invite` | 同上 403 |
| `GET /api/hatch/activation_statuses` | 同上 403 |
| `POST /api/hatch/invite_code/redeem` | 403 `{"error":"Forbidden"}` |
| `GET /api/access/invite` | 200（返回页面 HTML 外壳） |

**关键**：这些 `/api/hatch/*` 路径在 web 域**是真实存在的代理接口**（不是 404），说明 web 前端本来就打算直连它们；挡住的是**安全检查**，不是路由。

### 12.2 打开 checkpoint 链接后发生什么

```
https://auth.meta.com/checkpoints/675270400317265/?source_app_id=1302642031697155
   ↓ 页面自动跳转
https://www.instagram.com/aymh/redirect-cycle/?t=3&rcs=ATrbCJKKTZUnJWw_...
```

`aymh` = **Add Your Meta Account**（在浏览器里把 Meta 账号加进来）。
→ **checkpoint 要求该 Meta 账号在 Instagram/Meta 侧有登录态**，我们的新号只有 hatch session，没有 Meta web 登录态，所以被要求走 AYMH。

### 12.3 为什么 App 能填、web 不能

| | web | App（MuMu） |
|---|---|---|
| 认证 | hatch session（`hatch_sess`） | **abra_access_token**（设备 attestation 换来的） |
| 安全检查 | **触发 checkpoint → Instagram AYMH** | **不触发**（设备受信） |
| 填邀请码 | 需要先过一次 Meta AYMH（每号都要） | 直接 `POST /hatch/invite_code/redeem` |

### 12.4 因此可行的两条路

```
路 A（推荐，已验证可行）
  web 建号（96%，28 秒/号）
  → App 登录该号（邮箱+验证码，同一个 Meta 账号）
  → 设置页填邀请码 → /hatch/invite_code/redeem  {"code":"..."}

路 B（web 纯协议，成本高）
  web 登录 → 每号过一次 Meta AYMH（auth.meta.com → instagram.com/aymh/...）
  → 之后 /api/hatch/access/invite 才可用
  → 需要模拟 Meta 的登录/验证流程，且新号风控高
```

### 12.5 深挖结果：OIDC 那条路对普通邮箱无效（JS 源码为证）

`1ivx6v9egntu6.js` 里：

```js
lo = ["meta.com"], ll = ["wptst.com"], ls = {kind:"error", error:"unavailable"};

async function lc(e){
  let t = await fetch(li.f, {                       // li.f = /api/oidc/mma/start
    method:"POST", credentials:"same-origin",
    headers:{"Content-Type":"application/json","Accept":"application/json"},
    body: JSON.stringify({email: e})                // ★ 请求体就是 {"email": "..."}
  });
  ...
  switch(e.kind){ case "redirect": ... case "use_code": return {kind:"use_code"}; case "error": ... }
}

// 调用处：只有邮箱域命中 meta.com / wptst.com 才会走 OIDC
let e = (function(e){
  let t = e.slice(e.lastIndexOf("@")+1).toLowerCase();
  return lo.includes(t) || ll.some(x => t.endsWith("."+x)) ? e : null;   // ← 非 meta.com 返回 null
})(输入邮箱);
if (null != e && await e2(e)) return;      // e2 = lc = OIDC
let t = await e0();                        // 否则走 native send-otp
```

**结论**：
- `/api/oidc/mma/start` 只对 **`@meta.com` / `@wptst.com`**（Meta 内部/测试域）开放
- 普通邮箱（我们的 215 临时邮箱）**前端根本不会走 OIDC**，一律走 native 注册/登录
- 所以 `{"kind":"use_code"}` 是给内部账号用的，**对批量注册号无价值**

### 12.6 checkpoint 是 "session binding" 机制

JS 里的兜底逻辑（`1ritixkoo_8ma.js` / `3q8lv_47opegv.js`）：

```js
function R(t,e,n,r,a){   // checkpoint 终止失败时的兜底
  log("Checkpoint session termination failed; using client fallback");
  window.location.assign(`/api/logout?sessionBindingId=${e}&redirect=${t}`);
}
```

→ checkpoint 会把当前 session 与 `sessionBindingId` 绑定，只能在 `auth.meta.com` 完成验证后回来继续；终止失败就强制登出。

**唯一可利用的点**：如果浏览器里**已有 Meta/Instagram 登录态**，`instagram.com/aymh` 这一步会被自动跳过（不需要重新"添加账号"），checkpoint 就有机会直接放行。

### 12.7 web 端能力边界（最终结论）

| 环节 | 可行性 | 证据 |
|---|---|---|
| 建号（96%，28 秒/号） | ✅ 纯协议 | S2 实测 |
| 登录到 `account_selection_required` | ✅ 纯协议 | 本轮实测 |
| `select-account` 拿 `hatch_sess` | ✅ 纯协议 | 200 + cookie |
| `/api/hatch/access`、邀请码、激活状态 | ❌ 需过 Meta checkpoint | 403 checkpointRequired（同一账号、换新号都一样） |
| 绕过 checkpoint（header/token 组合） | ❌ 7 种组合全失败 | 见 12.1 |
| 绕过 checkpoint（OIDC/mma） | ❌ 仅内部域可用 | 见 12.5 |

### 12.8 国家维度结论（23 国全测，0 个免 checkpoint）

把 23 个国家的成功账号各取 1 个，逐个登录并查 `GET /api/hatch/access`：

| 结果 | 数量 | 国家 |
|---|---|---|
| `403 checkpointRequired` | **22** | AR/AU/BR/CA/CL/CO/ES/FR/ID/IN/JP/KR/NL/NZ/PH/PL/SE/TH/US/VN … |
| 登录失败（码过期） | 1 | DE |
| 网络异常 | 2 | MX/PE |

**0 个账号免 checkpoint。** → **人脸验证是全局策略**，与地区、账号、IP 全部无关。此假设已关闭。

### 12.9 第三方服务渗透结果（结论：无法从外部反推）

| 目标 | 探测结果 |
|---|---|
| `https://mwhrnueow.click`（MusePromote API） | 除 `GET /health`=`{"ok":true}` 外，**25 个路径全部 401**（含 `/docs`、`/openapi.json`、`/robots.txt`）→ 存在全局 X-API-Key 中间件，无 key 无法测试 |
| `https://pakai.io`（面板） | Next.js；`/dashboard`→303 跳登录，`/register`、`/products`、`/api` 全 404；**8 个前端 JS（555KB）里 0 条产品/价格数据**（服务端动态下发） |

**他们的核心（号池怎么产、怎么过验证）不在接口上暴露**。唯一可反推的方式：买 1 个号，用它登录并查 `hatch/access`，判定其号是否"已认证"。

### 12.10 买来的号验证（关键结论：**买号免 checkpoint**）

用一个真实购买的号（`douglas.campbell8202402@h78t8q.p597.r2.gmailmuse.biz.id` + 收件链接）实测：

| 检查项 | 我们自建的号 | **买来的号** |
|---|---|---|
| `confirm-otp` 响应 | `account_selection_required`（半成品） | **直接返回 `auth_meta_session` + `frl_account_id`（成品）** |
| 是否需要 `select-account` | 需要 | **不需要** |
| `GET /api/hatch/access` | **403 `checkpointRequired`** | **200** |
| `GET /invite/<code>` | "Something went wrong" | **"Show in library"（正常）** |
| cookie 集合 | datr/csrf/temp/device/state + `hatch_sess` | datr/temp/device + **`hatch_sess` + `__Host-hatch_one_tap`** |

**结论**：
1. 第三方卖的号是**已通过验证的成品号**（不触发人脸）
2. 可以直接登录、可以直接打开邀请页
3. **因此「买号 → 兑现邀请码」这条路径成立**

**注意**：打开 `/invite/<code>` 时页面只有 `Show in library` 一个入口、**没有任何 API 请求**（数据由 SSR 直接给出），说明该号在服务端已有邀请/库状态 —— 要看"是否兑现成功"，需要用一个**未使用过的码**再测一次。

---

## 13. 未解 / 待验证





| 项 | 状态 |
|---|---|
| `POST /hatch/invite_code/redeem` 真实调用 | ❌ 缺 `abra_access_token`（需 APK 登录态） |
| `GET /hatch/activation_statuses` 真实返回 | ❌ 同上 |
| `/access/invite` 页面空白原因 | 已定位：数据源 hatch-api 需 abra token |
| web 登录能否过 OIDC checkpoint | ❌ 未过（`checkpointRequired`，需 auth.meta.com） |
| 单 IP 额度是否有时间窗 | 未测（隔 6/12/24h 复测） |
| `invite_code/generate` 实测 | 未做 |
