# 01 web 端 · muse.apk 逆向分析：注册路径调用 + 完成注册的限制

样本：`C:\Users\ls569\Downloads\muse.apk`（64,099,167 B）
- 包名 `com.facebook.aura`，versionCode `1062301896`，versionName `18.0.0.8.161`
- 内部代号 **hatch**（Meta 的 Muse / Meta AI 客户端；代码里出现 `Muse`、`MuseLink`、`lobster-native-auth-*`）
- API host：`https://hatch-api.meta.ai`（另有 `https://muse.ai/api/hatch/...` 的图片/内容接口）
- 反编译：jadx 1.5.7（35,841 个类，747 个类反编译告警，不影响结论）
- 反编译产物：`muse-re/out/sources`，字符串表：`muse-re/strings_all.txt`

> 结论速览：账号注册走 **`/hatch/auth/start → send_otp → confirm_otp → register_completion`** 四步，
> 注册完成前必须过 **18 岁生日校验 + OTP + TOS 版本 + 硬件密钥证明(Keystore attestation) + 设备指纹**；
> 注册完成后还有一道独立门槛 **`/hatch/activation_statuses`**（地区封锁 / 邀请码 / 等待列表 / NDA / 年龄验证 / VM 租用）。

---

## 1. 注册路径调用链（账号注册 / CAA）

统一封装：`HatchAuthApi`（`com/facebook/aura/auth/login/nativeflow/HatchAuthApi.java`）
路径常量：`StefiHatchPath`（`com/facebook/aura/network/api/StefiHatchPath.java`）
所有请求先 `AuraFamilyDeviceId.awaitFamilyDeviceId()`（必须拿到家族设备 ID），再
`HatchAuthClient.post(path, body, tempToken, flag)`；鉴权头为 `Authorization: Bearer <token>`
（`network/tigon/AuraTigonHttpClient.java:62,408`、`network/http/HatchHttpApi.java:551,676`）。

### 1.1 步骤与请求体（全部来自序列化模型，字段名为线上 wire 名）

| # | 方法 & 路径 | 请求体字段 | 响应关键字段 | 证据 |
|---|---|---|---|---|
| 0 | — | `AuraFamilyDeviceId.awaitFamilyDeviceId()` 必须就绪 | fdid | `HatchAuthApi.java:80-107` |
| 1 | POST `/hatch/auth/start` | `id_for_aymh`(可选), `device_id`, `waterfall_id` | `access_token`(临时), `id_for_aymh` | `AuthStartRequestJson.java`, `AuthStartResponseJson.java` |
| 2 | POST `/hatch/auth/send_otp` | `auth_state`, `contact_point`(手机/邮箱), `region`, `registration_source`, `device_id`, `waterfall_id`, `silent_auth_capability`, `supported_landing_presentations[]`, `supports_meta_two_factor`, `supports_ntp_upsell_account_choice`, `supports_xapp_two_factor_ntp_upsell` | `auth_state`, `flow`, `registration_state`, `has_muse_account`, `password_login_available`, `ntp_source_app`, `password_copy`, `silent_auth` | `AuthSendOtpRequestJson.java` / `AuthSendOtpResponseJson.java` |
| 3 | POST `/hatch/auth/confirm_otp` | `auth_state`, `device_id`, `otp_code`, `waterfall_id`, `supported_disclosure_presentations[]`, `supported_ntp_upsell_disclosure_presentations[]`, `supports_account_selection`, `supports_inactive_account_labels`, `supports_muse_link_transparency`, `supports_reactivation` | 完整 `AuthCredentialsJson`（见 1.2） | `AuthConfirmOtpRequestJson.java`、`AuthCredentialsJson.java` |
| 4 | POST `/hatch/auth/register_completion`（关联 Meta 账号时用 `.../register_completion_linked`） | `completion_handle`, `contact_point`, `region`, `date_of_birth`(YYYY-MM-DD), `first_name`, `last_name`, `password`, `tos_content_version`, `device_id`, `waterfall_id`, `attestation{evidence,proof,errors,request_id}`, `os_age_range` | `abra_access_token`, `abra_user_id`, `frl_access_token`, `frl_account_id`, `refresh_token` | `HatchAuthApi$registerCompletion$2.java:180,292`、`AuthRegisterCompletionRequestJson.java`、`AuthRegisterCompletionResponseJson.java` |
| 5 | POST `/hatch/accept_tos`、`/hatch/tos_status`（TOS 版本校验与接受） | 见 `StefiHatchPath` | — | `StefiHatchPath`、`HatchReTosRepository.java:73` |

