# 09 web 端 · 自动注册机可行性评估：APK 链路 vs 网页端

结论先行：**做"能跑通"的原型 → 网页端更容易；做"能规模化、不被一眼识破"的产线 → 要 APK 链路（真机 + attestation），成本高一个数量级。**
协议层难度网页端低得多，但**两端真正的天花板都卡在同一个地方：OTP 接收 + IP/地区 + 账号画像**，不在协议里。

---

## 1. 六维对比

| 维度 | APK（`hatch-api.meta.ai`，CAA 原生栈） | 网页端（`muse.ai` 同源短路径） | 谁更容易 |
|---|---|---|---|
| 传输层复现 | HTTPS + `Authorization: Bearer <tempToken>`；4 步（start→send_otp→confirm_otp→register_completion） | HTTPS + JSON；同样 4 步（restart→send-otp→confirm-otp→register-completion）+ CSRF/cookie | **网页端**（纯 HTTP，无客户端依赖） |
| 会话/状态 | `completion_handle`（服务端一次性句柄）+ tempToken | `csrf_token` + `hatch_native_auth_state` cookie（600s） | 平手（都是一次性票据） |
| 设备准入 | **必须**：fdid（先 `awaitFamilyDeviceId()`）+ `device_id` + **Keystore 硬件 attestation**（服务端 challenge、密钥轮换） | **无 attestation、无 fdid**；只有 `hatch_native_auth_device` cookie | **网页端**（少一道硬门槛） |
| 密码处理 | 客户端加密助手（HPKE/OPAQUE 系） | `#PWD_BROWSER:5:<keyId>:<base64>`，加密逻辑就在 JS 里（`lb()`） | **网页端**（直接把原始 JS 函数跑起来即可复用） |
| 年龄 | 客户端本地判 18 岁 + 2 次违规锁 12h + `os_age_range` | 服务端判，客户端只校验长度 10 | 平手（都过不去 18 岁） |
| 地区 | 请求体 `region` 可控 | `region` 来自**浏览器语言**，不支持 → 403 `regionNotSupported` | **APK**（region 是显式字段，改得动） |
| 风控拦截面 | attestation 是硬闸，但过了之后服务端对"真机"宽容度更高 | 无 attestation → 全靠 IP/cookie/画像 → 更容易 `createBlocked`/`checkpointRequired` | **APK**（抗识别性强） |
| 规模化成本 | 每账号要一台能跑 TEE 的设备（真机/合规云机），attestation 密钥要轮换 | 只要 HTTP 并发 + 独立 cookie jar + IP 池 | **网页端**（便宜） |

---

## 2. 网页端路线（最容易落地的那个）

最小可行链路：
1. `POST /restart {"resume":false}` → 取 `csrf_token`，保存 cookie jar；
2. `POST /send-otp {"contact_point","region"}`（`region` 由你控制，可从 `navigator.language` 语义上直接给 `US`/`GB`）；
3. `POST /confirm-otp {"otp_code","answer","return_to"}`；
4. `POST /register-completion {"date_of_birth","first_name","last_name","tos_content_version","password","answer","return_to"}`
   - 密码必须密文：直接 `node`/浏览器里把原 JS 的 `lb()` 函数连它的加密依赖一起跑，得到 `#PWD_BROWSER:5:<keyId>:<base64>`；
   - `tos_content_version` 从 `/register-completion` 前的 flow 响应 `tos.contentVersion` 取。
5. 每个账号用**独立 cookie jar + 独立出口 IP**；`/restart` 一次 = 一个新 flow，用完即弃。

**会卡住你的点（按命中率）**
- `403 {"error":"Forbidden"}`：csrf/flow 丢了 → 每账号必须严格 1 条线索：restart→send-otp→confirm-otp→register-completion，**不能复用 csrf**。
- `403 regionNotSupported`：出口 IP 与 region 对不上。
- `checkpointRequired`：403 + `checkpoint_url` → 要过人机/身份复核，这一步目前没有纯协议解（要么接人机服务，要么换 IP/号段重来）。
- `createBlocked` / `registrationBlocked` / `phoneAlreadyInUse`：号段与画像黑名单。
- 密码格式错 → 直接失败（明文不接受）。

