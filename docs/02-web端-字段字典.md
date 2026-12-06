# 02 web 端 · muse.ai 网页端 · 中文解读 + 字段字典

配套：[WEB-VS-APK.md](WEB-VS-APK.md)（英文技术版，含实测记录与请求模板）、[FIELDS-ZH.md](FIELDS-ZH.md)（APK 端字段字典）
数据来源：muse.ai 首页 48 个 JS 分块（`web/js/`）+ 2026-12-05 接口指纹实测

标注：**【实证】** 代码/响应里直接读到；**【推断】** 按命名与上下文推出，样本未明文展开。

---

## Part 1 · 中文解读（网页端到底比 APK 少了什么、多了什么）

### 1.1 两套完全独立的注册栈
- **APK**：打 `hatch-api.meta.ai` 的 `/hatch/auth/*`（CAA 原生栈），带 `Authorization: Bearer <tempToken>`。
- **网页端**：打 **`muse.ai` 自己域名下的短路径**（`POST /register-completion`、`/send-otp`…），靠 **CSRF token + cookie** 认证，不碰 Bearer。
- 结论：**抓 APK 的包去刷网页端没用，反过来也不行**，字段和鉴权是两套。

### 1.2 网页端「一次 flow 只能注册一次」的原因
- 网页端每次认证动作都要带 **`X-Hatch-CSRF-Token`**，这个 token 由 `POST /restart`（`flow_state:"started"`）或 `/bootstrap` 下发 **【实证】**。
- token 同时塞进 cookie **`hatch_native_auth_state`**（`maxAgeSeconds:600`、`httpOnly`、`sameSite:"strict"`）**【实证】**。
- 注册成功 → flow 结束、csrf 作废；再注册只能 `POST /restart` 开新 flow，而服务端会用 `superseded_attempt` / `session_invalid` / `csrfFailed` 把旧的拒掉。
- 所以"网页端默认只能 POST 注册一个"，本质是 **csrf ↔ flow ↔ cookie 三者绑死，600 秒时效，一次性**。

### 1.3 网页端没有的东西（这是它限制更多的根因）
| 缺什么 | APK 有 | 网页端后果 |
|---|---|---|
| `attestation{evidence,proof}` | Keystore 硬件密钥证明 | 无法证明"真机+密钥硬件保护"，风控只能看 IP/cookie/画像 → 更容易 `createBlocked`/`checkpointRequired` |
| `device_id` + **fdid** | 家族设备主键（先 `awaitFamilyDeviceId()`） | 网页端只有 `hatch_native_auth_device` cookie 记"记住设备"，跨浏览器/清 cookie 就断 |
| `os_age_range` | 系统年龄段 | 自填生日成了**唯一**年龄依据，但**判定搬到服务端**（客户端只校验长度 10 位） |
| `completion_handle` | 一次性注册句柄 | 换成 flow_state + cookie，粒度更粗 |

### 1.4 网页端多出来的四道闸
1. **CSRF 头**：`X-Hatch-CSRF-Token`（缺 → 403 `{"error":"Forbidden"}`，已实测）
2. **链路头**：`X-Hatch-Waterfall-Id`（把一次注册的所有请求串起来做风控/归因）
3. **入口标记**：`X-Hatch-Caa-Reg-Entry-Point`（服务端据此判"这次是从哪个入口来的注册"，决定要不要额外验证）
4. **激活来源**：`X-Hatch-Activation-Source`

### 1.5 地区限制在网页端是"按浏览器语言"算的
- JS 里 `new Intl.Locale(navigator.language).region` → 变成 `region` 送进 `send-otp` **【实证】**；
- 服务端返回 **403 + `{"type":"regionNotSupported"}`**，前端专门处理这一支 **【实证】**。
- 也就是说：**改系统语言/浏览器语言就能改 region 判定**，这跟 APK 用户能选国家不同。

