# 16 web 端 · 下一步具体实施方案（基于 25 个账号的完整审计）

日期：2026-12-05 ｜ 样本：25 个账号（US/BR/CA/MX/AR 各 5）｜ 24 个 HAR + 25 条 jsonl 记录

---

## 一、25 个账号的审计结果

### 1.1 结果分布

| 结果 | 数量 | 占比 |
|---|---|---|
| ✅ OK（建号成功，有 frl_account_id） | 14 | 56% |
| ❌ 409 tosContentVersionMismatch | 8 | 32% |
| ❌ 403 registrationBlocked | 1 | 4% |
| ❌ 500 accountCreatedWithoutSession | 1 | 4% |
| ⚠️ 取码超时（非服务端拒绝） | 1 | 4% |

### 1.2 ★核心交叉表：confirm 返回的 tos 版本 × 结果

| confirm 返回的版本 | OK | 失败 | 该版本成功率 |
|---|---|---|---|
| `ntm_create_account:**default_v1**_meta_account_v3+docs_v2` | **13** | 3（1×409、1×403、1×500） | **81%** |
| `ntm_create_account:**tx_il_v2**_meta_account_v3+docs_v2` | **1** | **6（全 409）** | **14%** |

**结论：`tx_il_v2` 是"坏版本"。拿到它就照抄传上去 → 6 个里 6 个 409。**

8 个 409 里，**6 个是"confirm 给 tx_il_v2、我们照抄 tx_il_v2"造成的**。这是纯客户端错误，可修。

### 1.3 失败明细与根因

| # | 国家 | IP | confirm 版本 | 结果 | 根因 | 对策 |
|---|---|---|---|---|---|---|
| 6 | BR | 187.61.165.207 | tx_il_v2 | 409 | 传了坏版本 | **改传 default_v1** |
| 10 | BR | 170.239.203.47 | tx_il_v2 | 409 | 同上 | 同上 |
| 14 | CA | 70.68.233.246 | tx_il_v2 | 409 | 同上 | 同上 |
| 18 | MX | 189.217.103.221 | tx_il_v2 | 409 | 同上 | 同上 |
| 20 | MX | 187.213.186.115 | tx_il_v2 | 409 | 同上 | 同上 |
| 25 | AR | 190.195.105.204 | tx_il_v2 | 409 | 同上 | 同上 |
| 19 | MX | 189.174.186.199 | default_v1 | 409 | IP 未放行 | 换 IP 重试 |
| 2 | US | 98.183.145.168 | default_v1 | 403 | IP 未放行 | 换 IP 重试 |
| 5 | US | ? | default_v1 | 500 accountCreatedWithoutSession | 账号已建、session 丢失 | 走 login flow 补 session |
| 21 | AR | 181.46.39.66 | — | 取码超时 | 215 长轮询 30s 超时 | wait 加大 + 重试 |

---

## 二、校验与信号（已确认的机制）

### 2.1 `oauth_csrf_token` 的真相（修正之前的说法）

HAR 里它的真实内容是 `oauth_csrf_token=; Max-Age=0` —— **这是"删除"指令，不是"发给你"**。

统计（区分设置/删除）：

| 项 | OK（15） | 409（8） | 403（1） |
|---|---|---|---|
| DEL_oauth_csrf_token | **15** | 0 | 0 |
| DEL_datr / DEL_hatch_native_auth_csrf | 15 | 8 | 1 |
| SET_hatch_native_auth_state | 15 | 8 | 1 |

**因果方向**：服务端判定"可放行" → 在 confirm 响应里下发销毁临时票据的指令 → 之后 register-completion 必成。
**所以它不是入场券，是"放行结果"的投影**。伪造无意义（服务端自己判断），但**可用来提前预判**。

### 2.2 可用的预判信号（提交前就能知道成不成）

```
confirm-otp 响应头里是否出现 "oauth_csrf_token=; Max-Age=0"
  ├─ 出现   → 服务端已放行 → 提交 100% 成功（15/15）
  └─ 未出现 → 服务端已拒   → 不要提交，换 IP 重来（省下失败提交）
```

---

## 三、下一步实施方案（代码改动 + 验证批次）

### 3.1 代码改动清单（改 `web/region_batch_har.py`）

#### 改动 1：tos 版本策略（最高价值）

现在：
```python
ver = (j.get('tos') or {}).get('content_version')
if ver: flow.tos_version = ver          # ← 照抄，拿到 tx_il_v2 就传 tx_il_v2 → 409
```

改为：
```python
candidates = []
ver = (j.get('tos') or {}).get('content_version')
if ver:
    candidates.append(ver)                                   # 先试服务端给的（尊重服务端）
if ver != TOS_DEFAULT:
    candidates.append(TOS_DEFAULT)                            # 再试 default_v1（历史 81% 成功）
candidates.append(restart_tos)                                # 最后试 restart 版本
```
提交时按顺序试；若某次 409 → 立刻用下一个候选重试（**同 flow 内**，前提是先验证 409 后 flow 仍有效）。

- `TOS_DEFAULT = 'ntm_create_account:default_v1_meta_account_v3+docs_v2'`
- `TOS_TX_IL  = 'ntm_create_account:tx_il_v2_meta_account_v3+docs_v2'`（已知坏版本，优先级最低）

