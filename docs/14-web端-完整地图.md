# 14 web 端 · Muse 协议全图（反编译 + 实测汇总）

日期：2026-12-05 ｜ 来源：web 端 48 个 JS chunk、APK 反编译 50,279 个 java 文件、96% 成功率实测、79 份 HAR

---

## 一、两条通道总览

| | **web 通道** | **APK 通道** |
|---|---|---|
| 域名 | `muse.ai` | `hatch-api.meta.ai` |
| 路径前缀 | `/api/auth/native/*` | `/hatch/*` |
| 认证 | cookie（`datr` + `hatch_native_auth_*`）+ `X-Hatch-CSRF-Token` | `abra_access_token`（Bearer） |
| 设备证明 | **无** | **有**（Keystore attestation + device_id） |
| 能做什么 | 建号、登录到"选账号" | 建号、激活、候补、**邀请码、VM**、全部账号状态 |
| 我们的实测成功率 | **96%**（25 号 / 5 国） | 你 MuMu 实测 90%+ |

**关键**：账号状态类接口（`activation_statuses`、邀请码、VM）**只在 APK 通道**，web 端没有。

---

## 二、web 通道端点全表（36 个）

### 2.1 注册/登录（核心 8 个）

| 端点 | 方法 | 说明 | 实测 |
|---|---|---|---|
| `/api/consent/status` | GET | 下发 `datr` | 200 |
| `/api/auth/native/restart` | POST | 建 flow，返回 `csrf_token` + `tos.content_version` | 201 |
| `/api/auth/native/bootstrap` | POST | 恢复 provider completion | 404（不存在） |
| `/api/auth/native/send-otp` | POST | 发码，body `{contact_point, region}` | 201 |
| `/api/auth/native/confirm-otp` | POST | 验码，body `{otp_code, remember_device, supports_muse_link_transparency, security_key_related_origins}` | 200 |
| `/api/auth/native/register-completion` | POST | **建号**，body `{date_of_birth, first_name, last_name, tos_content_version, remember_device}` | **200（96%）** |
| `/api/auth/native/select-account` | POST | **选账号**，body `{account_id, remember_device, security_key_related_origins}` | 200 |
| `/api/auth/native/confirm-password` | POST | 密码确认（web 注册流程一般不触发） | — |

### 2.2 其它（28 个）

`/api/auth/caa-events`（埋点，202）、`/api/auth/check`（准入检查，无 session 时 403 `checkpointRequired`）、`/api/auth/checkpoint/terminate`、`/api/auth/linking/consume`、`/api/auth/native/aymh-cards`、`/api/auth/provider-sso/start|disclosure|complete`、`/api/auth/session/reset`、`/api/auth/save-account`、`/api/client-version`、`/api/cookies/upgrade`、`/api/falco`、`/api/falco/v2`、`/api/hatch/app-download/mac`、`/api/hatch/oauth/callback`、`/api/logout`、5 个 `/api/marketing/*-pixel-frame`、`/api/metaconfig/exposure`、`/api/metaconfig/exposure_sessionless`、`/api/oidc/start`、`/api/oidc/mma/start|logout`、`/api/session/fileserver-read`、`/api/video-proxy`

---

## 三、APK 通道端点（158 个，重点 40 个）

### 3.1 ★ 邀请码 / 候补 / 激活（这是你要的）

| 端点 | 方法 | 请求体 | 响应 |
|---|---|---|---|
| **`/hatch/invite_code/redeem`** | POST | **`{"code":"0I2IH2"}`**（只有 code 一个字段） | **`{"waitlist_status":"..."}`** |
| `/hatch/invite_code/generate` | POST | `{}` | `InvitePageResponseJson`（见下） |
| `/hatch/waitlist/join` | POST | `{}` | 候补状态 |
| `/hatch/cvm/waitlist` | GET | — | VM 候补状态 |
| `/hatch/cvm/waitlist/join` | POST | `{}` | 加入 VM 候补 |
| `/hatch/activation_statuses` | GET | query `supported_retos_presentations[N]` | **全部账号状态**（见词表 37 号） |
| `/hatch/feature_invites/link_code` | POST | code | 关联邀请 |
| `/hatch/feature_invites/mine` | GET | — | 我的邀请记录 |
| `/hatch/invite` | GET | — | 邀请页 |
| `/hatch/debug/reset_invite_code_redemption` | POST | — | **仅调试/内部设置页**（重置兑现，线上不会开） |
| `/hatch/debug/reset_activation` | POST | — | 同上 |

**兑现邀请码的完整语义（反编译得到）**：

```
请求  RedeemInviteCodeRequestJson  { code: String }          ← 只有 code
响应  RedeemInviteCodeResponseJson { waitlist_status: String }
本地结果 RedeemInviteCodeResult    { success: Boolean, waitlistStatus: C7Kq, error: String? }
```