### 1.6 密码在网页端必须"加密后提交"
- 明文密码不接受，前端拼成 **`#PWD_BROWSER:5:<keyId>:<base64>`**【实证】，格式（反解自 `lb()`）：
  `字节0 = 版本(1)`、`字节1 = keyId`、`字节2-3 = 密文长度(小端)`、随后密文 + 公钥/盐段，整体 base64。
- 属于 HPKE 一系的混合加密（APK 侧同一套 Rust 库：`hpke`、`opaque-ke`、`x-wing`、`curve25519-dalek`）。
- 所以**脚本直发明文密码 = 必失败**；想复现就要拿服务端下发的 `keyId` 与公钥走加密。

### 1.7 网页端注册就"一个 POST"
`POST /register-completion`（关联 Meta 账号时 `POST /register-completion-linked` + `linking_disclosure_version`）：
一次请求就把 生日 + 可选姓名 + TOS 版本 + 可选密码 + 联系方式 全部交上去，服务端建号。
→ **它不像 APK 那样有 `completion_handle` 多步续传，失败了就得重开 flow。**

### 1.8 风控主要靠 checkpoint（人机/身份复核）
- `GET /api/auth/check` 返回 **403 + `{"type":"checkpointRequired","checkpoint_url":...}`**【实证】；
- 前端把你送去 `/blocked?checkpoint_return=1`，过了再 `POST /api/auth/checkpoint/terminate {destination,return_to,checkpoint_url}` 收尾。

### 1.9 登录态落地分三类（决定你注册完能不能进）
`/api/auth/check` 的分支映射 **【实证】**：`session`→`/`、`entitlement`→`/blocked`、`activation`→`/access`。
即：**注册成功 ≠ 有权限**，还要过 `entitlement`（资格/邀请码/等待列表）与 `activation`（激活：VM、NDA、年龄验证）。

### 1.10 别误读的 `signupsEnabled`
首页 RSC 里 `"signupsEnabled":false` 只是**营销像素（Campaign Manager / DV360 / TikTok / Snapchat / Google Ads）** 的开关，
判据 `(pageViewsEnabled || signupsEnabled) && hasNoKnownConsentBlock` **【实证】**，跟能不能注册无关。

---

## Part 2 · 字段字典

### 2.1 请求头（网页端独有）
| 头 | 中文含义 | 取值/来源 | 缺失后果 |
|---|---|---|---|
| `X-Hatch-CSRF-Token` | 跨站请求伪造令牌，绑定当前认证 flow | `POST /restart` 或 `GET /bootstrap` 返回的 `csrf_token` | **403 `{"error":"Forbidden"}`**（已实测） |
| `X-Hatch-Waterfall-Id` | 本轮注册链路/漏斗 ID | 前端会话生成（`getHatchAuthWaterfallId()`） | 风控归因缺失（一般不硬拒） |
| `X-Hatch-Caa-Reg-Entry-Point` | 注册入口标记（从哪个页面/按钮进来的） | `getHatchAuthClientNameableEntryPoint()` | 服务端判不了入口，可能加验证 |
| `X-Hatch-Activation-Source` | 激活来源（渠道/活动） | `hatchAuthActivationSourceHeaders()` | 归因缺失 |
| `Content-Type` | — | `application/json` | 被拒 |

### 2.2 Cookie（网页端会话载体，全部 600s 级）
| cookie | 属性 | 中文含义 |
|---|---|---|
| `hatch_native_auth_state` | 600s / httpOnly / **sameSite=strict** | **认证 flow 状态**（"一次只能注册一个"的载体） |
| `hatch_native_auth_csrf` | 600s / httpOnly / strict | CSRF 种子 |
| `hatch_native_auth_temp` | 600s / httpOnly / strict | 临时凭据（对齐 APK 的 `tempToken`） |
| `hatch_native_auth_device` | — | 记住设备（网页端的"设备记忆"替代物） |
| `hatch_native_auth_save_login` | — | 保存登录（密码保存勾选） |
| `hatch_native_auth_provider_sso` / `_provider_completion` / `_provider_disclosure` | — | 第三方 SSO（Google 等）流程状态 |
| `hatch_sess` | — | 登录态会话 |
| `hatch_post_login_intent` / `hatch_post_login_oauth_url` | — | 登录后去向 / OAuth 回跳 |
| `hatch_checkpoint_oidc_return` | — | OIDC 的 checkpoint 回跳标记 |
| `oauth_csrf_token` / `oauth_pkce_verifier` | 600s / httpOnly / lax | **OIDC 登录**（跳 `auth.meta.com`）的 CSRF 与 PKCE 校验值 |
| `hatch_optional_tracking_opt_out` | 730 天 / 非 httpOnly | 可选追踪退出（GDPR 用） |