注册状态机（服务端驱动，客户端只是跟着走）：
`pending_contact_point → confirm_contact_point → name_completion → linking_disclosure_required → confirmed`
（`NativeLoginViewModel.java` 常量 `REGISTRATION_STATE_*`）

### 1.2 `register_completion` 之前必须拿到的上下文（`AuthCredentialsJson`）
`registration_state`, `completion_handle`, `requires_birthday`, `requires_name`, `requires_consent`,
`itemized_consent`(分项同意), `tos`(TOS 内容与版本), `attestation_request{challenge,key_alias,request_id}`,
`os_age_collection`(是否要求 OS 年龄区间), `ntp_upsell`, `disclosure_presentation`,
`account_selection_challenge`, `two_factor_challenge`, `checkpoint_challenge`, `reactivation_challenge`,
`abra_* / frl_* / refresh_token`。

提交入口：`NativeLoginViewModel.completeRegistration()`（行 7993-8044）→
`NativeLoginViewModel$onBirthdayContinueClicked` 收集生日/姓名/密码 → `registerCompletion(...)`。

### 1.3 另一条“注册”路径：CVM 环境注册（不是账号注册）
`/hatch/vesta-auth/begin-register` 与 `/hatch/vesta-auth/finish-register`
（`X/D9N.java:80`、`X/D9M.java:45`，走 `ConfidentialVmRepository`/`AuraVestaStefiTransport`），
另有 `/hatch/vesta-auth/user-info`、`/hatch/vesta-auth/begin-login|finish-login`、`/usdid/register`
（`X/C5140Fjt.java:278`，`AuraUsdidStefiTransport`）。这是每账号的保密 VM 环境（CVM）注册/登录，与账号创建分开。

---

## 2. 完成注册的限制（三层，全部有代码证据）

### A. 客户端硬限制（改包/脚本刷注册会直接撞这些）
1. **年龄 ≥ 18**
   - `NativeLoginBirthdayKt`：`MINIMUM_AGE_YEARS = 18`；生日输入为 `MMDDYYYY` 8 位数字
     （`birthdayDigitsToLocalDate`），解析成 ISO `YYYY-MM-DD` 提交。
   - 日期非法/晚于今天 → `INVALID_DATE`；不满 18 → `UNDERAGE` → 弹 `ACCOUNT_NOT_CREATED_DIALOG`
     （`NativeLoginViewModel.java:15346-15366`、`8729`）。
   - **连续 2 次未满 18** → 本地写计数 `InvalidBirthdayCountCategory`（`AuraMetaFRLSecureTokenStore`），
     之后 `isInvalidAgeBlocked()` 返回 true，**12 小时**（`INVALID_AGE_BLOCK_DURATION_MILLIS = 43200000`）内
     所有创建入口被 `enforceAccountCreationAgeGate()` 直接拦死（行 16241-16247）。
2. **OTP 先行**：必须先用 `contact_point`（手机号/邮箱）发码并 `confirm_otp` 成功，拿到 `completion_handle`。
   `completion_handle` 缺失 → `MISSING_COMPLETION_HANDLE` → 会话过期，流程从头开始（行 7999-8005）。
3. **字段收集由服务端逐项开关**：`requires_birthday` / `requires_name` / `requires_consent` /
   `itemized_consent` / `os_age_collection`。客户端用 `collectsSignupName = requires_name`、
   `collectsSignupBirthday = Companion.collectsBirthday(credentials)`、`collectsSignupPassword`
   （行 11305、16250-16257）。服务端没要的字段不会传；服务端要了就必须填。
4. **密码可能被临时要求**：服务端返回 `InvalidRequest` 时客户端弹密码框（"register_completion requires a password"，
   行 13274-13296），说明密码不是无条件必填，而是服务端按风控决定。
5. **TOS 版本必须匹配**：`tos_content_version` 取自 `credentials.tos`，服务端校验
   （错误码 `tosContentVersionMismatch`）；分项同意（itemized consent）需逐项勾选后才能进入提交
   （行 15383-15404）。
6. **硬件密钥证明（attestation）**：
   - 服务端下发 `attestation_request{challenge, key_alias, request_id}`（`AuthAttestationRequestJson`）
   - 客户端用 Android Keystore 别名 `HATCH_REGISTRATION_KEY_ALIAS = "w6CmevIyM/PL6Q5uUDw="` 生成证明，
     组装 `attestation{evidence, proof, errors, request_id}`；失败码 `KEY_ROTATION_FAILED` / `PROOF_FAILED`，
     密钥轮换超时（`OPERATION_TIMEOUT_MILLIS=10000`、`SUBMIT_BUDGET_MILLIS=3000`）
   - 证据：`HatchRegistrationAttestor.java:262-372`、`HatchRegistrationAttestorKt.java`
   - 这条把“纯脚本/模拟器批量注册”挡在门外：需要设备内可信执行环境里的密钥。