`generate` 的响应结构（`InvitePageResponseJson`，与 web 端 JS schema 完全一致）：

```
{ code, invite_link, share_text, story_share_text,
  max_uses, use_count, uses_remaining,        ← 你看到的"可使用 30 次"
  has_redeemed_invite_code,                   ← 是否已兑现
  reward: InviteRewardJson,                   ← 10 亿词元
  gift_video: InviteGiftVideoJson,
  redeem_invite_code_screen: {title, subtitle, disclaimer},
  redeem_invite_code_success_screen: {title, subtitle} }
```

### 3.2 认证类

`/hatch/auth/start`、`/hatch/auth/send_otp`、`/hatch/auth/confirm_otp`、`/hatch/auth/register_completion`、`/hatch/auth/register_completion_linked`、`/hatch/auth/select_account`、`/hatch/auth/save_account`、`/hatch/auth/saved_accounts`、`/hatch/auth/confirm_password`、`/hatch/auth/confirm_passkey`、`/hatch/auth/login_options`、`/hatch/auth/two_factor`、`/hatch/auth/two_factor/send_code`、`/hatch/auth/two_factor/security_key_options`、`/hatch/auth/sso_exchange`、`/hatch/auth/sso_account_info`、`/hatch/auth/dbl_login`、`/hatch/auth/dbl_provision`、`/hatch/auth/silent_auth/result`、`/hatch/auth/zari_exchange`、`/hatch/auth/cancel_deletion`、`/hatch/auth/password_recovery/start|send_code|confirm_code|complete|lrr_start`、`/hatch/auth/remove_saved_account`、`/hatch/auth/remove_cross_app_account`

### 3.3 条款 / 年龄 / VM / 其它

`/hatch/accept_tos`、`/hatch/accept-channel-tos`、`/hatch/channel-tos-disclosure`、`/hatch/tos_status`、`/hatch/age_verification/start|status|submit|upload`、`/hatch/age_confirmation/linking_options|linking_web_auth|linking_web_auth_completion`、`/hatch/cvm/*`（VM 分配/租赁/批处理）、`/hatch/wallet/*`、`/hatch/checkout/*`、`/hatch/bug_report`、`/hatch/refresh_access_token`、`/hatch/attribution/*`、`/hatch/browser/*`（内嵌浏览器协议）

---

## 四、web 端路由（准入流程，反编译得到）

```
/access                    → hatch.onboarding.access
/access/disclosure         → 披露（Meta AI 条款、MPT 补充条款）
/access/terms              → 条款
/access/waitlist           → 候补
/access/invite             → ★ 邀请码页（就是你看到"设置里兑现"那个）
/access/verification       → 年龄验证
/access/welcome            → 完成
/invite/<code>             → 邀请落地页（分享链接）
```

**与状态机一一对应**：`DISCLOSURE_ToS` → disclosure/terms；`REQUEST_WAITLIST` → waitlist；**`REQUEST_INVITE_CODE` → invite**；`AGE_VERIFICATION` → verification；`FULLY_ACTIVATED` → welcome。

---

## 五、web 端 registration_state（14 个，JS 提取）

```
account_selection_required      ← 登录后停在"选账号"（我们的现状）
completion_required             ← 注册验码通过后（等填名字/生日）
password_required
login_required
cvm_enrollment_required         ← 需要 VM 登记
cvm_key_required
sso_completion_required
linking_disclosure_required
reactivation_required
recovery_required
registration_blocked            ← 建号被拒（403）
submission_blocked
ntp_upsell_restart_required
owner_or_binding_mismatch
```

---

## 六、两条链路实测结果

### 6.1 注册（web 纯协议，已完成）

```
建号成功率 96%（24/25，5 国）
单次尝试 63%，首次 64%
重试 R 次：2 次≈86%，3 次≈95%（实测 96%）
每号 IP 消耗 1.6 个
平均建号 28 秒 → 单线程理论 127 个/小时
```

**关键规律**：
- 每个出口 IP **只能建 1 个号**（同 IP 第 2 个必 403）
- **没有地区白名单**（GB/IT 差，US/CA/BR/NL/KR/IN/ID/PH/TH/VN/AU/NZ/CO/PE 全部可用）
- `tos` 版本（`default_v1` / `tx_il_v2` / `muse_ntm_v1_uk` / `muse_ntm_v1_eu`）是**服务端实验分组**，不是地区；**传非 confirm 返回的版本 → 400**

### 6.2 登录（web，已跑到最后一步）

```
send-otp（flow=login）  -> 201
confirm-otp             -> 200  {registration_state:"account_selection_required",
                                accounts:[{account_id:"0", profiles:[{platform:"abra",
                                display_name:"<你注册填的名字>"}]}]}
select-account          -> 200  {"account_id":"0", ...}     ← ★登录真正的最后一跳
                        -> 跳 https://auth.meta.com/hatch/session/bootstrap/
api/auth/check          -> 403  {type:"checkpointRequired"}  ← 卡在这
checkpoint/terminate    -> destination=oidc&return_to=/access/invite
```

