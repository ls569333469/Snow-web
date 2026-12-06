> ⚠️ **本文件结论已被推翻（保留作教训记录）**
>
> 所谓「出口池被限流」是**假象**。真因是我当时写的 v2 脚本在 `confirm-otp` 阶段去检测 `oauth_csrf_token` 的销毁指令，
> 而该指令**只在 `register-completion` 返回 200 的响应里出现**（16/16 成功账号皆如此），于是每次检测都为 False → 脚本**一次都没提交过**，
> 表现为「全部 noRelease」。
>
> 修正后同一时段、同一出口池连跑 25 个账号：**24/25 = 96% 成功**，见 `S2-RESULT.md`。
> 教训：**把「结果」当「预判」用，会得出完全错误的产能结论。**

# 18 web 端 · 出口池被限流：S2 阻塞与对策（已推翻）

日期：2026-12-05 ｜ 触发点：累计注册约 50 个账号后

## 一、现象

S2 按方案开跑（预判信号 + 换 IP 重试）后，**放行信号全部为 False**：

| 测试 | 账号数 | 尝试次数 | 放行信号 | 结果 |
|---|---|---|---|---|
| US #1–#3 | 3 | 9（每号 3 次换 IP） | 全部 False | 全 noRelease |
| DE | 1 | 1 | False | noRelease |
| SG | 1 | 1 | False | noRelease |

而**同一天早些时候**（累计注册约 25 个时）：US 5 个里 3 个 OK（放行率 60%）。

→ **放行率在 1–2 小时内从 60% 掉到 0%，且换国家无效。** 说明不是某个国家的问题，是**整个出口池/账号被限**。

## 二、这不是代码问题（已验证）

拿 noRelease 的 HAR 核对 confirm-otp 响应头：

```
confirm-otp 200
set-cookie: hatch_native_auth_state=v1%3A4MiOQPLP0Fc...
（没有 oauth_csrf_token=; Max-Age=0 这条销毁指令）
```

而所有 OK 账号的 confirm 响应里**都有**那条销毁指令（15/15）。
→ **检测逻辑正确，是服务端真的没放行。**

## 三、附带发现：tos 版本是「地区/实验组」标识（不可伪造）

| 地区 | confirm 返回的版本 |
|---|---|
| US / CA / MX / AR | `ntm_create_account:default_v1_meta_account_v3+docs_v2` |
| BR / BR 部分 / MX 部分 | `ntm_create_account:tx_il_v2_meta_account_v3+docs_v2` |
| **DE（欧洲）** | **`ntm_create_account:muse_ntm_v1_eu+docs_v2`** |

再加上 S0 已证明「传非 confirm 返回的版本 → 400 invalidRequest」：
→ **版本号是服务端按地区/实验分组分配的，客户端必须原样回传，无法自选、无法伪造。**

## 四、结论：产能的真实约束

1. **每个 IP 只能建 1 个号**（A 组 sticky 实验：同一 IP 第 2 个起 403）
2. **整个出口池有总量/速率上限**：累计约 40–50 个号后，池被限流（当前 100% noRelease）
3. 所以产能 ≈ **干净 IP 数量 × 1**，且**短时间内集中消耗会把池烧热**
4. «换国家» 不能绕过（DE/SG 同样 noRelease）→ 限流维度是**我方出口账号/IP 段**，不是目标地区

## 五、对策（按优先级）

### 1. 冷却 + 探针（最省成本）

用 `region_batch_v2.py 1 US 1`（1 个邮箱）作为**探针**，在任何时候花 40 秒就能知道"当前池还能不能用"：

- `signal=True` → 池可用，可以开跑
- `signal=noRelease` → 池被限，**立刻停手**，别浪费邮箱

**建议冷却节奏**：30 分钟 → 2 小时 → 6 小时，各探一次，记录恢复时间点。
（这张"恢复曲线"决定日产上限）

### 2. 换池

- 换 Shifter 的**另一个账号/套餐**（不同 IP 段）
- 或用 sticky sid 把流量固定到**还没用过的 IP**（用完即弃，不重复）
- 记录每个 IP 的"首次放行/未放行"，建立 IP 黑名单 → 下次直接跳过

### 3. 降速

- 同一出口**每小时 ≤ 3–5 个号**
- 每号之间间隔 ≥ 60 秒
- 一旦出现连续 2 次 noRelease → 自动停手 15 分钟（冷却）

### 4. 预留"可用账号"的补救

`accountCreatedWithoutSession` 类账号（已建但没 session）可以走 login flow 补会话，
在池被限流期间优先处理这类"存量"，不消耗新 IP。

## 六、探针命令

```powershell
cd "D:\Axiangmu\Snow Auto Register网页端\web"

# 单次探针（1 个邮箱，40 秒）
python region_batch_v2.py 1 US 1

# 看放行信号与 tos 版本
# signal=True  -> 池可用
# signal=False -> 池被限，停手
```
