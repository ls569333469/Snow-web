# 04 web 端 · 账号状态识别 · 中文白话版

一句话：**注册完不等于能用。你拿到的账号到底卡在哪一步，客户端自己有一套算得出来的规则**，
只要把 3 个接口的响应凑齐，按顺序问自己 15 个"是/否"问题，就能定死状态。

---

## 一、先搞清楚：状态分四层，不是一个大状态

很多人把"REQUIRED"当成一个东西，其实是**三套不同的 REQUIRED + 一层总状态**：

| 层 | 白话解释 | 谁在管 | 查哪个接口 |
|---|---|---|---|
| **① 注册层** | "让不让你注册、让不让你登录" | 认证服务（CAA） | `/hatch/auth/*` 的返回错误码 |
| **② 年龄证明层** | "要不要你上传身份证/自拍来证明你成年" | 年龄验证服务 | `/hatch/age_verification/status` |
| **③ 年龄确认层** | "要不要你绑张信用卡做成年确认（CCV）" | 支付/年龄确认 | `activation_statuses` 里的 `ccv_status` |
| **④ 激活层** | "账号能用了吗？不能用是卡在邀请码、排队、NDA、补名字还是没给虚拟机" | 产品开通 | `/hatch/activation_statuses` + `/hatch/tos_status` |

⚠️ 三个都叫"要你做点什么"的字段，**互不相干**：
- ② 的 `REQUIRED` = 要去传证件照
- ③ 的 `CCV_REQUIRED` = 要去绑卡
- ④ 的 `ADMITTED` = 候补名单里被放行了

---

## 二、四层白话解读

### ① 注册层：看错误码就够了
注册/登录请求失败时，服务端会回一个 `type`，它直接告诉你"为什么不让"：

| 返回的 type | 白话意思 | 是真"禁"吗 |
|---|---|---|
| `registrationDisabled` | 全站关注册 | ✅ 真禁（谁都一样） |
| `registrationBlocked` / `createBlocked` | 你这个号/这台设备被禁 | ✅ 真禁（针对性） |
| `underage` / `underageRegistration` | 未成年 | ✅ 条件禁 |
| `phoneAlreadyInUse` / `emailAlreadyInUse` | 号已经注册过了 | ❌ 不是封，是重复（去重就行） |
| `checkpointRequired` | 要过人机/身份检查 | ⚠️ 卡住但不是禁 |
| `additionalVerificationRequired` | 要额外验证 | ⚠️ 卡住 |
| `registrationRecoveryRequired` | 要走"注册恢复"流程 | ⚠️ 流程卡住 |
| `accountCreatedWithoutSession` | 号建好了但没给会话 | ⚠️ 要补登录 |

**判读口诀**：看到 `Disabled/Blocked` = 环境或号废了，换环境；看到 `checkpoint/verification` = 要过验证；看到 `AlreadyInUse` = 号重复，别浪费。

### ② 年龄证明层：证件/自拍那条路
查 `/hatch/age_verification/status`，看 `state`：

| state | 白话意思 | 你该做什么 |
|---|---|---|
| `NOT_REQUIRED` | 不需要（放行） | 不用管 |
| `REQUIRED` | 需要你做，但你还没做 | 走 `/start` → `/upload` → `/submit` |
| `PENDING` | 已提交，等审核 | 等，别重复提交 |
| `CONFIRMED` | 通过了 | 不用管 |
| `FAILED_RETRYABLE` | 失败但能重试 | 看 `retries_left`（剩余次数）再重试 |
| `FAILED_FINAL` | 失败且不能重试 | 这条号基本废了 |
| `NOT_SUPPORTED` | 这个地区/这个号不支持这条路 | 只能走 CCV（③） |

### ③ 年龄确认层：信用卡那条路（CCV）
看 `activation_statuses` 里的 `ccv_status`，只有 4 个值：

| ccv_status | 白话意思 |
|---|---|
| `NOT_REQUIRED` | 不用绑卡，放行 |
| `CCV_REQUIRED` | 必须绑卡做成年确认（`/hatch/checkout/init` 起流程，含 3DS 验证） |
| `BLOCKED` | 年龄确认被判"不通过" → 直接进"封禁"状态 |
| `UNSET_OR_UNRECOGNIZED_ENUM_VALUE` | 服务端没给值/客户端不认识（当"待定"处理） |