**估算**：链路复现 1–2 人日；加密函数复跑 0.5 人日；IP/号池/重试编排 2–3 人日。**总量 3–5 人日可出原型**。

---

## 3. APK 路线（贵，但"像真机"）

两条实现方式：
- **A. UI 自动化**（Appium/UIAutomator）：跑真实界面走生日/姓名/密码页。脆弱点：Compose UI、随机化的页面顺序（服务端可下发不同 landing presentation）、`signup_name_collection` 这类开关。
- **B. Frida/内联 hook**（推荐）：不点界面，直接调内部入口：
  - `AuraFamilyDeviceId.awaitFamilyDeviceId()` 取 fdid；
  - `HatchAuthApi.start/sendOtp/confirmOtp`；
  - `HatchRegistrationAttestor.attest(request, completionHandle)` —— 这一步必须在**真机 TEE**里跑（模拟器的 attestation 证书链是 software，服务端可辨）；
  - `HatchAuthApi.registerCompletion(...)` 带齐 `attestation` + `os_age_range`。
- 每账号一次 attestation，且服务端会要求**密钥轮换**（`KEY_ROTATION_FAILED` 是常见失败）。

**会卡住你的点**
- 没有真机/合规云机 → attestation 直接 `PROOF_FAILED`；
- 设备指纹复用（fdid/device_id）→ 同设备多账号被关联；
- 每台设备的装包/环境/风控标记要维护；
- `os_age_range` 要和自填生日自洽，否则触发二次年龄验证（CCV 卡验/证件）。

**估算**：设备与环境 3–5 天；Frida 脚本 3–5 天；失败重试/轮换 3 天。**总量 2–3 周 + 设备成本**，但单账号"真机信誉"明显更高。

---

## 4. 两端共同的天花板（决定你能跑多少，而不是能不能跑）

1. **OTP 接收**：两端都要真实验码（短信/邮箱）。这是唯一无法在协议层绕过的环节——号码池/邮箱池的成本与存活率直接决定产量。
2. **出口 IP 与地区一致性**：web 端 region 来自语言、APK 来自字段，但服务端都会看 IP 归属。
3. **画像与黑名单**：`createBlocked`/`registrationBlocked` 是结果不是原因，能改的只有"号段新鲜度 + 设备/IP 分散度 + 行为节奏"。
4. **激活门槛**（Muse 特有）：注册成功 ≠ 能用。`/hatch/activation_statuses` 里还有 `has_hatch_access`、`invite_code_entry_available`、`waitlist_status`、`is_in_geoblocked_region`、`is_nda_required`、`age_verification_*`、`has_provisioned_vm`。**批量注册出来的账号很可能全卡在邀请码/等待列表**。

---

## 5. 一条更省的路（值得先试）

网页端还有 **OIDC 分支**：`GET /api/oidc/start` → 跳 `auth.meta.com` 注册 Meta 账号 → 回 `POST /api/hatch/oauth/callback`。
- 好处：不碰 Muse 自己的 CAA 风控栈（没有 csrf/flow 那套 600s 一次性的约束），Meta 账号注册是成熟表单；
- 代价：风控换到 Meta 账号侧（更严），且 `oauth_csrf_token`/`oauth_pkce_verifier` 必须严格配对；
- 适用：目标是"拿到能登录的 Meta 账号"而非"必须走 Muse 原生注册"。

---

## 6. 选型建议

| 你的目标 | 选哪条 | 理由 |
|---|---|---|
| 先验证可行性 / 个位数账号 | **网页端** | 纯 HTTP，3–5 人日出原型，失败原因立刻可见（403/region/checkpoint） |
| 要抗识别、长期稳定供给 | **APK + 真机设备农场（Frida 直调）** | attestation 是"真机通行证"，服务端对它的宽容度高 |
| 只想拿账号登录、不在乎走哪条注册 | **网页端 OIDC 分支** | 绕开 CAA 的一次性 flow 约束 |
| 预算有限但要有量 | 网页端协议层 + 号池 + IP 池「一次性 flow 流水线」 | 单位成本最低，配合严格每账号隔离 |

一句话：**协议层最容易的是网页端；最不容易被识破的是 APK。真正的产能上限由 OTP 池、IP 池与激活门槛决定，写哪一端都改不了这个。**