### 2.3 请求字段（按端点）

**`POST /restart`**（拿 csrf 的正规入口）
| 字段 | 含义 |
|---|---|
| `resume` | 是否续传；`false` = 丢弃旧 flow 重开 |

**`POST /send-otp`**
| 字段 | 中文含义 | 说明 |
|---|---|---|
| `contact_point` | 手机号或邮箱 | 注册主键 |
| `region` | 国家/地区（ISO-2） | **来自 `navigator.language`**，不支持则 403 `regionNotSupported` |

**`POST /confirm-otp`**
| 字段 | 含义 |
|---|---|
| `otp_code` | 短信/邮件验证码 |
| `...answerField()` | 当前联系方式以 `answer` 键回传（登录名校验用）【推断：键名 `answer`】 |
| `return_to` | 完成后跳转目标 |
| `supports_muse_link_transparency` | 是否支持"账号关联透明披露" |

**`POST /register-completion`**（网页端建号那一下）
| 字段 | 中文含义 | 说明 |
|---|---|---|
| `date_of_birth` | 生日 `YYYY-MM-DD` | **前端只校验长度 10**，18 岁判定在服务端 |
| `first_name` / `last_name` | 名 / 姓 | 仅服务端要求时带 |
| `tos_content_version` | 条款内容版本 | 服务端校验，不符 → `tosContentVersionMismatch` |
| `password` | 密码（**加密后**） | `#PWD_BROWSER:5:<keyId>:<base64>` |
| `...answerField()` | 当前联系方式 | 同上 |
| `return_to` | 跳转目标 | — |

**`POST /register-completion-linked`**：多 `linking_disclosure_version`（关联披露版本）

**`POST /confirm-password`**：`password`（同 `#PWD_BROWSER:5:` 密文）

**`POST /two-factor`**：`method_id`、`code` 或 `security_key_response`、`...answer`、`return_to`

**`POST /select-account`**：`account_id`、`...remember_device`(`{remember_device:bool}`)、`return_to`

**`POST /recovery-start`**：`contact_point`（可空）

**`POST /cancel-deletion` / `/confirm-passkey` / `/one-tap-login` / `/recovery-complete`**：均带 `remember_device`、`return_to` 等通用字段

**`POST /api/auth/native/aymh-cards`**：`handle`（预填"你可能认识的账号"句柄）

**`POST /api/auth/provider-sso/start`**：`provider`、`completion_id`（随机 UUID）、`caa_reg_entry_point`、`return_to`、`waterfall_id`、`security_key_related_origins[]`

**`POST /api/auth/provider-sso/complete`**：`completion_id`

**`POST /api/auth/linking/consume`**：`frl_access_token`、`method`

**`GET /api/oidc/start`**：无 body，跳 `auth.meta.com`；`/api/oidc/mma/start` 为 Meta 账号中心分支

### 2.4 响应与状态字段