7. **设备指纹三元组**：`device_id`（`HatchAttestationDeviceId`）+ 家族设备 ID（fdid，先 await）+ `waterfall_id`
   （整个流程链路 ID，`HatchAuthFlowContext.snapshot().waterfallId`），三个都进请求体。
8. **OS 年龄区间采集**：`os_age_collection` 为真时，通过 `OsAge` integration 取系统年龄区间
   （`NativeLoginViewModel.osAgeRange()` 行 12454-12479），作为 `os_age_range` 随请求提交。
9. **风控限流分类**：`HatchCaaRateLimit` = `PLATFORM_BUDGET` | `ATTEMPT_BLOCK`；失败按类型归因上报
   （`HatchCaaFailureClassificationKt.java:114-118`）。

### B. 服务端拒绝面（`HatchAuthErrorKt` 解析的错误码，直接决定注册能否完成）
`underage`、`underageRegistration`、`registrationDisabled`、`registrationBlocked`、`createBlocked`、
`phoneAlreadyInUse`、`emailAlreadyInUse`、`tosContentVersionMismatch`、`completionHandleInvalid`、
`invalidPassword`、`invalidRequest`、`checkpointRequired`、`additionalVerificationRequired`、
`registrationRecoveryRequired`、`accountCreatedWithoutSession`、`invalidCode`、`linkFailed`、
`linkHandleInvalid`、`invalidSsoToken`、`invalidTwoFactorState`、`noLinkedAccount`、
`contactPointRequiresPasswordLogin`、`contactPointIsTwoFactorMethod`、`methodDoesNotSupportSend`、
`pendingConfirmation`、`invalidSelection`、`passkeyAuthenticationFailed`、`securityKeyUnavailable`
（`auth/login/hatchauth/HatchAuthErrorKt.java:97-180` 区域）

### C. 注册成功 ≠ 可用：激活门槛（`/hatch/activation_statuses`）
响应字段即门槛清单（`user/repo/ActivationStatusesResponseJson.java`）：

| 字段 | 含义 / 限制 |
|---|---|
| `has_completed_hatch_activation` | 是否完成 hatch 激活（未完成进不了产品） |
| `has_hatch_access` | 是否被授予访问资格（白名单/放量） |
| `has_provisioned_vm` / `vm_lease_attestation_requested` | 是否已分配到保密 VM，租用需 VM 侧 attestation |
| `invite_code_entry_available` / `has_redeemed_invite_code` / `enter_invite_code_screen` | **邀请码**入口与是否已兑换 |
| `waitlist_available` / `waitlist_status` / `waitlisted_screen` | **等待列表**（未放量则进 waitlist） |
| `is_in_geoblocked_region` | **地区封锁**（按区域限制注册/使用） |
| `is_nda_required` | 需签 NDA |
| `age_verification_layout` / `age_verification_methods[]` / `ccv_status` | **年龄二次验证**（CCV = 信用卡/证件验证） |
| `is_vm_type_selection_required` / `is_vm_type_plan_required` / `has_cleared_acquisition` | VM 机型/套餐选择、渠道清关 |
| `requires_name` / `name_prefill` / `retos` | 姓名补全、Re-TOS 复审 |

配套接口（`StefiHatchPath`）：
`/hatch/invite_code/redeem`、`/hatch/invite_code/generate`、`/hatch/invite`、
`/hatch/waitlist/join`、`/hatch/lease_vm`、`/hatch/fetch_vms?notary_token=true`、
`/hatch/vm_lease_attestation/challenge`、`/hatch/cvm-chip-allowlist?env_id=`、`/hatch/cvm-chip-selection`、
`/hatch/cold-lease-cvm`、`/hatch/waitlist/join`、`/hatch/accept_tos`、`/hatch/tos_status`、
`/hatch/debug/reset_invite_code_redemption`（内部调试用）。
VM 侧的授权头：`X-Hatch-Notary-Authorization`（`network/notary/HatchNotaryTokenCacheKt.java:12`）。

---

## 3. 复现模板（Burp / Yakit 可直接粘贴，占位符保持原样）

