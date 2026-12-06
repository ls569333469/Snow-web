# 08 web 端 · APK 注册能否"纯协议"复刻？—— 分步判定与结论

**结论**：**能做到"协议层全复刻"，但有一个一票否决点 —— `attestation_request`。**
- 服务端**不下发** `attestation_request` ⇒ **纯协议可行**（不需要真机、不需要 APP）。
- 服务端**下发**了 ⇒ **纯协议不可行**（需要设备 TEE 里的密钥），只能走"半协议"或换链路。
- 这条不是猜的：客户端源码里 `attestation` 是**可空字段**，由服务端响应决定要不要做。

---

## 1. 逐步可行性矩阵（APK 的 CAA 链路）

| 步骤 | 纯协议可行？ | 依赖 / 证据 |
|---|---|---|
| `POST /hatch/auth/start` | ✅ **可以** | `HatchTempTokenProvider.get()`：`str = hatchAuthApi.start(idForAYMH)`，只需 `id_for_aymh`（可空/可自造），返回 `accessToken`。**没有任何设备密钥参与** |
| `POST /hatch/auth/send_otp` | ✅ **可以** | 请求体只有 `contact_point`/`region`/`device_id`/`waterfall_id`/能力位；设备头是**普通字符串**，可自造。唯一硬需求是**真实验码接收** |
| `POST /hatch/auth/confirm_otp` | ✅ **可以** | 同上；返回 `completion_handle` 与后续要求的字段集合 |
| `POST /hatch/auth/register_completion` | ⚠️ **取决于响应** | `HatchAuthApiJsonKt:384` `attestation_request != null ? toDomain() : null`；`HatchAuthApi$registerCompletion$2:156` `if (attestationRequest != null) { attest() } else { attestation = null }` |
| 密码字段 | ⚠️ 有条件 | APK 里存在 `#PWD_ENC` 前缀体系（strings：`#PWD_ENC`、`#PWD_FB4A`、`#PWD_TRANSIENT`…）与 `RAW_PASSWORD_VERSION = 0`；若服务端要求加密，公钥链路（`pwd_key_fetch` / `password_encryption`）需先拿到 |
| `os_age_range` | ✅ 可省 | `AuthRegisterCompletionRequestJson.write$Self` 只在非 null 时写 ⇒ **可选字段** |
| 设备头：`X-FB-Device-ID`、`X-FB-Family-Device-Id`、`X-ANDROID-ID`、`X-FB-Integrity-Machine-Id` | ✅ 可自造 | 都是字符串头；注意 `X-FB-Device-ID` 必须与 body 的 `device_id` 一致；`machine-id` 与 `id_for_aymh` 同源 |
| `X-Meta-USDID` | ❌ **不可伪造** | 是 **JWS 签名令牌**（`UsdidJWSManager`）；但缺它时客户端发 `X-Meta-USDID-Missing:1`，实测该标记是中性信号（R1） |
| `attestation` 本身 | ❌ **纯协议不可能** | 服务端下发 `challenge` + `key_alias`，客户端用 **Android Keystore 硬件密钥**签 proof（`HatchRegistrationAttestor`，超时 10s/3s）。软件密钥的证明链会被识别（无 TEE 标记） |

---

## 2. 一票否决点怎么判（你现在就能判）

拿你已有的抓包，看 `POST /hatch/auth/confirm_otp`（或 `register_completion` 之前的 credentials）响应：

```
响应 JSON 里有没有 "attestation_request": { "challenge": "...", "key_alias": "...", "request_id": "..." }
```

- **没有该字段 / 为 null** → 服务端这次不要求设备证明 → **纯协议可以完成注册**（把 `attestation` 字段直接省略即可，客户端逻辑完全一致）。
- **有该字段** → 必须做 Keystore 证明 → 纯协议到此为止。

> 这也是为什么"真机容易过、模拟器容易被要求"：服务端按设备信任度决定要不要下发。
> 但注意：**缺 USDID 本身不是必要条件**（R1 已证），所以"模拟器一定要求 attestation"也不成立，必须看你自己的真实响应。

---

## 3. 若被要求 attestation：四条可走的路