| 字段 | 中文含义 | 取值 |
|---|---|---|
| `flow_state` | **流程状态机** | `started`（新 flow，配 csrf）、`completion`（待完成注册）、`two_factor`、`linking_disclosure` |
| `registration_state` | **注册/登录状态** | `otp_sent`（已发码）、`password_required`（该号必须用密码登录或补密码）、`two_factor_required`、`ntp_upsell`（要问是否加开别的 Meta 账号）、`completion_required`、`linking_disclosure_required` |
| `csrf_token` | 本轮 CSRF token | `/restart`、`/bootstrap` 下发 |
| `has_muse_account` | 该联系方式是否已有 Muse 账号 | `true` → 走登录而非注册 |
| `password_login_available` | 是否可用密码登录 | 影响是否显示密码框 |
| `masked_contact` | 打码后的联系方式 | 展示用 |
| `ntp_upsell_expected` | 预计会弹 NTP 挽留/加推 | 决定注册后去向 |
| `ntp_upsell{...,can_decline}` | 加推内容 + 能否拒绝 | `can_decline=false` 时不能跳过 |
| `flow` | 本次是 `login` 还是 `register` | 决定 UI 与字段 |
| `tos`（`{contentVersion,...}`）/ `hides_tos_clause` | 条款内容与版本 / 是否隐藏条款块 | 版本用于 `tos_content_version` |
| `itemized_consent_screen` | 分项同意页 | 需逐条勾 |
| `disclosure` / `linking_disclosure_version` | 账号关联披露 | 关联 Meta 账号前必过 |
| `auth_meta_session{frl_access_token}` | 已拿到 Meta 家族会话 | 登录成功标志 |
| `redirect_to` / `next_url` / `outcome` | 跳转目标 / 下一步 / 结果（如 `consumed`） | 前端据此导航 |
| `checkpoint_url` | 风控复核页地址 | 配 403 `checkpointRequired` |
| `superseded_saved_account_ids` | 已被顶掉的旧保存账号 | 多账号切换 |
| `show_registration_data_choice` + `meta_accounts[]` | 注册时选择"用哪个 Meta 账号资料" | 多账号用户 |
| `museProfile.name` | Muse 侧显示名 | 预填 |
| `account_id` | 账号选择器里的账号 id | `select-account` 用 |
| `completion_id` | 第三方 SSO 完成标识（UUID） | `provider-sso` 全流程串联 |
| `client_id` / `response_type` / `return_uri` | OIDC 参数 | 跳 `auth.meta.com` |
| `pending_weak` | 弱凭据待处理状态【推断】 | 与 passkey/弱密码策略相关 |
| `rate_limited` | 被限流状态【推断】 | 触发冷却 |
| `ntp_join` / `aymh_login` / `account_selection` / `saved_first` / `login_reactivation` | 各类登录/加入子流程标记 | 埋点与分支 |

### 2.5 错误类型（problem `type`，前端按它决定 UI）
| type | 中文含义 | 处理方式 |
|---|---|---|
| `regionNotSupported` | **地区不支持**（配 403） | 提示换地区 |
| `checkpointRequired` | 需过人机/身份复核 | 跳 `checkpoint_url` |
| `authFlowExpired` | 认证 flow 过期 | 重新 `/restart` |
| `csrfFailed` | CSRF 校验失败 | 必须重新拿 token |
| `session_invalid` | 会话无效 | 重开 |
| `superseded_attempt` | 这次尝试被新的顶掉 | 重开 |
| `tosContentVersionMismatch` | 条款版本不一致 | 重新拉 `contentVersion` 并重勾同意 |
| `recoveryContactRequired` | 需补联系方式才能恢复 | 进恢复流程 |
| `contactPointIsTwoFactorMethod` | 该联系方式是别人的 2FA 手段 | 换联系方式 |
| `invalidTwoFactorState` | 2FA 状态非法 | 重开 2FA |
| `invalidSelection` | 选择非法 | 重选 |
| `invalidRecoveryState` / `invalidResetState` | 恢复/重置状态非法 | 重开 |
| `rate_limited` | 限流 | 等冷却 |
| `reactivation_required` | 账号被停用需重新激活 | 走 reactivation |
| `malformed_response` / `transport_error` | 响应错乱 / 传输错误 | 重试 |
| `auth_error` | 通用认证错误 | 展示文案 |

### 2.6 端点清单 & 术语