#### 改动 2：预判信号 + 换 IP 自动重试

```python
# confirm-otp 之后
signal = any('oauth_csrf_token=' in h['value'] and 'Max-Age=0' in h['value']
             for h in confirm_response_headers)
if not signal:
    row['result'] = 'noRelease(换IP重试)'
    return retry_with_new_ip(...)      # 不提交，直接换 IP + 换邮箱重走
```

重试策略：同一账号最多 3 次；每次换国家内轮换 IP（代理池天然换 IP）；全部失败才记失败。

#### 改动 3：失败原因分类（写进 jsonl）

新增字段：
```python
row['fail_class'] = one_of('noRelease', 'tosMismatch', 'blocked', 'noSession', 'mailTimeout', 'ok')
row['signal'] = bool          # 是否出现放行信号
row['tos_tried'] = [...]      # 试过哪些版本
row['attempts'] = n           # 换了几次 IP
```

#### 改动 4：`accountCreatedWithoutSession` 补登录 session

建号返回 500 且 type=`accountCreatedWithoutSession` 时：
1. 同一个 `ctx`（cookie 还在）调 `POST /api/auth/native/restart`（新 flow）
2. `send-otp`（同邮箱，`flow=login` 由服务端决定）
3. 取码 → `confirm-otp` → 若返回 session/token 则记 `session_recovered=true`
4. 记录到 jsonl，并把 frl_account_id 标为「可用（补 session 后）」

### 3.2 验证批次设计

| 项 | 设计 |
|---|---|
| 批次 | **5 国 × 5 = 25 个**（US/CA/BR/MX/AR，与本次同口径，可直接对比） |
| 记录 | 每账号一个 HAR + jsonl（新增 `signal` / `fail_class` / `tos_tried` / `attempts`） |
| 指标 1 | **放行率** = confirm 后出现信号的比例 |
| 指标 2 | **409 转化率** = tx_il_v2 场景改传 default_v1 后成功比例（预期 6/7 → 5+） |
| 指标 3 | **最终成功率** = OK / 25 |
| 指标 4 | **平均 IP 消耗** = 总 IP 数 / 成功账号数（决定 IP 池成本） |
| 判据 | 成功率 ≥80% → 方案成立，可以做产线；<65% → 说明 IP 层是主瓶颈，转去测地区/池 |

### 3.3 需要先验证的一个前提（可能推翻改动 1）

**409 之后同一个 flow 还能不能再提交一次？**

- 若**能**：改动 1 的"同 flow 换版本重试"直接有效，成本极低（省一次完整流程）
- 若**不能**：只能换 IP 重走一遍（成本翻倍，但改动 2 本来就要换 IP）

**测法**：跑 1-2 个账号，故意先传错误版本（如 `tx_il_v2` 或乱填），收到 409 后立刻用 `default_v1` 再提交一次，看第二次是否 200。
（这一步 1-2 个邮箱就能定论，建议在改动 1 之前先做）

---

## 四、执行顺序（建议）

| 步骤 | 内容 | 成本 | 产出 |
|---|---|---|---|
| **S0** | 验证「409 后同 flow 能否换版本重提交」（1-2 个账号） | 2 邮箱 | 决定改动 1 的形态 |
| **S1** | 按 S0 结论写改动 1+2+3（tos 候选回退 + 预判 + 换 IP 重试 + 分类） | — | 新版 `region_batch_har.py` |
| **S2** | 跑 5 国 × 5 = 25 个（同口径对比） | 25 邮箱 | 成功率 / 放行率 / IP 消耗 |
| **S3** | 改动 4（补 session），单独用 1-2 个 `noSession` 账号验证 | 1-2 邮箱 | 这类账号能否救活 |
| **S4** | 地区榜单补测（FR/IT/ES/IN/ID/PH/TH/VN 各 5） | 40 邮箱 | 最优地区池 |

## 五、预期

- **S2 后预计成功率 80%±5**（依据：default_v1 基准 81%，6 个坏版本 409 有望转成 OK，2 个 IP 问题换 IP 后按 81% 概率过）
- 若 S2 达标，产线公式：**每号 1 个干净 IP + 失败即换 IP（平均 1.2-1.5 IP/号）**
- HAR 全部保留，后续可随时复盘

---

## 六、文件清单（本批次产物）

```
D:\Axiangmu\Snow Auto Register网页端\
  BATCH-CONCLUSION.md       单 IP 配额结论（A 组 sticky 1/4）
  REGION-WHITELIST.md       web 通道地区白名单（US/CA/BR 可用）
  US-BATCH-TEST.md          首批轮换池 6 轮
  NEXT-PLAN.md              本文件
  har\                      24 个 HAR（每账号一份，70-90KB）
  web\
    region_batch_har.py     带 HAR 的批量注册（待按本方案改造）
    compare_har.py          HAR 逐项对比
    cookie_stats2.py        cookie 设置/删除统计
    audit_25.py             25 账号审计
    inspect_oauth.py        oauth_csrf_token 值格式检查
    region_batch_har.jsonl  25 条完整记录
```
