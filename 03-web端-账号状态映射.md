# 03 web 端 · 账号状态识别手册（注册完成后处于哪一层、哪个状态）

回答你的问题：**可以识别，而且是客户端自己在算**。`com.facebook.aura` 里有一套完整的判定函数
`ActivationState.Companion.getCurrentActivationState(17 个参数)`，输入全部来自 3 个接口的响应，
输出 17 个枚举状态之一。下面把算法原样抄出来，你可以直接拿响应字段复刻。

---

## 1. 四层状态模型（别把不同层的"REQUIRED"混为一谈）

| 层 | 接口 | 状态类型 | 用来判什么 | 「REQUIRED 型」取值 |
|---|---|---|---|---|
| **① 认证层（CAA）** | `/hatch/auth/*` | 错误码 / `registration_state` | 能不能注册、能不能登录 | `createBlocked`、`registrationBlocked`、`registrationDisabled`、`underage`、`checkpointRequired`、`additionalVerificationRequired` |
| **② 年龄验证层（证件/自拍）** | `/hatch/age_verification/status` | `AgeVerificationState` | 是否需要做年龄证明 | `REQUIRED`、`PENDING`、`CONFIRMED`、`FAILED_RETRYABLE`、`FAILED_FINAL`、`NOT_SUPPORTED`（另有 `NOT_REQUIRED`） |
| **③ 年龄确认层（信用卡 CCV）** | `/hatch/activation_statuses` → `ccv_status` | `BDp` 枚举 | 是否需要信用卡年龄确认 | `CCV_REQUIRED`、`BLOCKED`、`NOT_REQUIRED`、`UNSET_OR_UNRECOGNIZED_ENUM_VALUE` |
| **④ 激活层（产品可用性）** | `/hatch/activation_statuses` + `/hatch/tos_status` + `/hatch/checkpoint/status` | `ActivationState`（17 态） | 注册完能不能用、卡在哪 | `REQUEST_INVITE_CODE`、`REQUEST_WAITLIST`、`ALREADY_WAITLISTED`、`LIMITED_WAITLIST`、`NO_ACCESS`、`GEO_BLOCKED`、`NDA`、`BLOCKED`、`AGE_VERIFICATION`、`DISCLOSURE_ToS`、`NAME_REQUIRED`、`CONFIDENTIAL_VM_SETUP`、`VM_PROVISIONING`、`RETOS`、`WEARABLES_LINKING`、`LOADING`、`FULLY_ACTIVATED` |

> 三个容易混淆的点：
> 1. `age_verification` 的 `REQUIRED`（②）≠ `ccv_status` 的 `CCV_REQUIRED`（③）≠ `waitlist_status` 的 `ADMITTED`（④）。三套独立字段。
> 2. `checkpoint` 是**认证层**（`/hatch/checkpoint/status`），与年龄验证无关；`checkpoint_required:false` 不代表状态④不是 `AGE_VERIFICATION`。
> 3. `is_pass_geogating`（本地 key `is_pass_geogating`）才是 `GEO_BLOCKED` 的判定输入；`activation_statuses` 里的 `is_in_geoblocked_region` 是相关但不同名的字段，实测时两者都要读。

---

## 2. 判定算法原文（`ActivationState.Companion.getCurrentActivationState`）

### 2.1 参数 → 字段映射（`AuraUserData.getCurrentActivationState` 的实参顺序）

| # | 形参 | 来源字段（wire） | 来源接口 |
|---|---|---|---|
| 1 | `bool` | `has_hatch_access` | activation_statuses |
| 2 | `bool2` | `has_cleared_acquisition` | activation_statuses |
| 3 | `bool3` | `invite_code_entry_available` | activation_statuses |
| 4 | `bool4` | `waitlist_available` | activation_statuses |
| 5 | `bool5` | `has_provisioned_vm` | activation_statuses |
| 6 | `c7Kq` | `waitlist_status`（`WAITLISTED/LIMITED/ADMITTED/ACTIVATED`） | activation_statuses |
| 7 | `z` | `hasAcceptedTos` ← `has_accepted_tos` | **tos_status** |
| 8 | `bDp` | `ccv_status`（`NOT_REQUIRED/CCV_REQUIRED/BLOCKED/UNSET…`） | activation_statuses |
| 9 | `bool6` | `isPassGeogating`（本地 key `is_pass_geogating`） | profile/本地 |
| 10 | `z2` | `has_completed_hatch_activation` | activation_statuses |
| 11 | `z3` | `hatch_wearables_linked` | activation_statuses |
| 12 | `z4` | 调用方传入（"从歌单/别的页面进来"等 UI 场景） | 客户端 |
| 13 | `z5` | `is_nda_required` | activation_statuses |
| 14 | `z6` | `retos != null`（Re-TOS 载荷非空） | activation_statuses |
| 15 | `z7` | `requires_name` | activation_statuses |
| 16 | `z8` | `is_vm_type_selection_required`（为 true 时用 `z4`） | activation_statuses |
| 17 | `z9` | 调用方传入（alpha 渠道判断用） | 客户端 |