**端点**
```
POST /restart | /bootstrap | /send-otp | /confirm-otp | /register-completion
     /register-completion-linked | /confirm-password | /resend-otp | /select-account
     /two-factor | /two-factor-security-key-options | /cancel-deletion | /confirm-passkey
     /one-tap-login | /recovery-start | /recovery-complete
GET/POST /api/auth/check                 （只有 POST 合法）
POST /api/auth/checkpoint/terminate | /api/auth/caa-events | /api/auth/session/reset
POST /api/auth/native/aymh-cards | /api/auth/provider-sso/{start,complete,disclosure}
POST /api/auth/linking/consume | /api/hatch/oauth/callback
GET  /api/oidc/start | /api/oidc/mma/start | POST /api/oidc/mma/logout
GET  /api/client-version | /api/metaconfig/exposure(_sessionless) | /api/consent/status
```

**术语**
| 代号 | 中文含义 |
|---|---|
| **CAA** | Create Account API —— 注册接口族（web 端与 APK 共用这个概念） |
| **flow / flow_state** | 一次认证流程；`started/completion/two_factor/linking_disclosure` |
| **csrf_token** | 一次性跨站令牌，跟 flow 绑定 |
| **`#PWD_BROWSER:5:`** | 浏览器侧密码密文前缀；`5` 为格式版本，后接 keyId 与 base64 密文 |
| **HPKE** | 混合公钥加密（拿服务端公钥加密密码），`opaque-ke`/`x-wing` 同族 |
| **AYMH** | Accounts You May Know（"你可能认识的账号"），`aymh-cards` 接口取卡片 |
| **NTP / NTM** | New To Platform / New To Meta（`ntp_upsell` = 注册后加开其它 Meta 账号的挽留页） |
| **checkpoint** | 风控复核（人机/身份），`checkpoint_url` + `checkpoint/terminate` 收尾 |
| **entitlement** | 资格/权限（对应 APK 激活层的邀请码、等待列表、地区、NDA） |
| **activation** | 激活（VM 租用、姓名补全、年龄验证等门槛） |
| **OIDC / PKCE** | 网页端"Log in"另一条路：跳 `auth.meta.com`，靠 `oauth_csrf_token`+`oauth_pkce_verifier` |
| **DV360 / Campaign Manager pixel** | 营销像素（`signupsEnabled` 属于这里，与注册开关无关） |
| **i2()** | 前端 URL helper：同源相对化 + 追加 `mc_enable/mc_disable/od/atod_token`，**不加路径前缀** |
| **answerField()** | 把当前表单里的联系方式回传（注册/2FA/选账号都会带）【键名推断为 `answer`】 |

---

## Part 3 · 定位口诀

- **① 403 `{"error":"Forbidden"}`** → 缺/错了 `X-Hatch-CSRF-Token`（先 `POST /restart` 拿）或 cookie flow 已过期。
- **② 403 `{"type":"regionNotSupported"}`** → `send-otp` 的 `region` 来自浏览器语言，改语言/环境再试。
- **③ `csrfFailed / authFlowExpired / session_invalid / superseded_attempt`** → flow 已作废，必须重开（这就是"只能注册一个"的直接表现）。
- **④ `tosContentVersionMismatch`** → 先取最新 `tos.contentVersion`，再重勾同意。
- **⑤ 卡在 `/blocked?checkpoint_return=1`** → 过 checkpoint（人机/身份），过后 `POST /api/auth/checkpoint/terminate`。
- **⑥ 注册成功但进不去** → `/api/auth/check` 落到 `entitlement`→`/blocked` 或 `activation`→`/access`，是资格/激活门槛，不是注册失败。
- **⑦ 密码一直失败** → 检查是否使用了 `#PWD_BROWSER:5:<keyId>:<base64>` 密文格式（明文必失败）。

**改包/脚本刷网页端会撞的排序**：
`CSRF+flow 一次性` > `regionNotSupported` > `checkpointRequired` > `createBlocked/registrationBlocked`（服务端黑名单，无 attestation 可依赖） > `tosContentVersionMismatch` > 密码加密格式 > 激活层邀请码/等待列表。
