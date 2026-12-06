# 22 web 端 · 地区可用性测试方案（S4）

目的：把「web 通道能建号的国家/地区」测清楚，并把产能量化到「多久出 1 个号」。

---

## 一、这次要回答的三个问题

1. **哪些地区能建号？**（分组：优 / 可用 / 弃）
2. **每个地区的条款组是什么？**（`default_v1` / `tx_il_v2` / `muse_ntm_v1_uk` / `muse_ntm_v1_eu` …）
   —— 条款组决定成败，比"官方名单"更有用：只要落到 `default_v1` 就能建号。
3. **产能是多少？**（单号耗时、单线程每小时几个、IP 消耗）

---

## 二、测试设计（控制变量）

| 项 | 设定 | 理由 |
|---|---|---|
| 每地区账号数 | **2 个** | 够区分「恒失败」与「概率失败」，成本可控 |
| 每号最多重试 | **2 次（换 IP）** | 与产线一致；3 次留给正式量产 |
| 出口 IP | 每次尝试**轮换**（不带 sid） | 单 IP 只能建 1 号，必须换 |
| region 参数 | = 该地区两位码（大写） | `send-otp` 的 `region` 字段 |
| 邮箱 | 215 临时域（随机） | 与产线一致 |
| 请求通道 | 真 Chrome context（`ctx.request`） | 已验证：curl_cffi 成功率明显更低 |
| 记录 | 每次尝试一行 jsonl + 每号一份 HAR | 可复盘 |

---

## 三、地区分组（分四批跑）

### 第一批：候选 20 个（进行中）
```
GB DE FR IT ES NL PL SE JP KR IN ID PH TH VN AU NZ CL CO PE
```

### 第二批：拉美剩余（12）
```
EC UY PY BO GT CR PA DO PR JM TT BB
```

### 第三批：欧洲剩余（12）
```
IE PT AT BE DK NO FI CH CZ HU RO GR
```

### 第四批：亚太/中东剩余（12）
```
MY TW HK MO BD PK LK NP KH MM IL TR AE
```

> 每地区 2 个账号、最多 2 次重试 → 单批约 20–25 分钟（含取码等待）。

---

## 四、看哪些数（指标定义）

| 指标 | 定义 | 用途 |
|---|---|---|
| `buildable` | 成功数 / 目标数（如 2/2、1/2、0/2） | 判定该地区能不能用 |
| `single_shot_rate` | 该地区所有**单次尝试**里 OK 的比例 | 衡量"一次就过"的概率（≈63% 是基准） |
| `tos_group` | confirm 返回的 `content_version` 去掉前缀 | 判断地区分组（决定成败的真因） |
| `avg_build_sec` | **成功样本**的单号平均耗时（从开始到 200） | 算产能的核心输入 |
| `ips_per_account` | 总尝试次数 / 成功数 | IP 池成本（≈1.6 是基准） |

---

## 五、产能怎么算（公式）

```
① 单号耗时 T（秒）        = 从 create 邮箱到 register-completion 200 的总时间
② 单线程速率              = 3600 / T            （个/小时）
③ 每号 IP 消耗 K          ≈ 1.6                （实测）
④ 日产能（受 IP 池限制）    = min( 3600/T × 24,  可用干净IP数 / K )
⑤ 并发 N 线程产能          = N × 单线程速率      （前提：IP 池足够大）
```

**举例**（用 S2 实测值反推）：

| 参数 | 值 |
|---|---|
| 单号耗时（含取码等待） | 约 25–35 秒 |
| 单线程速率 | 约 **100–140 个/小时**（理想值） |
| 每号 IP | 1.6 个 |
| 若 IP 池每天只给 100 个干净 IP | 日产能 = 100 / 1.6 ≈ **62 个/天** |

→ **真正卡产能的不是时间，是"每天能给多少干净 IP"。**

---

## 六、怎么执行

```powershell
cd "D:\Axiangmu\Snow Auto Register网页端\web"

# 第一批（默认列表，每地区 2 个，最多 2 次重试）
python region_s4.py

# 指定地区 + 每地区数量 + 重试次数
python region_s4.py "EC,UY,PY,BO,GT,CR,PA,DO,PR,JM,TT,BB" 2 2

# 结论统计（读 region_s4.jsonl 出表）
python s4_stats.py
```

---

## 七、记录格式

### 7.1 每次尝试（`region_s4.jsonl`，追加写）

```json
{
  "cc": "GB", "i": 1, "attempt": 1,
  "ip": "145.40.146.101",
  "addr": "xxx@215域",
  "mail": 201,
  "tos_restart": "ntp_welcome:hatch_v5_f2_muse+docs_v2",
  "tos_confirm": "ntm_create_account:default_v1_meta_account_v3+docs_v2",
  "signal": false,
  "register": 409,
  "result": "tosContentVersionMismatch",
  "fail_class": "tosMismatch",
  "sec": 27.7,
  "har": "GB_1_1_tosContentVersionMismatch_145.40.146.101.har"
}
```

> `signal` 仅作**事后校验**记录（成功时 register-completion 200 响应里会出现 `oauth_csrf_token=;Max-Age=0`），**不要用它做提交前判断**（已验证无效）。