### 2.2 判定顺序（**从上往下命中即返回**，这就是"识别表"）

```text
0. 前置：如果 has_hatch_access == null 或 acquisition 字段(has_cleared_acquisition/invite_code_entry_available/
   waitlist_available)有 null        → LOADING（数据还没到齐）
1. retos != null                    → RETOS                （需重新确认条款）
2. waitlist_status ∈ {WAITLISTED, LIMITED} 且 has_cleared_acquisition != true 且 waitlist_available == true
                                    → LIMITED_WAITLIST / ALREADY_WAITLISTED
3. waitlist 可用但还没加入            → REQUEST_WAITLIST     （需要申请候补）
4. is_pass_geogating == true        → GEO_BLOCKED          （地区封锁）
5. has_hatch_access == false        → NO_ACCESS            （没有访问资格）
6. is_nda_required == true          → NDA                  （要签 NDA）
7. ccv_status == BLOCKED            → BLOCKED              （年龄确认为"封锁"）
8. ccv_status != NOT_REQUIRED       → AGE_VERIFICATION     （要做 CCV 卡验）
9. has_accepted_tos == false        → DISCLOSURE_ToS       （要接受 HATCH 披露条款）
10. wearables 未关联且开关开且非跳过 → WEARABLES_LINKING
11. requires_name == true           → NAME_REQUIRED        （要补名字）
12. is_vm_type_selection_required && has_provisioned_vm == false
                                    → CONFIDENTIAL_VM_SETUP（要选 VM 形态/机型）
13. has_provisioned_vm == true      → FULLY_ACTIVATED      （完全可用）
14. has_provisioned_vm == false     → VM_PROVISIONING      （VM 正在交付）
15. 兜底（waitlist_status==null 且 has_cleared_acquisition!=true）
                                    → REQUEST_INVITE_CODE  （需要邀请码）
```

### 2.3 直接可用的判定函数（Python 复刻）

```python
def activation_state(r: dict, has_accepted_tos: bool,
                     is_pass_geogating: bool = False,
                     skip_wearables: bool = False,
                     age_verification_enabled: bool = True,
                     wearables_enabled: bool = True) -> str:
    """r = /hatch/activation_statuses 的 JSON；has_accepted_tos 取 /hatch/tos_status"""
    # 0. 数据未齐 → LOADING
    if r.get("has_hatch_access") is None or any(r.get(k) is None for k in
            ("has_cleared_acquisition", "invite_code_entry_available", "waitlist_available")):
        return "LOADING"

    wl = r.get("waitlist_status")
    cleared = r.get("has_cleared_acquisition") is True

    if r.get("retos") is not None:
        return "RETOS"

    # 2. 已在候补队列
    if wl in ("WAITLISTED", "LIMITED") and not cleared and r.get("waitlist_available") is True:
        return "LIMITED_WAITLIST" if wl == "LIMITED" else "ALREADY_WAITLISTED"
    # 3. 候补可申请但未加入
    if wl is None and not cleared and r.get("waitlist_available") is True:
        return "REQUEST_WAITLIST"
    # 4. 兜底：邀请码
    if wl is None and not cleared and r.get("invite_code_entry_available") is True:
        return "REQUEST_INVITE_CODE"

    if is_pass_geogating:
        return "GEO_BLOCKED"
    if r.get("has_hatch_access") is False:
        return "NO_ACCESS"
    if r.get("is_nda_required") is True:
        return "NDA"

    ccv = r.get("ccv_status")
    if age_verification_enabled and ccv == "BLOCKED":
        return "BLOCKED"
    if age_verification_enabled and ccv != "NOT_REQUIRED":
        return "AGE_VERIFICATION"

    if not has_accepted_tos:
        return "DISCLOSURE_ToS"
    if wearables_enabled and not skip_wearables and r.get("hatch_wearables_linked") is not True:
        return "WEARABLES_LINKING"
    if r.get("requires_name") is True:
        return "NAME_REQUIRED"

    vm = r.get("has_provisioned_vm")
    if r.get("is_vm_type_selection_required") is True and vm is False:
        return "CONFIDENTIAL_VM_SETUP"
    if vm is True:
        return "FULLY_ACTIVATED"
    return "VM_PROVISIONING"
```
> 注：`REQUEST_INVITE_CODE` 在客户端是"走完 waitlist 分支后的兜底返回"，真实触发条件是
> `waitlist_status == null && has_cleared_acquisition != true && 品牌渠道判定(invite 可用)`。
> `isAgeVerificationEnabled() / isWearableConsentEnabled() / isPlayAlphaInstall()` 是**客户端特性开关**，
> 脚本侧没有等价物，默认按 true 处理即可（开关只影响 ③④ 的短路，不影响字段读取）。