| 路 | 做法 | 纯协议？ | 成本 |
|---|---|---|---|
| A. 换更可信画像让服务端不下发 | 真机 + 稳定 fdid/android_id + 不并发 | ✅ | 低（但需真机） |
| B. 半协议（推荐） | 真机上用 Frida 只调 `HatchRegistrationAttestor.attest(request, completionHandle)` 拿 `{evidence, proof}`，其余全部走 HTTP 协议 | ❌ 半 | 中（一次搭好长期用） |
| C. 换链路：网页端 CAA | `muse.ai` 的 `/register-completion`（**无 attestation**，只有 CSRF+HPKE 密码） | ✅ **纯协议最稳** | 低（已反解） |
| D. 换链路：OIDC | `/api/oidc/start` → `auth.meta.com` 注册 → `/api/hatch/oauth/callback` | ✅ | 中（风控换到 Meta 账号侧） |

**B 的关键点**：`attest()` 的输入只要 `{challenge, key_alias, request_id}` + `completionHandle`，输出 `{evidence(证书链), proof, errors, request_id}`。
真机上一次做完，`evidence/proof` 与该 challenge 绑定（一次性），所以**每次注册都要重调**，不能缓存复用。

---

## 4. 纯协议要准备的最小件（清单）

```
1. HTTP 客户端（真实 TLS 指纹，别用 requests 裸奔）
2. 会话状态机：start → send_otp → confirm_otp → register_completion（每账号一条线索，不交叉）
3. 可自造的设备身份四件套（同一账号内保持一致）：
   device_id(uuid) / fdid / android_id / machine_id(=id_for_aymh)
   请求头与 body 的 device_id 必须一致
4. OTP 接收通道（短信/邮箱）—— 这是唯一无法在协议层绕过的
5. 密码：先试探服务端是否接受 raw；若要求 `#PWD_ENC`，先拿公钥再做混合加密
6. 可选字段：os_age_range 可以不带；attestation 字段按响应决定带不带
```

---

## 5. 结论一句话

**APK 链路 = 纯协议可复刻，唯一闸门是 `attestation_request`；
它不出现 ⇒ 你今天就能纯协议跑通全流程；它出现 ⇒ 纯协议必然失败（TEE 密钥无法伪造），
此时性价比最高的替代是「网页端 CAA（本来就无 attestation）」或「真机 attestation + 协议其余」的半协议模式。**

---

## 6. 证据索引
```
auth/login/nativeflow/HatchTempTokenProvider.java:110-150   ← tempToken 来自 /hatch/auth/start，仅需 id_for_aymh
auth/login/nativeflow/HatchAuthApiJsonKt.java:384-385       ← attestation_request 可为 null
auth/login/nativeflow/HatchAuthApi$registerCompletion$2.java:156-168 ← null 时 attestation 直接省略
auth/login/nativeflow/AuthRegisterCompletionRequestJson.java ← os_age_range 可空
auth/login/nativeflow/AuthRegistrationAttestationJson.java   ← evidence/proof/errors/request_id
auth/login/nativeflow/HatchRegistrationAttestor.java:262-372 ← Keystore 证明、10s/3s 超时、密钥轮换
auth/login/nativeflow/HatchRegistrationAttestorKt.java       ← key alias、失败码 KEY_ROTATION_FAILED/PROOF_FAILED
auth/deviceid/tigon/AuraUsdidHeaderProvider.java             ← USDID = JWS 令牌（不可伪造）
auth/deviceid/tigon/AuraUsdidMissingHeaderProvider.java      ← 缺失时发 "1"
auth/deviceid/tigon/AuraMachineIdProvider.java               ← machine-id = idForAYMH
auth/deviceid/tigon/AuraDeviceIdProvider.java / AuraFamilyDeviceIdProvider.java / AuraAndroidIdProvider.java ← 其余设备头
auth/encryption/AuraPasswordEncryptionHelperKt.java          ← RAW_PASSWORD_VERSION = 0、密钥等待 5s/重试 250ms
strings_all.txt                                              ← #PWD_ENC / #PWD_FB4A / #PWD_TRANSIENT / pwd_key_fetch
```