### ④ 激活层：账号到底能不能用
这一层是重点。客户端不是简单看一个字段，而是**按固定优先级从 15 个条件里挑第一个命中的**（下面第三节）。

---

## 三、15 问判定清单（按顺序问，命中就停）

准备数据：`activation_statuses` 的 JSON + `tos_status` 的 `has_accepted_tos` + 你本地知道的 `is_pass_geogating`。

```
Q1  三个字段 has_hatch_access / has_cleared_acquisition / waitlist_available 有 null 吗？
    → 有：LOADING（数据还没到齐，等下一次刷新）
Q2  retos 字段不是 null 吗？
    → 是：RETOS（条款更新了，要重新确认）
Q3  waitlist_status 是 WAITLISTED 或 LIMITED，且还没清关，且候补入口开着吗？
    → 是：LIMITED_WAITLIST（限量排队）/ ALREADY_WAITLISTED（已在排队）
Q4  waitlist_status 没有值，但候补入口开着吗？
    → 是：REQUEST_WAITLIST（可以申请排队）
Q5  候补入口没开，但邀请码入口开着吗？
    → 是：REQUEST_INVITE_CODE（要邀请码）
Q6  地理门控 is_pass_geogating 是 true 吗？
    → 是：GEO_BLOCKED（地区封锁）
Q7  has_hatch_access 是 false 吗？
    → 是：NO_ACCESS（没被放行）
Q8  is_nda_required 是 true 吗？
    → 是：NDA（要签保密协议）
Q9  ccv_status 是 BLOCKED 吗？
    → 是：BLOCKED（年龄确认没过，封）
Q10 ccv_status 不是 NOT_REQUIRED 吗？
    → 是：AGE_VERIFICATION（要绑卡确认年龄）
Q11 has_accepted_tos 是 false 吗？
    → 是：DISCLOSURE_ToS（要接受条款）
Q12 穿戴设备没关联（且这个流程开着）吗？
    → 是：WEARABLES_LINKING（要关联穿戴）
Q13 requires_name 是 true 吗？
    → 是：NAME_REQUIRED（要补名字）
Q14 需要选虚拟机机型，但 has_provisioned_vm 是 false 吗？
    → 是：CONFIDENTIAL_VM_SETUP（要选机型/套餐）
Q15 has_provisioned_vm 是 true 吗？
    → 是：FULLY_ACTIVATED（完全可用）
    → 否：VM_PROVISIONING（虚拟机还在交付，等）
```

**这套顺序是客户端源码里的原始优先级，不是我编的**（`ActivationState.getCurrentActivationState` 的 if 链，逐行对应）。

---

## 四、"注册完成"到底看什么（纠正一个常见误解）

你之前发现 `has_completed_hatch_activation` 一直是 null/false，以为账号没完成 ——**这个字段根本不是"完成标志"**，它只是激活数据里的一个普通字段。

客户端判断"能用"用的是：
```
当前状态 == FULLY_ACTIVATED
```
而 `FULLY_ACTIVATED` 要求下面**同时**成立：

- `has_hatch_access = true`（被放行）
- `has_provisioned_vm = true`（虚拟机已交付）
- `ccv_status = NOT_REQUIRED`（不需要绑卡）
- `has_accepted_tos = true`（条款已接受）
- `retos = null`（没有待重确认的条款）
- `requires_name = false`（名字齐了）
- `is_nda_required = false`（不需要 NDA）
- `is_pass_geogating = false`（不在地区封锁）
- `waitlist_status` 是 `ADMITTED` 或 `ACTIVATED`（被放行）
- 不需要再选虚拟机机型（或已选）

> 一句话：**"注册完成"= 状态等于 FULLY_ACTIVATED，而不是某个布尔字段变 true**。

---

## 五、状态 → 下一步动作对照（照着打就行）