---

## 3. 每一层怎么"读"出来（最省的做法）

### 3.1 认证层：注册被禁 / 被封
直接看 `/hatch/auth/*` 的错误类型（客户端 `HatchAuthErrorKt` 全集）：

| 错误 type | 含义 | 是不是"禁止注册" |
|---|---|---|
| `registrationDisabled` | 注册功能关闭 | ✅ 全局 |
| `registrationBlocked` / `createBlocked` | 该账号/设备被禁止创建 | ✅ 针对性 |
| `underage` / `underageRegistration` | 未成年 | ✅ 条件性 |
| `phoneAlreadyInUse` / `emailAlreadyInUse` | 号已注册 | ❌（不是封，是重复） |
| `checkpointRequired` | 要过人机/身份复核 | ⚠️ 阻塞但非禁止 |
| `additionalVerificationRequired` | 需额外验证 | ⚠️ 阻塞但非禁止 |
| `registrationRecoveryRequired` | 需走注册恢复 | ⚠️ 流程卡住 |
| `accountCreatedWithoutSession` | 号建了但没会话（半成功） | ⚠️ 要补登录 |

### 3.2 年龄验证层（②）：`GET /hatch/age_verification/status`
- 字段：`state`（`AgeVerificationState`）、`methods[]`、`attempt{method,status,updated_time}`、`retries_left`、`selfie_head_movements[]`
- 流程接口：`/hatch/age_verification/start`（`{method, document_type, id_sides}`）→ `/upload` → `/submit`（`{attempt_id, file_handles}`）
- 判读：`REQUIRED`=还没做；`PENDING`=已提交待审；`CONFIRMED`=通过；`FAILED_RETRYABLE` 看 `retries_left`；`FAILED_FINAL`=别试了；`NOT_SUPPORTED`=这条路径对你不可用

### 3.3 年龄确认层（③）：`ccv_status`
- `NOT_REQUIRED` / `CCV_REQUIRED` / `BLOCKED` / `UNSET_OR_UNRECOGNIZED_ENUM_VALUE`
- CCV 是**信用卡验证**：`/hatch/age_confirmation/linking_options`、`/hatch/checkout/{init,card-processing-info,credential,finalize}` + 3DS 挑战
- 判读：`CCV_REQUIRED` → 必须卡验；`BLOCKED` → 年龄确认为"否"，直接进 `ActivationState.BLOCKED`

### 3.4 激活层（④）：一次调全，喂给判定函数
```
GET /hatch/activation_statuses   → has_hatch_access / has_cleared_acquisition / invite_code_entry_available /
                                   waitlist_available / waitlist_status / has_provisioned_vm /
                                   has_completed_hatch_activation / is_nda_required / requires_name /
                                   is_vm_type_selection_required / is_vm_type_plan_required / ccv_status /
                                   age_verification_layout / age_verification_methods / retos /
                                   vm_lease_attestation_requested / is_in_geoblocked_region / hatch_wearables_linked
GET /hatch/tos_status            → has_accepted_tos / disclosure_version / disclosure_entities
GET /hatch/checkpoint/status     → checkpoint_required / next_check_after_s   （认证层，与④独立）
GET /hatch/age_verification/status → state / methods / attempt / retries_left（年龄层②）
```

### 3.5 "注册完成"的精确判据
在客户端眼里，"注册完成且可用" = **`ActivationState == FULLY_ACTIVATED`**，即同时满足：
`has_hatch_access == true` ∧ `has_provisioned_vm == true` ∧ `ccv_status == NOT_REQUIRED` ∧ `has_accepted_tos == true`
∧ `retos == null` ∧ `requires_name == false` ∧ `is_nda_required == false` ∧ `is_pass_geogating == false`
∧ `waitlist_status ∈ {ADMITTED, ACTIVATED}` ∧ `!is_vm_type_selection_required`（或已选）
> 你自己的数据里 `has_completed_hatch_activation` 全是 null/false —— 它不是"注册完成"标志，
> **它只是 `activation_statuses` 里的一个字段**，真正的可用性看上面这组条件（`AuraUserData.isFullyActivated()` 就是
> `getCurrentActivationState(false,false,false) == FULLY_ACTIVATED`）。

