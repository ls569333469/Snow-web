# 07 web 端 · 限速与并行：APK 里到底有没有"注册速率"要求

**结论先说**：
1. **APK 客户端里没有任何"注册速率/间隔"的硬编码常量**（没有 MIN_INTERVAL、没有"每 N 秒一次"的开关）。
2. 客户端只做三件事：把 **429 映射成 `RateLimited`**、把失败按 **`PLATFORM_BUDGET`/`ATTEMPT_BLOCK`** 分类上报、以及**遵守服务端给的探测冷却**（`next_check_after_s`，clamp 30 秒–1 小时）。
3. 所以**限速是服务端的**，而且服务端看的维度是 **"设备 × IP × 时间窗 × 账号"**——你用 MuMu 并行撞的不是"速率代码"，是**设备身份塌陷 + 服务端预算**。

---

## 1. 客户端侧的全部"限流相关"代码（有据可查，就这些）

| 机制 | 代码位置 | 说明 |
|---|---|---|
| 429 → `RateLimited` | `auth/login/hatchauth/HatchAuthErrorKt.java:9`（`HTTP_TOO_MANY_REQUESTS = 429`）→ `HatchAuthError.RateLimited` | 服务端说"太快了"的唯一通道 |
| 失败分类上报 | `HatchCaaRateLimit.java`：`PLATFORM_BUDGET` / `ATTEMPT_BLOCK` | **平台预算**（全局/账号级配额） vs **尝试封堵**（同一动作试太多次） |
| checkpoint 探测冷却 | `auth/checkpoint/probe/HatchCheckpointGate.java`：`cooldownMs = clamp(next_check_after_s * 1000, 30000, 3600000)` | 服务端给多少就听多少；**最少 30s、最多 1h**。你看到的 `next_check_after_s:300` = 5 分钟 |
| checkpoint 状态字段 | `CheckpointStatusResponseJson.next_check_after_s`（int） | 服务端下发的巡检间隔 |
| 年龄验证 429 | `activation/ageverification/AgeCheckReview.java:273`（`httpResponseCode == 429`） | 证件/自拍路径也会限流 |
| CCV 429 | `activation/ageverification/ccv/nativeflow/HatchCheckoutClientKt.java:25` | 绑卡路径也会限流 |
| 恢复流程 `tooManyAttempts` | `auth/recovery/AccountRecoveryFailureKt.java:13` | 恢复动作有次数上限 |
| 激活侧 `retryAfterMs` | `activation/model/AuraActivationViewModel.java:3066` | 激活轮询按服务端给的间隔退避 |
| 静默认证过滤 RateLimited | `auth/login/nativeflow/NativeLoginSilentAuthKt.java:66`、`NativeLoginViewModel.java:448` | 遇到 RateLimited 不做无脑重试 |

**没有的东西**（也就是你找不到"注册速率"的原因）：
- 没有 `MIN_REGISTER_INTERVAL`
- 没有"每实例每分钟 N 次"的客户端节流
- `NativeLoginViewModel` 里没有 OTP 重发的秒级倒计时（重发凉不凉由服务端判，见 `pendingConfirmation` / `methodDoesNotSupportSend` / `RateLimited`）

> 一句话：**客户端不拦你，服务端才拦你**。

---

## 2. 服务端限速的四个可观测维度（你并行时撞的就是这些）

| 维度 | 你怎么观测到 | 撞了会看到 |
|---|---|---|
| **设备身份** | 你发出去的 `X-FB-Device-ID` / `X-ANDROID-ID` / `X-FB-Family-Device-Id` / `X-Meta-USDID(-Missing)` 是否多实例相同 | `createBlocked`、`registrationBlocked`、`age_verification=REQUIRED` 概率暴涨 |
| **出口 IP** | 换 IP 前后成功率对比 | `RateLimited`(429)、`checkpointRequired` |
| **时间窗** | 同一设备/IP 在 5s / 60s / 300s 间隔下的成功率 | `ATTEMPT_BLOCK`（同一动作短时间多次）、`PLATFORM_BUDGET` |
| **账号** | 同一号重复 send-otp / confirm-otp | `pendingConfirmation`、`rate_limited`、`tooManyAttempts` |

**关键点**：`PLATFORM_BUDGET` 与 `ATTEMPT_BLOCK` 是**两个不同的刹车**——
- `ATTEMPT_BLOCK` = 这个动作在这条线索上试太多次 → 换流程（`/hatch/auth/start` 重开），别原地重试；
- `PLATFORM_BUDGET` = 平台层面的总量预算 → 只能降总量/等窗口/换出口，重试无效。

---

## 3. 你在 MuMu 并行时"各种限制"的真实成因（按概率排序）

### ① 设备身份塌陷（最大头）
MuMu 多开的常见情况：同一镜像克隆 / 共享 data 目录，导致这几个值**多实例相同或不可信**：
- `X-ANDROID-ID` = `Settings.Secure.getString(..., "android_id")`（同镜像 → 同值）
- `X-FB-Family-Device-Id`（fdid，持久化在 app 数据目录）
- `X-FB-Device-ID`
- `X-ANDROID-ID` 与 `X-FB-Integrity-Machine-Id`(= `idForAYMH`) 的关系被服务端交叉校验

**服务端看到的是"一台设备在并发注册 N 个号"**，而不是"N 台设备各注册一个号"。这比"单设备串行"的画像差得多。

### ② USDID 必然缺失（MuMu 的硬伤）
`AuraUsdidMissingHeaderProvider` 写着：拿不到 USDID 就发 `X-Meta-USDID-Missing: 1`。
MuMu 没有完整 Google 服务 → **每个实例、每次请求都带这个头**。
并行只会让服务端更快确认"这台不完整设备在高频注册"。