| 状态 | 白话 | 该调什么 |
|---|---|---|
| `RETOS` | 条款更新了 | `POST /hatch/accept_tos`（带新 `disclosure_version`） |
| `REQUEST_WAITLIST` | 可以排队 | `POST /hatch/waitlist/join` |
| `ALREADY_WAITLISTED` | 已在排队 | **没有自助退出接口，只能等**（轮询 `activation_statuses`） |
| `LIMITED_WAITLIST` | 限量排队中 | 同上，只能等 |
| `REQUEST_INVITE_CODE` | 缺邀请码 | `POST /hatch/invite_code/redeem` |
| `GEO_BLOCKED` | 地区封锁 | 无解（换地区/IP 才有意义） |
| `NO_ACCESS` | 没被放行 | 无解（等服务端灰度） |
| `NDA` | 要签 NDA | 走 NDA 流程（无独立接口，实测定位） |
| `BLOCKED` | 年龄确认被判否 | 基本废号 |
| `AGE_VERIFICATION` | 要证件照或绑卡 | `/hatch/age_verification/*` 或 `/hatch/checkout/*` |
| `DISCLOSURE_ToS` | 要同意条款 | `POST /hatch/accept_tos` |
| `WEARABLES_LINKING` | 要关联穿戴 | 穿戴相关接口 |
| `NAME_REQUIRED` | 要补名字 | 名字补全流程（带 `first_name/last_name`） |
| `CONFIDENTIAL_VM_SETUP` | 要选虚拟机 | `/hatch/cvm-chip-selection`、`/hatch/lease_vm` |
| `VM_PROVISIONING` | 虚拟机在交付 | `/hatch/fetch_vms?notary_token=true`、`/hatch/vm/wake` |
| `LOADING` | 数据没齐 | 等一下再刷 |
| `FULLY_ACTIVATED` | 完全可用 | —— |

---

## 六、三个最容易踩的坑

1. **别把 `has_completed_hatch_activation` 当完成标志** → 看 `FULLY_ACTIVATED`。
2. **别只读 `is_in_geoblocked_region`**：判定地区封锁用的是另一个字段 `is_pass_geogating`（客户端本地存的），两个都读才不会漏判。
3. **别在 checkpoint 没过时读激活状态**：`/hatch/checkpoint/status` 返回 `checkpoint_required:true` 时，激活数据是旧的/不可信的，先过 checkpoint 再判。

---

## 七、日常巡检的最短流程（3 步）

1. **一次调 4 个接口**：`activation_statuses`、`tos_status`、`age_verification/status`、`checkpoint/status`
2. **按第三节 15 问跑一遍**，得出唯一状态
3. **按第五节查表**决定"重试 / 换环境 / 等 / 补动作 / 放弃"

如果只想记一句话：
**先看认证层错误码决定"这个号/这台机还能不能用"，再看 `FULLY_ACTIVATED` 决定"能不能进产品"，中间那些状态只是告诉你卡在哪一步。**

---

## 附：中文速查表（wire 字段 → 人话）

| 字段 | 人话 |
|---|---|
| `has_hatch_access` | 有没有被放行用这个产品 |
| `has_cleared_acquisition` | 渠道/来源是否已清关（"资格"前置） |
| `invite_code_entry_available` | 邀请码入口开没开 |
| `waitlist_available` | 候补入口开没开 |
| `waitlist_status` | 排队状态：WAITLISTED 排队中 / LIMITED 限量排队 / ADMITTED 被放行 / ACTIVATED 已激活 |
| `has_provisioned_vm` | 专属虚拟机是否已交付 |
| `has_completed_hatch_activation` | 激活完成标记（**不等于能用**） |
| `is_nda_required` | 要不要签 NDA |
| `requires_name` | 要不要补名字 |
| `ccv_status` | 信用卡年龄确认状态（NOT_REQUIRED / CCV_REQUIRED / BLOCKED） |
| `age_verification_layout` / `age_verification_methods` | 年龄验证用哪种界面/支持哪些方法 |
| `retos` | 待重新确认的条款载荷（非 null = 要重确认） |
| `vm_lease_attestation_requested` | 租虚拟机要不要设备证明 |
| `is_in_geoblocked_region` | 是否在地区封锁区（与 `is_pass_geogating` 两个都看） |
| `hatch_wearables_linked` | 穿戴设备有没有关联 |
| `is_vm_type_selection_required` / `is_vm_type_plan_required` | 要不要选虚拟机机型/套餐 |
| `has_accepted_tos`（来自 tos_status） | HATCH 披露条款接受没接受 |
| `disclosure_version`（来自 tos_status） | 当前条款版本号（accept 时要带它） |
| `checkpoint_required`（来自 checkpoint/status） | 要不要过人机检查（认证层，与年龄无关） |