---

## 4. 每个状态 → 客户端下一步会做什么（拿到状态就知道该打哪个接口）

| 状态 | 客户端下一步 | 对应接口 |
|---|---|---|
| `RETOS` | 弹重确认页 | `/hatch/accept_tos`（新 `disclosure_version`） |
| `REQUEST_WAITLIST` | 申请候补 | `/hatch/waitlist/join` |
| `ALREADY_WAITLISTED` / `LIMITED_WAITLIST` | 只展示等待页，**无自助出口** | `/hatch/activation_statuses` 轮询 |
| `REQUEST_INVITE_CODE` | 输入邀请码 | `/hatch/invite_code/redeem` |
| `GEO_BLOCKED` | 阻断页 | 无（地区限制） |
| `NO_ACCESS` | 阻断页 | 无（服务端未放行） |
| `NDA` | 签 NDA | 触发的接口需实测（无独立 StefiPath 命中） |
| `BLOCKED` | 阻断页 | 无 |
| `AGE_VERIFICATION` | 证件/自拍 或 CCV 卡验 | `/hatch/age_verification/{start,upload,submit}` 或 `/hatch/checkout/*` |
| `DISCLOSURE_ToS` | 接受条款 | `/hatch/accept_tos` |
| `WEARABLES_LINKING` | 关联穿戴设备 | `/hatch/wearables/complimentary_offer` 等 |
| `NAME_REQUIRED` | 补名字 | 名字补全流程（`register_completion_linked` 带 name / activation name dialog） |
| `CONFIDENTIAL_VM_SETUP` | 选 VM 机型/套餐 | `/hatch/cvm-chip-selection`、`/hatch/lease_vm` |
| `VM_PROVISIONING` | 等 VM 就绪 | `/hatch/fetch_vms?notary_token=true`、`/hatch/vm/wake` |
| `FULLY_ACTIVATED` | 进产品 | — |

---

## 5. 识别时的四个坑

1. **`has_completed_hatch_activation` ≠ 可用**：它只是字段，`isFullyActivated()` 用的是 `FULLY_ACTIVATED` 判定。
2. **两个"地理门控"**：判定函数吃 `isPassGeogating`（本地 key `is_pass_geogating`），而 `activation_statuses` 给的是 `is_in_geoblocked_region`——读状态时**两个都读**，别只读后者。
3. **`waitlist_status` 是字符串枚举**（`WAITLISTED/LIMITED/ADMITTED/ACTIVATED`），`ADMITTED` 才是"被放行"；`ACTIVATED` 表示已激活完成。
4. **`checkpoint` 会污染结论**：认证层 403 `checkpointRequired` 时，激活层字段可能是旧的/未刷新，先过 checkpoint 再读 ④。

---

## 6. 证据索引（`out/sources`）
```
com/facebook/aura/activation/data/ActivationState.java          ← 17 态 + Companion.getCurrentActivationState(17 参数) 全逻辑
com/facebook/aura/activation/data/ActivationState.java:165-190  ← isAgeVerifiedRequired / isBlocked / isInWaitlistQueue / isWaitlistRequired / isInviteCodeRequired / isResolv* 等辅助
com/facebook/aura/user/provider/AuraUserData.java:286-307       ← 17 实参 → 字段映射
com/facebook/aura/user/provider/AuraUserData.java:63            ← isFullyActivated() 判据
com/facebook/aura/activation/ageverification/AgeVerificationState.java  ← ② 的 7 枚举
com/facebook/aura/activation/ageverification/AgeVerificationStefiPath.java ← /hatch/age_verification/*
com/facebook/aura/activation/ageverification/ccv/nativeflow/CcvStefiPath.java ← /hatch/age_confirmation/*、/hatch/checkout/*
X/BDp.java                                                      ← ③ ccv_status 的 4 枚举（CCV_REQUIRED / BLOCKED / NOT_REQUIRED / UNSET_OR_UNRECOGNIZED_ENUM_VALUE）
com/facebook/aura/user/repo/ActivationStatusesResponseJson.java  ← ④ 的 26 个 wire 字段
com/facebook/aura/activation/repo/TosStatusResponseJson.java     ← has_accepted_tos / disclosure_*
com/facebook/aura/auth/checkpoint/probe/CheckpointStefiPath.java ← /hatch/checkpoint/status
com/facebook/aura/auth/logging/caa/HatchAuthErrorKt.java         ← ① 的错误码全集
com/facebook/aura/auth/login/nativeflow/HatchCaaStage.java       ← 注册各阶段（register_completion / register_completion_linked）
```