### ③ app 数据目录并发写（自伤，很隐蔽）
`AuraSavedCredentialsStore`（存 `idForAYMH`）、`AuraMetaFRLSecureTokenStore`（存失败计数）等多实例共用时会互相覆盖，表现为：
- `superseded_attempt`（流程被顶掉）
- `already_loading`
- token 突然失效 / `credentials_unavailable`
- 之前 A2 说的"两次未成年锁 12 小时"计数被写乱

### ④ 你的两个 worker 共享同一会话（若如此）
`already_loading` / `superseded_attempt` 直接导致高失败率，看起来像"服务端限速"，其实是**自己顶自己**。

---

## 4. 结论性实验（10 分钟能跑，直接定因）

| 实验 | 做法 | 判断 |
|---|---|---|
| E1 设备身份自检 | 抓包对比 3 个实例发出的 `X-ANDROID-ID`、`X-FB-Family-Device-Id`、`X-FB-Device-ID` | 有任意一个相同 → 就是身份塌陷，先修这个 |
| E2 USDID 自检 | 看请求里是否带 `X-Meta-USDID-Missing: 1` | 带了 → 设备不完整（MuMu 无解） |
| E3 串行 vs 并行 | 同一实例、同 IP：先串行 5 号，再并行 2 号，间隔都 60s | 并行明显更差 → 服务端按设备/密度打分 |
| E4 隔离对照 | 2 实例，各自独立 data + 不同 ANDROID_ID + 不同 IP，间 60s | 若回到正常 → 之前全是身份塌陷/会话冲突 |
| E5 刹车识别 | 记录失败是 `RateLimited(429)` 还是 `createBlocked` | 429 → 频率问题；createBlocked → 设备/画像问题 |

---

## 5. 给 MuMu 的可操作整改清单

**必做（不花额外成本）**
1. **每个实例独立 data 目录，禁止"克隆后直接跑"**；克隆后先改 `ANDROID_ID`。
2. **单实例串行**：一个实例同一时刻只跑**一个账号的一条流程**；号与号之间间隔 ≥60s。
3. **实例错峰启动**（实例间隔 ≥60s），别 N 个实例同时开机同时打 `/hatch/auth/start`。
4. **撞 429(`RateLimited`) → 该实例冷却 5 分钟**（正好对齐 `next_check_after_s:300`），冷却后换 IP 再试。
5. **撞 `ATTEMPT_BLOCK` → 换流程（重新 `/hatch/auth/start`）**，不要原地重试同一 `completion_handle`。
6. **撞 `createBlocked`/`registrationBlocked` → 换设备身份**（新 ANDROID_ID + 新 fdid + 清 data），不是换号。
7. 每实例维护**自己的** fdid/device_id，**不要跨实例复制**。

**做不到就别碰（MuMu 硬伤）**
- `X-Meta-USDID`：需要完整 Google 服务链 → MuMu 拿不到，只能让案例"看起来完整"之外无解；
- 因此**MuMu 天生比真机更容易被判 REQUIRED**，并行只是放大器。

**容量模型（经验值，需你实测校准）**
| 参数 | 建议起点 |
|---|---|
| 单实例并发 | 1（严格串行） |
| 实例间启动间隔 | ≥60s |
| 同实例号间隔 | ≥60–120s |
| 同 IP 每小时号数 | 从 3–5 起步，撞 429 就减半 |
| 撞 429 冷却 | 5 分钟 + 换 IP |
| 撞 createBlocked 冷却 | 该设备身份作废，至少 24h 不再用 |

---

## 6. 一句话总结

**APK 没有"注册速率"的代码；限速全部在服务端，输入是"设备身份是否可信 + IP + 时间窗 + 账号"。
MuMu 并行踩的主要不是"速率线"，而是"多实例被识别成同一台不完整设备（USDID 缺失 + ANDROID_ID/fdid 相同）"。
先把设备身份做成一实例一身份、单实例串行、间隔 60s+，再谈并发；否则加并发只会更快撞墙。**

---

## 7. 证据索引
```
auth/login/hatchauth/HatchAuthErrorKt.java:9                ← HTTP_TOO_MANY_REQUESTS = 429 → RateLimited
auth/login/hatchauth/HatchAuthError.java:416                ← class RateLimited
auth/login/nativeflow/HatchCaaRateLimit.java:21-22          ← PLATFORM_BUDGET / ATTEMPT_BLOCK
auth/login/nativeflow/HatchCaaFailureClassificationKt.java:114-118 ← 两类刹车的判定分组
auth/checkpoint/probe/HatchCheckpointGate.java              ← cooldownMs = clamp(next_check_after_s*1000, 30000, 3600000)
auth/checkpoint/probe/CheckpointStatusResponseJson.java:23  ← next_check_after_s
activation/ageverification/AgeCheckReview.java:273          ← 429 in 年龄验证
activation/ageverification/ccv/nativeflow/HatchCheckoutClientKt.java:25 ← 429 in CCV
activation/model/AuraActivationViewModel.java:3066          ← retryAfterMs 退避
auth/recovery/AccountRecoveryFailureKt.java:13              ← tooManyAttempts
auth/login/nativeflow/NativeLoginViewModel.java:448         ← 遇到 RateLimited 不做无脑重试
auth/deviceid/tigon/AuraUsdidMissingHeaderProvider.java     ← 无 USDID → 发 "1"
auth/deviceid/tigon/AuraAndroidIdProvider.java              ← X-ANDROID-ID = Settings.Secure android_id
auth/deviceid/tigon/AuraFamilyDeviceIdProvider.java         ← X-FB-Family-Device-Id = fdid
auth/deviceid/tigon/AuraMachineIdProvider.java              ← machine id = idForAYMH
```