### 7.2 每地区汇总（`region_s4_summary.json`）

```json
{"GB": {"ok": 0, "n": 2, "tries": 3,
        "detail": {"tosContentVersionMismatch": 1, "registrationBlocked": 2},
        "avg_sec": null}}
```

### 7.3 HAR（每号一份）

路径：`D:\Axiangmu\Snow Auto Register网页端\har\<地区>_<序号>_<尝试>_<结果>_<IP>.har`
含全部请求头/请求体/响应头/响应体/耗时，可直接用 Chrome DevTools 打开。

---

## 八、判据（怎么定"可用地区"）

| 结果 | 判定 | 处置 |
|---|---|---|
| **2/2 成功** | ✅ 优 | 主力池，优先排产 |
| **1/2 成功** | ⚠️ 可用 | 备选池，配 3 次重试 |
| **0/2 且全 403/409** | ❌ 弃 | 记黑名单，不再浪费邮箱 |
| **0/2 但出现 `muse_ntm_v1_uk/eu`** | ❌ 弃（结构性） | 该地区有专属合规条款，web 注册不开放，别重试 |

**已知结论（先验，用于对照）**：

| 地区 | 已测结果 | 条款组 |
|---|---|---|
| US / CA / BR / MX / AR | ✅ 96%（含重试） | `default_v1` |
| GB | ❌ 0/2 | `muse_ntm_v1_uk` |
| DE | ❌ 0/1 | `muse_ntm_v1_eu` |
| JP / SG / AU | ❌ 0/1（早前单次） | — |

---

## 九、成本与时间

| 项 | 估算 |
|---|---|
| 单次尝试耗时 | 22–35 秒（含取码等待，视邮件到达速度） |
| 每地区 2 号（含约 1.3 倍重试） | 约 3–4 次尝试 ≈ **1.5–2 分钟** |
| 第一批 20 地区 | **约 22–30 分钟** |
| 四批（56 地区） | 约 1.5–2 小时 |
| 邮箱消耗 | 每次尝试 1 个 → 四批约 **150 个** |

---

## 十、风险与限制

1. **215 邮箱配额**：每次尝试消耗 1 个临时邮箱；跑大批前先确认额度。
2. **地区间共享同一出口池**：某地失败不代表该地永远不行，可能是抽到差 IP；因此每地至少 2 号 + 2 重试。
3. **`tx_il_v2` 组会浪费尝试**：见到它建议直接换 IP（该组实测 0% 成功）。
4. **不能拿 `oauth_csrf_token` 做预判**（已证伪，见 `S2-RESULT.md` 第六节）。
5. **同 IP 只能 1 号**：所有测试必须每尝试换 IP，否则结果无意义。

---

## 十一、★关键修正：条款组按「出口 IP 归属」判，不是按 region 参数

首轮 5 条数据已证：

| 我们传的 region | 出口 IP | confirm 返回的条款组 | 结果 |
|---|---|---|---|
| **DE** | 91.57.94.52 | **`muse_ntm_v1_uk`**（英国组！） | 403 |
| GB | 145.40.146.101 | `default_v1`（默认组） | 409 |
| GB | 81.99.247.194 | `muse_ntm_v1_uk` | 403 |

→ **服务端是按出口 IP 的地理归属决定条款组和各地区策略的，`region` 参数只是"用户声称"。**

**这意味着两件事：**
1. **测"地区"必须测"IP 的真实归属"**。Shifter 的 `country-xx` 只是"期望地区"，实际出口 IP 可能落在邻国（出现 country=de 却给 uk 组）。
2. 每个 IP 的**真实国家**必须单独记录，否则表里的"地区"是错的。

### 修正后的记录字段（新增 `ip_geo`）

```json
{
  "cc": "DE",                    // 我们请求的地区
  "ip": "91.57.94.52",           // 实际出口 IP
  "ip_country": "GB",            // ★新增：该 IP 的真实国家（ip-api / ipinfo 查）
  "ip_city": "London",           // ★新增：可选
  "tos_confirm": "ntm_create_account:muse_ntm_v1_uk+docs_v2",
  "result": "registrationBlocked"
}
```

### 修正后的判据

- 判定"某地区可用"要以 **`ip_country` 分组**，而不是 `cc`。
- 若某地区（如 DE）的 IP 全被归到 `muse_ntm_v1_uk/eu` 组 → 该地区的 Shifter 出口**结构性不可用**（换多少 IP 都一样）。
- 若某地区 IP 混入 `default_v1` → 该地区**部分可用**（取决于抽到哪类 IP）。

### 执行上加一步

每次尝试前查一次 `ip-api.com/json/<ip>`（免费、无需 key），把 `countryCode` 记进 `ip_country`；汇总时按 `ip_country` 出表。

---

## 十二、产出物

| 文件 | 内容 |
|---|---|
| `region_s4.jsonl` | 每次尝试的完整记录（逐行追加） |
| `region_s4_summary.json` | 每地区汇总（成功数/尝试数/平均耗时） |
| `har\*.har` | 每号一份完整 HTTP 归档 |
| `S4-RESULT.md`（跑完后生成） | 地区榜单总表 + 产能结论 |