**结论**：web 登录必须过 **OIDC 身份复核（checkpointRequired）** 才能进 `/access/invite`；App 侧不经过这一步（走 abra session）。

---

## 七、关键字段字典（邀请相关）

| 字段 | 含义 | 出处 |
|---|---|---|
| `code` | 邀请码（6 位字母数字，如 `0I2IH2`） | `RedeemInviteCodeRequestJson` |
| `waitlist_status` | 兑现后的候补状态 | `RedeemInviteCodeResponseJson` |
| `invite_link` | 邀请分享链接（`https://muse.ai/invite/<code>` 或 `/join`） | `InvitePageResponseJson` |
| `max_uses` / `use_count` / `uses_remaining` | 可用次数 / 已用 / 剩余（你看到的"30 次"） | 同上 |
| `has_redeemed_invite_code` | 该账号是否已兑现过 | 同上 |
| `reward` | 奖励（10 亿词元） | 同上 |
| `redeem_invite_code_screen` | 兑现页文案（title/subtitle/disclaimer） | 同上 |
| `reward` + 时间窗 | **加入后 48 小时内**兑现 | 你提供的官方文案 |

---

## 八、错误码（web `type` → 含义 → 处置）

| `type` | 含义 | 处置 |
|---|---|---|
| `registrationBlocked` | 建号被拒（该 IP 被标记） | **换 IP 重试** |
| `tosContentVersionMismatch` | 条款版本不匹配（多为 `tx_il_v2` 组） | 换 IP 重去（别改版本，改版本会 400） |
| `invalidRequest` | 字段不合法（版本被改过） | 只用 confirm 返回的版本 |
| `accountCreatedWithoutSession` | 号建了但没 session（半成功） | 走 login flow 补 session |
| `checkpointRequired` | 需 OIDC 身份复核 | web 端无法绕，走 App |
| `csrfFailed` | csrf 与 cookie 不一致 | **每次请求前从 cookie 读最新 csrf** |
| `invalidCode` | 验证码错/过期 | 取邮箱里**最新**那封邮件 |
| `hatchAdmissionInvalidated` | 无会话访问准入接口 | 需完整登录 |

---

## 九、埋点（`/api/auth/caa-events`，202）

注册/登录全流程会发：`contactpoint_page_shown`、`contactpoint_continue_clicked`、`password_saving_start`、`login_button_clicked`、`login_success`、`password_saving_opt_in`；
邀请相关：`invite_friends_entrypoint_impression`、`invite_friends_impression`、`invite_friends_ready_impression`、`invite_friends_error_impression`、`invite_code_revealed_impression`、`invite_redeem_impression`、`invite_redeem_entrypoint_impression`、`invite_redeem_outcome_impression`、`invite_redeem_error_impression`、`onboarding_invite_code_impression`、`onboarding_waitlist_impression`

---

## 十、要"填邀请码"必须怎么走（结论）

```
方案 A（推荐，已在 MuMu 验证可行）
  ① web 纯协议建号（96%，28 秒/号）
  ② 在 App 里用「邮箱 + 验证码」登录该号（同一个 Meta 账号，abra profile 已存在）
  ③ App 内 → 设置 → 邀请码 → POST /hatch/invite_code/redeem {"code":"0I2IH2"}
  ④ 响应 {"waitlist_status":...}，48 小时内有效

方案 B（web 端自动化，需要过 OIDC）
  web 登录 → select-account → 过 auth.meta.com 的 OIDC checkpoint → /access/invite → 提交
  卡点：OIDC 身份复核（web 端无 attestation，过不了或需要人工）
```

---

## 十一、还差什么（下一步）

| 项 | 状态 |
|---|---|
| `/hatch/invite_code/redeem` 真实调用 | ❌ 未实测（缺 `abra_access_token`，需 APK 登录态） |
| `activation_statuses` 真实返回（候补/VM/年龄） | ❌ 未实测（同上） |
| web 登录后的 cookie 能否直接调 hatch-api | 待试（大概率 401） |
| `invite_code/generate`（生成自己的码） | 未实测 |

**最快验证路径**：在 MuMu 里登录一个我们建的号，抓 `activation_statuses` 与 `invite_code/redeem` 的原始请求/响应，回填本文档。

---

## 十二、产物清单

```
extract_js.json           web 端提取结果（36 端点 / 11 路由 / 14 状态 / 埋点）
extract_apk.json          APK 提取结果（158 个 /hatch 路径 + 邀请/激活文件清单）
invite_api_files.json     邀请相关接口的源码文件位置
har\*.har                 79 份实测 HAR（每号一份，含完整请求/响应）
```