```http
POST /hatch/auth/start HTTP/1.1
Host: hatch-api.meta.ai
Content-Type: application/json; charset=utf-8
Authorization: Bearer <TEMP_TOKEN_FROM_START_OR_EMPTY>

{"id_for_aymh": null, "device_id": "<DEVICE_ID>", "waterfall_id": "<WATERFALL_ID>"}
```

```http
POST /hatch/auth/send_otp HTTP/1.1
Host: hatch-api.meta.ai
Content-Type: application/json; charset=utf-8
Authorization: Bearer <TEMP_TOKEN>

{"auth_state":"<AUTH_STATE>","contact_point":"<PHONE_OR_EMAIL>","region":"<ISO2>",
 "registration_source":"<SOURCE>","device_id":"<DEVICE_ID>","waterfall_id":"<WATERFALL_ID>",
 "silent_auth_capability":null,"supported_landing_presentations":[],
 "supports_meta_two_factor":false,"supports_ntp_upsell_account_choice":true,
 "supports_xapp_two_factor_ntp_upsell":false}
```

```http
POST /hatch/auth/confirm_otp HTTP/1.1
Host: hatch-api.meta.ai
Content-Type: application/json; charset=utf-8
Authorization: Bearer <TEMP_TOKEN>

{"auth_state":"<AUTH_STATE>","device_id":"<DEVICE_ID>","otp_code":"<OTP>",
 "waterfall_id":"<WATERFALL_ID>","supported_disclosure_presentations":[],
 "supported_ntp_upsell_disclosure_presentations":[],"supports_account_selection":true,
 "supports_inactive_account_labels":true,"supports_muse_link_transparency":true,"supports_reactivation":true}
```

```http
POST /hatch/auth/register_completion HTTP/1.1
Host: hatch-api.meta.ai
Content-Type: application/json; charset=utf-8
Authorization: Bearer <TEMP_TOKEN>

{"completion_handle":"<FROM_CONFIRM_OTP>","contact_point":"<PHONE_OR_EMAIL>","region":"<ISO2>",
 "date_of_birth":"<YYYY-MM-DD>","first_name":"<FIRST>","last_name":"<LAST>",
 "password":"<PASSWORD>","tos_content_version":"<FROM_CREDENTIALS.tos>",
 "device_id":"<DEVICE_ID>","waterfall_id":"<WATERFALL_ID>",
 "attestation":{"evidence":"<KEYSTORE_CERT_CHAIN>","proof":"<PROOF>","errors":[],"request_id":"<FROM_ATTESTATION_REQUEST>"},
 "os_age_range":"<OS_AGE_RANGE_OR_NULL>"}
```

---

## 4. 证据索引（反编译路径 `muse-re/out/sources`）
- `com/facebook/aura/network/api/StefiHatchPath.java` — 全部 `/hatch/*` 路径常量（含全部 auth 与激活接口）
- `com/facebook/aura/auth/login/nativeflow/HatchAuthApi$registerCompletion$2.java:180` — 注册完成请求组装
- `com/facebook/aura/auth/login/nativeflow/AuthRegisterCompletionRequestJson.java` — 12 个 wire 字段
- `com/facebook/aura/auth/login/nativeflow/AuthSendOtpRequestJson.java` / `AuthConfirmOtpRequestJson.java`
- `com/facebook/aura/auth/login/nativeflow/AuthCredentialsJson.java` — 服务端驱动的注册上下文
- `com/facebook/aura/auth/login/nativeflow/NativeLoginBirthdayKt.java` — 18 岁 / 生日格式 / 12 小时封锁
- `com/facebook/aura/auth/login/nativeflow/NativeLoginViewModel.java:7993`（completeRegistration）、`:15310`（生日提交）、`:16241`（年龄门控）、`:12454`（OS 年龄采集）、`:13274`（密码临时要求）
- `com/facebook/aura/auth/login/nativeflow/HatchRegistrationAttestor.java:262`、`HatchRegistrationAttestorKt.java` — 硬件密钥证明
- `com/facebook/aura/auth/logging/caa/HatchCaaErrorType.java`、`HatchCaaRateLimit.java` — 客户端错误与限流分类
- `com/facebook/aura/auth/login/hatchauth/HatchAuthErrorKt.java` — 服务端错误码全集
- `com/facebook/aura/user/repo/ActivationStatusesResponseJson.java` — 激活/邀请码/等待列表/地区封锁/年龄验证字段
- `com/facebook/aura/confidentialvm/repository/ConfidentialVmRepository.java:1739`、`X/D9N.java:80`、`X/D9M.java:45` — CVM 环境 begin/finish-register
