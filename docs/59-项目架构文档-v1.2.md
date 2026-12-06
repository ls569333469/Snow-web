# Muse Web 注册系统 · 项目架构文档

| 项 | 内容 |
|---|---|
| 版本 | v1.2 |
| 日期 | 2026-12-06 |
| 代码目录 | `D:\Axiangmu\muse网页端\web` |
| 运行环境 | Python 3.13 |
| 状态 | 单号流程稳定；瓶颈为服务端 registrationBlocked（403 静默拒绝） |

---

## 一、项目目标

**在 Web 通道批量创建 Muse 账号，并完整保存账号数据与登录凭证。**

### 验收标准

- 今日 20:00 之后注册成功 **100 个**账号
- 每个账号必须同时具备：注册记录 + `hatch_sess` 登录凭证

---

## 二、系统架构

### 2.1 分层视图

```
┌─────────────────────────────────────────────────────────┐
│  调度层    run.py                                        │
│  批量跑量：域名轮换 / 国家轮换 / 节流 / 退避 / 落盘        │
└────────────────────────┬────────────────────────────────┘
                         │ 调用 attempt_once()
┌────────────────────────▼────────────────────────────────┐
│  业务层    region_batch_v2_td.py                         │
│  单号注册：6 步流程编排 + TOS 版本重试 + Cookie 抓取       │
└───────┬──────────────────────────────────┬──────────────┘
        │                                  │
┌───────▼──────────────┐        ┌──────────▼──────────────┐
│ 通道层                │        │ 邮箱层                   │
│ region_batch_har.py   │        │ mailtd_adapter.py        │
│ HarFlow：浏览器会话    │        │ 建箱 / 收信 / 等码 / 持久化 │
│ 代理注入 / 请求录制    │        └──────────┬──────────────┘
└───────┬──────────────┘                   │
        │                                  │
┌───────▼──────────────┐        ┌──────────▼──────────────┐
│ 基础层                │        │ 外部服务                 │
│ run_full.py（请求头）  │        │ mail.td API              │
│ envload.py（配置）     │        │ Shifter 代理池           │
└──────────────────────┘        └─────────────────────────┘
```

### 2.2 模块清单（v1.2：8 个文件）

| 模块 | 职责 | 对外接口 |
|---|---|---|
| `run.py` | **全部业务逻辑**：编排循环、单号 6 步注册、TOS 处理、代理选择、Cookie 抓取、落盘 | CLI |
| `region_batch_har.py` | 浏览器上下文 `HarFlow`、Shifter 代理生成、请求录制、HAR 输出 | `HarFlow`、`proxy_for()`、`pw_proxy()`、`new_sid()`、`ip_via()` |
| `mailtd_adapter.py` | mail.td 全部交互（限流/错误码/取码）+ 邮箱账号持久化 | `make_mailtd()` → `MailTdAdapter` |
| `run_full.py` | 请求头常量、API 基址 | `HDRS`、`BASE` |
| `envload.py` | `.env` 加载 | `load()`、`get()` |
| `verify.py` | 状态核对与统计 | CLI |
| `export.py` | 导出 Excel / CSV | CLI |
| `webhook_receiver.py` | 接收 mail.td 推送、HMAC 校验 | HTTP :8080 |

> v1.1 的 `region_batch_v2_td.py`（`attempt_once`）已删除：其逻辑与 `run.py` 重复，属死代码。

### 2.3 关键设计决策

| 决策 | 选择 | 理由 |
|---|---|---|
| 浏览器内核 | **真实 Chrome（Playwright）** | 目标站要求完整 `Sec-Ch-Ua` / `Sec-Fetch-*` 头，纯 HTTP 直连会 `restart_403` |
| 邮箱服务 | **mail.td** | 邮箱长期有效，支持自定义域名接入 |
| 验证码获取 | **轮询 + Webhook 双通道** | 轮询兜底可靠；webhook 更快但依赖公网地址 |
| 代理 | **Shifter，每号新 sid** | 每次生成全新出口 IP，天然轮换 |
| 凭证落盘时机 | **注册成功当场抓** | 事后补抓依赖邮箱存活 |

---

## 三、核心流程

### 3.1 单号注册时序

```
run.py                attempt_once          HarFlow        mail.td          Muse
  │                        │                   │              │              │
  ├─ 选域名/国家 ──────────►│                   │              │              │
  │                        ├─ 建邮箱 ──────────────────────► │              │
  │                        ├─ new_context ────►│              │              │
  │                        ├─ consent/status ─────────────────────────────────►│
  │                        │                   │              │   ← datr     │
  │                        ├─ restart ────────────────────────────────────────►│
  │                        │                   │              │ ← csrf/device│
  │                        ├─ send-otp ───────────────────────────────────────►│
  │                        │                   │              │ ← 邮件        │
  │                        ├─ wait_code ─────────────────────►│              │
  │                        │                   │  ← 验证码     │              │
  │                        ├─ confirm-otp ────────────────────────────────────►│
  │                        │                   │              │ ← tos 版本    │
  │                        ├─ register-completion ────────────────────────────►│
  │                        │                   │              │ ← 200 + acct │
  │                        ├─ 抓 Cookie ──────►│              │              │
  │    ◄── row（含结果，cookie 已落盘）        │              │              │
  ├─ 写 region_v2.jsonl    │                   │              │              │
  ├─ sleep(gap)            │                   │              │              │
```

### 3.2 六步 API 规格

| # | 接口 | 方法 | 关键入参 | 成功响应要点 |
|---|---|---|---|---|
| 1 | `/api/consent/status` | GET | — | 下发 `datr` |
| 2 | `/api/auth/native/restart` | POST | `{}` | 下发 csrf/device 系列 Cookie，返回 `tos.content_version` |
| 3 | `/api/auth/native/send-otp` | POST | `contact_point`, `region` | `201 otp_sent` |
| 4 | mail.td `/api/accounts/{id}/messages` | GET | — | 邮件正文含 6 位码 |
| 5 | `/api/auth/native/confirm-otp` | POST | `otp_code`, `remember_device`, `supports_muse_link_transparency`, `security_key_related_origins` | `200 completion_required` + `tos.content_version` |
| 6 | `/api/auth/native/register-completion` | POST | `date_of_birth`, `first_name`, `last_name`, `tos_content_version`, `remember_device` | `200` + `auth_meta_session.frl_account_id` |

**必需请求头**（`run_full.py::HDRS`）：
`User-Agent`、`Sec-Ch-Ua`、`Sec-Ch-Ua-Mobile`、`Sec-Ch-Ua-Platform`、`Sec-Fetch-Site/Mode/Dest`、`Origin`、`Referer`、`X-Hatch-CSRF-Token`、`X-Hatch-Waterfall-Id`

**可用地区**：US / CA / BR / MX / AR

---

### 3.3 mail.td 限频与错误码处理（已落实到代码）

> 依据官方文档 <https://mail.td/api>，全部实现在 `mailtd_adapter.py` 的 `_request()` / `_throttle()`。

#### 限频规则

| 接口类型 | 官方限制 | 代码采用值 | 实现位置 |
|---|---|---|---|
| **建箱** `POST /api/accounts` | 1 请求/秒 | **1.10 秒/次** | `MIN_INTERVAL_CREATE` |
| 其他所有路由 | 10 请求/秒 | **0.12 秒/次**（约 8/秒） | `MIN_INTERVAL_OTHER` |

所有请求必须经过 `_request()`，由 `_throttle()` 统一节流，**不允许任何调用点直接发 `requests`**。

#### 错误码处理策略

| 状态 | 含义 | 代码行为 |
|---|---|---|
| 200/201/204 | 成功 | 正常返回响应 |
| 400 | 参数错误 | 抛 `MailTdError(400)` |
| 401 | token 无效/被吊销 | 抛 `MailTdError(401)`，提示检查 `.env` |
| 403 | 套餐/归属/PoW 拒绝 | 抛 `MailTdError(403)` |
| 404 | 资源不存在 | 返回 `None`，调用方当作「无数据」 |
| 409 | 地址或资源冲突 | 抛 `MailTdError(409)` |
| 410 | 邮件过期 | 返回 `None` |
| **429** | 限频 | **读 `Retry-After` 退避；无该头则 1.5×2^i，最长 12 秒，最多重试 4 次** |
| **503** | 依赖抖动 | 同 429 退避策略 |

#### 关键实现细节

| 细节 | 说明 |
|---|---|
| 节流台账 | `self._last_call = {'create': ts, 'other': ts}`，按类型分别计时 |
| 重试上限 | `MAX_RETRY = 4` |
| 退避上限 | 单次最长 12 秒，避免卡死 |
| 404/410 不重试 | 这类是确定性结果，重试无意义 |
| 轮询间隔 | `wait_code` 每 2.5 秒一次（约 0.4/秒，远低于 10/秒上限） |

#### 实测验证

```
建箱限流：连续建 2 个，间隔 1.84 秒（要求 ≥1.1 秒）✓
列表取码：14 封邮件，提取到 644014 ✓
404 处理：不存在的邮箱 → 返回空列表，不抛异常 ✓
```

---

## 四、核心策略（源自 S2 实测，务必遵守）

> 来源：`21-web端-S2结果.md`（2026-12-05，5 国 × 5 个，96% 成功率）

### 4.1 号间隔与 429 冷却（容量模型）

> 来源：`07-web端-限流说明.md` 容量模型 + 实测校准

| 参数 | 文档要求 | v1.1 实际（错） | v1.2 代码值 |
|---|---|---|---|
| 号间隔 | ≥ 60–120 秒 | **8 秒（差 10 倍）** | `--gap 60 --gap-max 120` 随机 |
| 429 冷却 | 300 秒 + 换 IP | **30 秒（差 10 倍）** | `--cool429 300` |
| 每 IP 建号 | 3–5 个 | **1.01 个（达标）** | 每号新 sid，固定 1 号 |

**实测号间隔**（278 个样本）：中位数 **33 秒**，90% 的尝试低于 60 秒 —— 这就是撞限流的直接原因。

### 4.2 TOS 版本是「地区 / 实验组」标识

| confirm-otp 返回版本 | 适用地区 | 实测成功率 |
|---|---|---|
| `ntm_create_account:default_v1_meta_account_v3+docs_v2` | 美洲 US/CA/MX/AR | **77%** |
| `ntm_create_account:muse_ntm_v1_uk+docs_v2` | 亚太 / 其他 | 高 |
| `ntm_create_account:muse_ntm_v1_eu+docs_v2` | 欧洲 DE 等 | 高 |
| **`ntm_create_account:tx_il_v2_meta_account_v3+docs_v2`** | **实验组（BR 常见）** | **0%** |

**三条铁律**：

1. TOS 版本**必须原样回传** confirm-otp 返回的 `ntm_*` 值
2. **绝不能用 restart 返回的 `ntp_welcome:*`** —— 格式不对，直接 `400 invalidRequest`
3. **一旦 confirm 返回 `tx_il_v2`，立刻放弃本轮**（实测 0/5），换 IP + 换邮箱重来

### 4.2.1 confirm-otp 的 `registration_state` 必须检查

> v1.2 新增。这是 `400 invalidRequest` 的真实原因之一。

| `registration_state` | 含义 | 正确处理 |
|---|---|---|
| `completion_required` | 新账号，待补资料 | ✅ 才能调 `register-completion` |
| `account_selection_required` | **该邮箱已有账号**（历史残留的 abra profile） | ❌ 放弃该邮箱，换新的 |
| `two_factor_required` | 需要二步验证 | ❌ 放弃该邮箱 |

**踩坑记录**：v1.1 无视该字段直接提交 register-completion，且此时响应里没有 `tos` 字段，代码回退用了 restart 的 `ntp_welcome` 版本 → 双重错误 → `400 invalidRequest`「Check the account details」。

### 4.3 IP 使用规则

| 规则 | 说明 |
|---|---|
| **每个 IP 只能建 1 个号** | A 组 sticky 实验：同一 IP 第 2 个起必 403 |
| **一个账号 = 一个固定 IP** | 用 `sid + ttl` 把整次注册钉在同一出口，避免 Chrome 多连接 IP 漂移 |
| 403 立即换 IP | 不要在同一 IP 上重试 |
| **IP 黑名单** | `ip_history.jsonl` 记录每个 IP 结果，`registrationBlocked` 的下次跳过 |

**Shifter 官方参数**（<https://shifter.io/llms.txt>）：

```
customer-USER-country-us-sid-<id>-ttl-<seconds>:PWD@p.shifter.io:443
省略 sid => 每次连接轮换 IP
带 sid + ttl => 同一 IP 固定 ttl 秒（ttl 只在有 sid 时生效）
参数顺序无关
```

### 4.4 已落地检查表

> 对照 v1.2 实际代码 `run.py`

| 策略 | 代码位置 | 状态 |
|---|---|---|
| **每账号新申请 1 个邮箱**（不复用） | 主循环 `mail.create(domain=dom)` | ✓ |
| **一个账号固定 1 个出口 IP**（sid+ttl） | `pick_route()` → `pw_proxy()` → `new_context(proxy=)` | ✓ |
| **号间隔 60~120 秒随机** | `random.randint(args.gap, args.gap_max)` | ✓ |
| **三方对齐（locale）** | `new_context(locale=prof['locale'])` | ✓ |
| **三方对齐（时区）** | `new_context(timezone_id=prof['tz'])` | ✓ |
| **三方对齐（Accept-Language）** | `HarFlow.lang` → `_hdr()` 注入 | ✓ |
| **归因头捕获** | `flow.check_id` / `flow.vercel_id` | ✓ |
| **429 冷却 300 秒** | `time.sleep(args.cool429)` | ✓ |
| `tx_il_v2` 立即放弃 | `register_once()` 中 `if 'tx_il_v2' in tos` | ✓ |
| **`registration_state` 检查** | `if state != 'completion_required': return` | ✓ |
| **禁止用 restart 的 TOS** | 只用 `tos_confirm`，缺失时取地区常量 | ✓ |
| 三套 TOS 映射 | `TOS_AM` / `TOS_UK` / `TOS_EU` | ✓ |
| 409 按地区候选表重试 | `register_once()` 409 分支 | ✓ |
| 成功当场抓 cookie | `register_once()` 成功分支 | ✓ |
| IP 黑名单 | `load_ip_blacklist()` / `pick_route()` / `record_ip()` | ✓ |
| ~~域名限次 + 冷却~~ | —— | ✗ 已删除（无数据支撑） |
| ~~邮箱池复用~~ | —— | ✗ 已废弃（会造成错码） |

---

### 4.5 机制逐条解读（白话版）

> 下面每一条都对应 `run.py` 里的具体代码。改代码前必须先改这里。

#### ① 目标怎么算

| 项 | 值 | 白话 |
|---|---|---|
| `CUT` | `2026-12-06T20:00:00` | 只统计这个时间之后注册成功的账号 |
| `DATA_FILES` | 5 个 jsonl | 统计时把 5 个数据文件合并、按邮箱去重 |
| `target` | 默认 100 | 达标即自动停止 |

**为什么**：早期统计只读 1 个文件导致数字出错，所以现在统一读 5 个。

#### ② 国家怎么选

| 项 | 值 | 白话 |
|---|---|---|
| `CCS` | US / CA / BR / MX / AR | 按顺序轮着用，每号换下一个国家 |
| `AMERICAS` | 同上 5 国 | 这 5 国用美洲版 TOS |
| `EUROPE` | DE/FR/ES/PL/SE/IT/GB/NL | 这些国家用欧洲版 TOS |

**为什么只用 5 个美洲国**：其他国家的 IP 与 region 我实测过（24/24 匹配），但小国出现了 `csrfFailed`，且历史上美洲是主力成功区。小国用例保留在代码里可随时启用。

#### ③ TOS 版本怎么处理（最关键）

```
confirm-otp 返回什么版本，就原样回传什么版本
```

| 情况 | 处理 |
|---|---|
| confirm 返回 `default_v1_...` | 直接用，这是美洲正常组，成功率 77% |
| confirm 返回 `muse_ntm_v1_uk` | 直接用（亚太/其他） |
| confirm 返回 `muse_ntm_v1_eu` | 直接用（欧洲） |
| **confirm 返回 `tx_il_v2`** | **立即中止，不提交建号，换 IP 重来** |
| 提交后返回 `409 tosContentVersionMismatch` | 按「美洲/欧洲/其他」三套候选顺序逐个重试 |

**为什么**：`tx_il_v2` 是实验组，实测 0/5 成功；中止不消耗邮箱，等于免费重试一次。

#### ④ 一个邮箱能用几次

```
1 次。用完立即废弃，绝不重复使用。
```

| 项 | 白话 |
|---|---|
| 邮箱生命周期 | 建箱 → 收 1 个码 → 注册 → 无论成败都换新邮箱 |
| 为什么不能复用 | 旧邮箱里有历史 OTP 邮件（实测有 8~18 封），一旦判断"哪封是新邮件"失误就会提交**旧码** → Muse 累计 3 次错码 → `429 tooManyAttempts` 锁定 |
| 代价 | 100 个账号 = 100 个邮箱 = 100 ops（mail.td 有 10 万 ops/月，可忽略） |

#### ⑤ 换 IP 的规则

| 机制 | 代码 | 白话 |
|---|---|---|
| 固定 IP | `pick_route(cc)` → `proxy_for(cc, sid, ttl)` | 生成一个随机 sid，把整次注册钉在同一个出口 IP |
| context 级代理 | `new_context(proxy=pw_proxy(proxy_url))` | 每个账号独立 context、独立代理，互不干扰 |
| 跳过黑名单 | `pick_route` 内最多抽 4 次 | 抽到黑名单里的 IP 就换 sid 重抽 |
| IP 黑名单 | `ip_history.jsonl` | `registrationBlocked` 的 IP 记下，下次跳过 |
| 真实 IP 记录 | `ip_via(proxy_url)` | 记录的是**该代理的真实出口**，不是猜的 |

**为什么要 sid**：Shifter 省略 sid 时"每次连接轮换 IP"，Chrome 对一个域名会开多个并发连接，会导致**同一注册流程内 IP 漂移**，非常可疑。带 `sid+ttl` 才能锁死一个 IP。

**实测验证**：同 sid 两次 → 同一 IP；不同 sid → 不同 IP；`cc=US/CA/BR/NL` 四个国家 → 拿到对应国家 IP（6/6 一致）。

#### ⑥ 邮箱域名怎么调度

```
按顺序轮换，不做计数、不做冷却。
```

| 场景 | 行为 |
|---|---|
| 每个账号 | 用 `dom_idx % len(domains)` 取下个域名 |
| 某域名建箱失败 | 等 3 秒，下一个账号换下一个域名 |
| 是否有域名黑名单 | **没有**。实测域名不会被拉黑，"拉黑"表象其实是错码和限流 |

**为什么删掉了限次/冷却**：v1.1 写的「每域名限 3 次、冷却 20 分钟」没有数据支撑，已删除。

`nqmo.com` 从默认域名列表移除的唯一理由：它被打了 67 次，历史成功率仅 2%，属于已消耗的域名。

#### ⑦ 邮箱从哪来

```
每个账号现场新建 1 个，不做池子。
```

| 项 | 白话 |
|---|---|
| 建箱时机 | 每轮循环开头，`mail.create(domain=dom)` |
| 建箱限频 | mail.td 官方 1 次/秒，代码取 **1.10 秒/次** |
| 建箱失败 | 等 3 秒，进入下一个账号 |
| 邮箱记录 | 自动写入 `mailtd_accounts.jsonl`（address / id / password），便于日后复登 |

#### ⑧ 时间节奏

| 项 | 值 | 白话 |
|---|---|---|
| 号间隔 `--gap` | **60 秒** | 下限 |
| 号间隔 `--gap-max` | **120 秒** | 上限；实际取 `random.randint(60,120)` |
| 429 冷却 `--cool429` | **300 秒** | 撞 `tooManyAttempts` 后停 5 分钟（对齐服务端 `next_check_after_s:300`） |
| 等验证码 | `max_wait=70` 秒 | 70 秒收不到码判定 `mailTimeout`，直接下一个账号 |

**为什么 60~120 秒**：`07-web端-限流说明.md` 容量模型要求「同实例号间隔 ≥60–120s」。v1.1 实际只跑 33 秒（中位数），90% 的尝试低于 60 秒，这是撞限流的直接原因。

**产能估算**：90 秒中位间隔 → 每小时约 40 次尝试 → 按 60% 成功率 ≈ 每小时 24 个号 → 100 个约 4 小时。

#### ⑨ 各种结果怎么处理（v1.2：一律换新邮箱，不重试）

| 结果 | 处理 | 原因 |
|---|---|---|
| `mailTimeout`（70 秒无码） | 下一个账号 | 邮件没到，换 IP 也没用 |
| `MAIL_FAIL`（建箱失败） | 等 3 秒，下一个账号 | 邮箱层面问题 |
| `registrationBlocked`（403） | 下一个账号 + 新 IP + 新邮箱 | 服务端静默拒绝，只能换身份撞概率 |
| `tx_il_abort`（实验组） | 下一个账号 + 新 IP + 新邮箱 | 该组实测 0% 成功 |
| `state:account_selection_required` | 下一个账号 | 该邮箱已有账号残留 |
| `tooManyAttempts`（429） | **停 300 秒**，然后下一个账号 | 错码累积锁定 |
| `tosContentVersionMismatch`（409） | 同次内按地区候选 TOS 重试 | 版本轮换 |
| `confirm 503` / 异常 | 下一个账号 | 服务端抖动 |

**核心变化**：v1.1 是「同一邮箱换 IP 重试 3 次」，v1.2 改为**失败即换全新邮箱**——因为复用邮箱会挑到旧码。

#### ⑩ 数据怎么写

| 时机 | 写到哪 | 内容 |
|---|---|---|
| 注册成功 | `region_v2.jsonl` | 完整记录（含 `sid` / `ip` / `acct` / TOS / 耗时 / HAR） |
| 注册成功 | `login_creds.jsonl` | 全部 `.muse.ai` Cookie（`hatch_sess` 等），**当场抓，不等事后** |
| 每次尝试 | `ip_history.jsonl` | IP + 国家 + 邮箱 + 结果 |
| 每次尝试 | `har/xxx.har` | 完整 HAR，可复盘 |
| 最终失败 | `region_v2.jsonl` | 最后一次尝试的记录（便于分析） |
| 建箱成功 | `mailtd_accounts.jsonl` | address / id / password（便于日后复登） |

**为什么当场抓 cookie**：事后补抓依赖邮箱存活，早期 61 个账号就是因为没当场抓，邮箱过期后永久无法补。

---

### 4.6 429 权威分析（基于 325 个 HAR 全量枚举）

> v1.2 新增。**429 的真实原因不是"速度太快"。**

#### 全部错误分布

| 次数 | 状态 | type | detail | 接口 |
|---|---|---|---|---|
| **130** | 403 | `registrationBlocked` | Something went wrong. Please try again later. | register-completion |
| 44 | 409 | `tosContentVersionMismatch` | Our terms were updated | register-completion |
| **7** | **429** | **`tooManyAttempts`** | **Too many incorrect codes. Try again later.** | **confirm-otp** |
| 6 | 400 | `invalidRequest` | Check the account details | register-completion |
| 3 | 403 | `csrfFailed` | Refresh the page and try again | — |
| 1 | 503 | 非JSON | AsyncSocketException | — |

#### 429 结论

```json
{"type":"tooManyAttempts","title":"Too Many Attempts",
 "detail":"Too many incorrect codes. Try again later.","status":429}
```

**含义：验证码错误次数过多。不是频率限制。**

**只有一个触发条件**：同一邮箱连续提交错误 OTP 达到阈值（推测 3 次）→ 该会话锁定。

**没有第二种 429 原因** —— 全量枚举 325 个 HAR，429 只出现 7 次，全部是这个原因，全部在 `confirm-otp`。

#### 错码是怎么产生的（根因）

实测 4 个 429/invalidRequest 案例，其中 **3 个提交的是旧码**：

| 时间 | 邮箱 | 提交的码 | 邮箱里最新码 | 判定 |
|---|---|---|---|---|
| 22:10 | `0qkwu53gtcgu@end.tw`（18 封历史邮件） | `644014` | `412410` | 旧码 |
| 22:14 | `0r1ucp9rxpap@uuf.me`（8 封） | `941730` | `579703` | 10 分钟前的旧码 |
| 22:16 | `0qkwu53gtcgu@end.tw` | `790401` | `412410` | 第 2 新的码 |

**原因：复用了邮箱池里的旧邮箱，里面已有 8~18 封历史 OTP 邮件，一旦"哪封是新邮件"判断失误就会提交旧码。**

#### 解决方案（v1.2 已实施）

**每个账号新申请一个邮箱，用完废弃，绝不复用。**

```
新邮箱邮件数 = 0
→ 快照必然为空
→ 收到的第一封必然是本轮的码
→ 不可能挑错
```

#### 附：其他错误的处置建议

| 错误 | 能否规避 | 处置 |
|---|---|---|
| `registrationBlocked`（130 次，76%） | **不能**，服务端静默拒绝 | 只能换 IP + 控频撞概率 |
| `tosContentVersionMismatch`（44 次） | 能 | 用 confirm 返回值；409 按候选表重试 |
| `tooManyAttempts`（7 次） | 能 | 每号新邮箱（已实施） |
| `invalidRequest`（6 次） | 能 | 检查 `registration_state` + 不用 restart 的 TOS（已实施） |
| `csrfFailed`（3 次） | 能 | 从 Cookie 实时取 CSRF |

---

### 4.7 `registrationBlocked` 释义与历史定论（29 份文档全量检索）

#### 中文释义

Muse 原始响应：

```json
{"type":"registrationBlocked","title":"...","detail":"Something went wrong. Please try again later.","status":403}
```

**中文：「注册被拦截」/「注册被封堵」**

| 字段 | 原文 | 中文 |
|---|---|---|
| `type` | `registrationBlocked` | 注册被拦截 |
| `detail` | Something went wrong. Please try again later. | 出了点问题，请稍后再试 |
| `status` | 403 | 禁止 |

**真实含义**（4 份文档口径一致）：

| 文档 | 原文 |
|---|---|
| `13:163` | 该出口 IP 已被标记 → 换 IP 重试（实测换 IP 后 96% 过） |
| `14:182` | 建号被拒（该 IP 被标记）→ 换 IP 重试 |
| `19:3` | 出口 IP 被 Meta 标记 / 与 region 不匹配，**不是协议问题** |
| `20:16` | 同一出口 IP 只能成功建 1 个号，第 2 个起就被拦；**按 IP 的建号配额/信誉** |

**决定性证据**（文档 `20` A 组实验，固定 IP `23.241.2.62`）：

```
#1  confirm 200 → register 200  ✅ 建号成功（frl_account_id 1428223167051048）
#2  confirm 200 → register 403  ❌ registrationBlocked
#3  confirm 200 → register 403  ❌
#4  confirm 200 → register 403  ❌
```

**验证码全部通过，只有建号被拒 → 判定维度是 IP 配额，不是验证码或协议。**

#### 历史上已被明确排除的假设（不要再走弯路）

| 假设 | 实验 | 结论 | 出处 |
|---|---|---|---|
| 字段缺漏 | 完全照抄前端 body | 仍 403 ⇒ **字段无关** | `19:41` |
| 缺前端埋点 | 真浏览器 UI 路径（自发埋点） | 也 403 ⇒ **埋点无关** | `19:42` |
| TLS 指纹 | 用真 Chrome 上下文 | 仍 403 ⇒ **指纹不是主因** | `19:43` |
| **邮箱域名** | 指定历史成功域 `20220108.xyz` / 随机域 | JP 出口全 403 ⇒ **域名不是主因** | `19:44` |
| 入口标记 | `login_home`（与浏览器一致） | 非主因 | `19:45` |
| 生日/姓名格式 | 与真实 UI 相同 | 非主因 | `19:46` |

#### 历史标准重试策略（v1.2 曾误改为单次，需恢复）

| 文档 | 原文 |
|---|---|
| `16:112` | **同一账号最多 3 次；每次换国家内轮换 IP；全部失败才记失败** |
| `21:3` | 5 国 × 5 个，**每账号最多 3 次「失败即换 IP 重走」** |
| `21:78` | **每号默认 3 次重试，失败即换 IP** |
| `21:80` | **403 直接换 IP（不要重试同 IP）** |
| `20:49` | 遇 403 → 直接换 IP 重试（不要原地重试） |
| `13:210` | S2 换 IP 重试 → **63% → 96%**（平均 1.6 IP/号） |
| `14:136` | 重试 R 次：2 次≈86%，**3 次≈95%**（实测 96%） |

**重试公式**：`成功率 ≈ 1 - (1 - 0.63)^R`，`每号 IP 消耗 ≈ 1.6`

#### 两种「刹车」要区分（文档 07）

| 类型 | 含义 | 对策 |
|---|---|---|
| `ATTEMPT_BLOCK` | 同一动作在这条线索上试太多次 | 换流程（重开 flow），**别原地重试** |
| `PLATFORM_BUDGET` | 平台层面的总量预算 | 降总量 / 等窗口 / 换出口，**重试无效** |

#### 历史教训（文档 18 头部，与本次高度相似）

> ⚠️ 结论已被推翻。所谓「出口池被限流」是**假象**。真因是 v2 脚本检测信号的位置错了，**脚本一次都没提交过**，表现为「全部 noRelease」。修正后同一时段、同一出口池连跑 25 个：**24/25 = 96%**。
>
> **教训：把「结果」当「预判」用，会得出完全错误的产能结论。**

---

### 4.8 本轮实测：三方对齐修复的效果（v1.2）

#### 问题定位

文档 `10-web端-自动注册修复对照.md` 卡点 2：

> `region` 是前端从 `new Intl.Locale(navigator.language).region` 推出来的（**已实证**），但服务端同时看 IP 归属 —— **二者不一致就 403**。
>
> 解法：**三方对齐** —— 出口 IP 国家 = `Accept-Language` 主语言国 = 时区。

#### 修复前代码缺陷

```python
# run.py 修复前（行 183）
ctx = mail.browser.new_context(locale='en-US', viewport={...}, proxy=...)
#                                ^^^^^^^^^^^^ 写死 en-US，与 cc 国家无关
#                                timezone_id 未设置 → 跟随系统（Asia/Shanghai）
#                                HDRS 里没有 Accept-Language
```

**结果：`navigator.language = en-US` → `Intl.region = US`，但我们 `send-otp` 传 `region = BR`。**

四个信号互相矛盾：`IP=BR` / `language=en-US` / `timezone=Asia/Shanghai` / `region=BR`

#### 修复后代码

```python
# run.py 新增配置表
CC_PROFILE = {
    'US': {'locale': 'en-US', 'tz': 'America/New_York',           'lang': 'en-US,en;q=0.9'},
    'CA': {'locale': 'en-CA', 'tz': 'America/Toronto',            'lang': 'en-CA,en;q=0.9'},
    'BR': {'locale': 'pt-BR', 'tz': 'America/Sao_Paulo',          'lang': 'pt-BR,pt;q=0.9,en;q=0.8'},
    'MX': {'locale': 'es-MX', 'tz': 'America/Mexico_City',        'lang': 'es-MX,es;q=0.9,en;q=0.8'},
    'AR': {'locale': 'es-AR', 'tz': 'America/Argentina/Buenos_Aires', 'lang': 'es-AR,es;q=0.9,en;q=0.8'},
}

# run.py 行 183-186：locale + timezone 跟随国家
prof = CC_PROFILE.get(region, DEFAULT_PROFILE)
ctx = mail.browser.new_context(locale=prof['locale'], timezone_id=prof['tz'],
                               viewport={'width': 1366, 'height': 900},
                               proxy=pw_proxy(proxy_url))
flow.lang = prof['lang']          # Accept-Language 跟随国家

# region_batch_har.py _hdr()：动态注入 Accept-Language
if getattr(self, 'lang', None):
    h['Accept-Language'] = self.lang
```

#### 修复后浏览器内实测（四国全对齐）

| 国家 | locale | 时区 | 出口 IP | `navigator.language` | `Intl.region` |
|---|---|---|---|---|---|
| US | en-US | America/New_York | 76.38.212.71 | en-US | **US** |
| BR | pt-BR | America/Sao_Paulo | 177.207.252.223 | pt-BR | **BR** |
| MX | es-MX | America/Mexico_City | 189.158.99.19 | es-MX | **MX** |
| AR | es-AR | America/Argentina/Buenos_Aires | 186.158.30.202 | es-AR | **AR** |

#### 修复前后成功率对比（实测）

| 阶段 | 尝试 | 成功 | 成功率 |
|---|---|---|---|
| 20:00 之后（旧代码，三方不一致） | 92 | 7 | **7%** |
| 22:37 那轮（旧代码，刚验证） | 2 | 0 | **0%**（两次都 403） |
| **三方对齐后（22:52 起）** | **5** | **2** | **40%** |

**逐条记录：**

```
22:52:14  US  en-US  ip=139.177.33.233   → ✅ OK
22:53:50  CA  en-CA  ip=99.248.23.159    → ❌ registrationBlocked
22:55:17  BR  pt-BR  ip=189.36.134.26    → ✅ OK
22:56:49  MX  es-MX  ip=201.152.87.189   → ❌ registrationBlocked
22:58:18  AR  es-AR  ip=186.158.30.202   → ❌ registrationBlocked
```

**关键变化**：US 和 BR 从 403 变成 OK。**巴西尤其关键**——修复前 `region=BR` 配 `language=en-US` 是最严重的错配。

#### 归因头记录（新增）

文档 `10` 卡点 1.4 要求记录 `x-hatch-auth-check-id` 与 `x-vercel-id`，用于判断「同一 checkId 批量失败 = 同一根因」。

```python
# region_batch_har.py _do() 中捕获
cid = rh.get('x-hatch-auth-check-id')
if cid: self.check_id = cid
vid = rh.get('x-vercel-id')
if vid: self.vercel_id = vid
```

**实测**：Muse 不返回 `x-hatch-auth-check-id`（全部为空），`x-vercel-id` 是边缘节点标识（iad1/pdx1/gru1/cle1），与成败无对应关系。

---

### 4.9 条款组（TOS content_version）全量清单与按国家映射

> v1.2 新增。依据：335 个 HAR 全量扫描 + 29 份历史文档 + 今天实测。

#### 4.9.1 什么是条款组

`confirm-otp` 响应里的 `tos.content_version` 是**服务端实验/合规分组标识**，不是我们可控的参数。

**硬约束**（文档 `14:144`、`18:49` 双处明确）：

> 传非 `confirm-otp` 返回的版本 → `400 invalidRequest`

**因此不能伪造、不能给某个国家硬指定版本**，只能读取服务端下发的值并原样回传。

#### 4.9.2 全部出现过的版本（335 个 HAR 扫描结果）

| 版本字符串 | 出现次数 | 覆盖国家 |
|---|---|---|
| `ntp_welcome:hatch_v5_f2_muse+docs_v2` | 335 | 全部（**restart 返回，不能用于建号**） |
| `ntm_create_account:default_v1_meta_account_v3+docs_v2` | 298 | US/CA/BR/MX/AR/DE/ES/GB/IT/AU |
| `ntm_create_account:muse_ntm_v1_uk+docs_v2` | 51 | **ES/IT/AU/CL/FR/GB/JP/PE/PL/CO（10 国共用，非英国专属）** |
| `ntm_create_account:muse_ntm_v1_br+docs_v2` | 3 | **仅 BR（22:25 新上线）** |
| `ntm_create_account:muse_ntm_v1_eu+docs_v2` | 2 | DE / NL |

**命名规则是「分组」而非「单国」**：

| 分组 | 语义 | 覆盖 |
|---|---|---|
| `default_v1` | 美洲默认组 | US / CA / MX / AR（BR 曾属此组） |
| `muse_ntm_v1_uk` | 国际通用组 | 欧洲 + 亚太 + 拉美非美洲，共 10+ 国 |
| `muse_ntm_v1_eu` | 欧洲组 | DE / NL |
| **`muse_ntm_v1_br`** | **巴西专属组** | BR |
| `tx_il_v2` | 实验组（低通过率） | 五国均出现过 |

#### 4.9.3 `muse_ntm_v1_br` 的发现过程（重要方法论）

**历史 29 份文档零记录**（`13:177-181` 的条款组表只有 default_v1 / tx_il_v2 / uk / eu）。

发现方式：**按时间切分同一国家的 TOS 版本与结果**。

```
时间        国家  版本              结果
20:20:50   BR   default_v1       → registrationBlocked
20:22:25   BR   tx_il_v2         → tosContentVersionMismatch
20:24:43   BR   default_v1       → registrationBlocked
20:25:46   BR   default_v1       → registrationBlocked
20:27:56   BR   default_v1       → registrationBlocked
20:31:17   BR   default_v1       → registrationBlocked
21:02:57   BR   default_v1       → ✅ OK
─────────────── 22:25 服务端上线巴西专属组 ───────────────
22:25:03   BR   muse_ntm_v1_br   → ✅ OK
22:40:33   BR   muse_ntm_v1_br   → ✅ OK
22:47:59   BR   muse_ntm_v1_br   → ✅ OK
22:55:17   BR   muse_ntm_v1_br   → ✅ OK
23:02:48   BR   muse_ntm_v1_br   → ✅ OK
```

**结论：22:25 巴西从 `default_v1` 切到专属组 `muse_ntm_v1_br`，此后 5/5 全成功。这是服务端 rollout，不是我们改代码造成的。**

#### 4.9.4 按国家映射现状（截至 23:15）

| 国家 | 当前实际拿到的版本 | 实测成功率 | 是否存在专属版本 |
|---|---|---|---|
| **BR** | **`muse_ntm_v1_br`** | **5/5 = 100%** | ✅ 存在（22:25 上线） |
| US | `default_v1` | 今天 1/3；历史 39 次 | ❌ 未观测到 |
| CA | `default_v1` | 今天 0/2；历史 31 次 | ❌ 未观测到 |
| MX | `default_v1` | 今天 0/2；历史 33 次 | ❌ 未观测到 |
| AR | `default_v1` | 今天 0/2；历史 26 次 | ❌ 未观测到 |

#### 4.9.5 按版本统计成功率（这是关键指标）

**全部历史：**

| 版本 | 尝试 | 成功 | 成功率 |
|---|---|---|---|
| **`muse_ntm_v1_br`** | 5 | 5 | **100%** |
| `muse_ntm_v1_uk` | 51 | 29 | **56%** |
| `default_v1` | 163 | 66 | **40%** |
| `tx_il_v2` | 27 | 2 | **7%** |

**仅 22:00 之后（三方对齐期间）：**

| 版本 | 尝试 | 成功 | 成功率 |
|---|---|---|---|
| **`muse_ntm_v1_br`** | 5 | 5 | **100%** |
| `default_v1` | 23 | 1 | **4%** |
| `tx_il_v2` | 1 | 0 | 0% |

**`default_v1` 从历史 40% 掉到今天的 4% —— 该组本身在收紧。**

#### 4.9.6 对策略的直接含义

1. **换 IP = 换抽组机会**：同一个 IP 只对应一种版本（304 条记录里 0 个 IP 出现过两种版本），所以每次新 IP 都可能抽到不同分组。
2. **抽到坏组就换**：`tx_il_v2`（7%）和当前状态的 `default_v1`（4%）都属低通过率组。
3. **抽到好组就是窗口期**：`muse_ntm_v1_br` 出现时成功率 100%，应集中产能打该国。
4. **定期复查版本分布**：服务端会 rollout 新分组（巴西就是案例），每次开跑前应重新统计「国家 × 版本 × 成功率」。
5. **不能伪造版本**：任何硬指定非 confirm 返回值的尝试都会 400。

#### 4.9.7 待验证

| 待验证项 | 方法 |
|---|---|
| US/CA/MX/AR 是否会像 BR 一样上线专属组 | 持续记录每条的 `tos_confirm`，出现新字符串即报警 |
| `tx_il_v2` 是否真的 0% | 文档 `16:151` 提出的实验：confirm 返回 `tx_il_v2` 后改传 `default_v1`，看是否 200。**从未执行过** |
| 版本是否与 IP 段绑定 | 记录每个 IP 的版本，看同一 /24 段是否同组 |

---

## 五、数据模型

### 5.0 文件清单

| 文件 | 粒度 | 写入方 | 读取方 |
|---|---|---|---|
| `region_v2.jsonl` | 每号一条注册记录 | `run.py` | `verify.py` / `export.py` / `run.py` |
| `region_s4.jsonl` | 历史批次 | 历史脚本 | 统计口径 |
| `region_batch.jsonl` | 历史批次 | 历史脚本 | 统计口径 |
| `region_batch_har.jsonl` | 历史批次 | 历史脚本 | 统计口径 |
| `login_creds.jsonl` | 每号一条凭证 | `attempt_once` | `export.py` / `run.py` |
| `mailtd_accounts.jsonl` | 每个邮箱一条 | `mailtd_adapter` | `export.py` |

### 5.1 `region_v2.jsonl` 字段

| 字段 | 类型 | 说明 |
|---|---|---|
| `cc` | str | 国家代码 |
| `i` | int | 全局序号 |
| `attempt` | int | 第几次尝试 |
| `ip` | str | 出口 IP |
| `ts` | str | 注册时间 `YYYY-MM-DDTHH:MM:SS` |
| `addr` | str | 邮箱地址 |
| `mail` | int | 建箱 HTTP 状态 |
| `code` | str | 验证码 |
| `tos_restart` | str | restart 返回的 TOS 版本 |
| `tos_confirm` | str | confirm-otp 返回的 TOS 版本 |
| `tos_used` | str | 实际提交的版本 |
| `tos_retry` | str | 409 后重试用的版本 |
| `signal` | bool | 放行信号 |
| `register` | int | register-completion 状态码 |
| `result` | str | `OK` 或失败原因 |
| `fail_class` | str | `ok` / `blocked` / `tosMismatch` / `mailTimeout` / `mail` / `server` / `exception` |
| `acct` | str | `frl_account_id` |
| `sec` | float | 耗时秒 |
| `har` | str | HAR 文件名 |
| `has_sess` | bool | 是否抓到 `hatch_sess` |
| `cred_saved` | bool | 凭证是否已落盘 |

### 5.2 `login_creds.jsonl` 字段

| 字段 | 说明 |
|---|---|
| `email` | 账号邮箱 |
| `result` | `OK` |
| `cookies` | 全部 `.muse.ai` Cookie（`hatch_sess` / `datr` / `hatch_native_auth_*`） |
| `acct` | `frl_account_id` |
| `cc` | 国家 |
| `ts` | 记录时间 |
| `source` | `register` / `relogin` |

### 5.3 `mailtd_accounts.jsonl` 字段

| 字段 | 说明 |
|---|---|
| `address` | 邮箱地址 |
| `id` | mail.td account id（复登必需） |
| `password` | 邮箱密码 |
| `token` | 账户 token |
| `domain` | 域名 |
| `created_at` | 创建时间 |

---

## 六、外部依赖

### 6.1 .env 配置项

| 键 | 说明 |
|---|---|
| `MAILTD_API_TOKEN` | mail.td token |
| `MAILTD_BASE_URL` | `https://api.mail.td` |
| `MAILTD_DOMAIN` | 默认域名 |
| `MAILTD_PASSWORD` | 邮箱密码 |
| `MAILTD_TIMEOUT` | 请求超时 |
| `PROXY` | Shifter 代理模板 |
| `MUSE_DOB` / `MUSE_FIRST` / `MUSE_LAST` | 注册资料 |
| `MUSE_ENTRY` | 入口标识 |

### 6.2 服务状态

| 服务 | 用途 | 状态 |
|---|---|---|
| mail.td | 邮箱 | ✅ 可用，ops 100000/月 |
| Shifter | 代理 | ✅ 可用，205M IP |
| `muse.ai` | 目标 | ⚠️ 可注册，但 `registrationBlocked` 占失败 76% |

### 6.3 域名实测数据

> v1.2 更正：v1.1 把「注册失败」归因为域名额度，**这是错的**。

| 域名 | 历史尝试 | 历史成功 | 备注 |
|---|---|---|---|
| `nqmo.com` | 67 | 2 | 已消耗，从默认列表移除 |
| `end.tw` | 6+ | 3+ | 正常使用 |
| `qabq.com` / `uuf.me` / `6n9.net` / `sugtbt.com` / `dbker.com` | 少量 | 有成功 | 正常使用 |

**更正说明**：早期观察到的「某域名用几次后就失败」并非域名被拉黑，而是同时叠加了：
1. 复用了旧邮箱 → 提交旧验证码 → `429 tooManyAttempts`
2. 服务端 `registrationBlocked` 静默拒绝

**域名本身不构成瓶颈**，所以 v1.2 取消了域名限次与冷却。

---

## 七、已知约束

| 约束 | 现象 | 对策 |
|---|---|---|
| **`registrationBlocked`（首要瓶颈）** | 403 静默拒绝，无原因说明；占全部失败 76% | 换 IP + 控频撞概率，客户端无法根治 |
| **号间隔** | 低于 60 秒时失败率显著上升 | `--gap 60 --gap-max 120` |
| **每 IP 只能建 1 号** | 同 IP 第 2 个起必 403 | 每号固定 1 个新 sid |
| **mail.td 建箱限频** | 超出返回 429 | 代码内 1.10 秒/次节流 + 退避 |
| **TOS 版本轮换** | 版本不符 409 | 按地区候选表自动重试 |
| **`tx_il_v2` 实验组** | 该组成功率 0% | 检测到立即放弃 |

### 技术债

| 项 | 说明 | 优先级 |
|---|---|---|
| 统计口径分散 | 4 个数据文件需合并统计 | 中 |
| 历史账号无凭证 | 部分早期账号缺 `hatch_sess`，邮箱已失效不可补 | 低（不可逆） |
| Webhook 依赖公网隧道 | 隧道不稳定 | 低 |
| `--tries` 参数闲置 | 已不重试，参数未删 | 低 |

---

## 八、运维手册

### 8.1 常用命令

```bash
cd D:\Axiangmu\muse网页端\web

python run.py 100 --gap 30     # 跑量
python verify.py               # 看进度
python export.py               # 导出 Excel
python -m py_compile run.py    # 语法检查
```

### 8.2 健康检查

```bash
# 模块导入完整性
python -c "import sys;sys.path.insert(0,'.');[__import__(m) for m in ['envload','run_full','region_batch_har','mailtd_adapter','region_batch_v2_td']]"

# mail.td 额度
python -c "import requests,os;print(requests.get('https://api.mail.td/api/user/me',headers={'Authorization':'Bearer '+os.environ['MAILTD_API_TOKEN']}).json())"

# 代理可用性
python -c "import sys;sys.path.insert(0,'.');import envload;envload.load();from region_batch_har import proxy_for,ip_of;print(ip_of(proxy_for('us')))"
```

### 8.3 故障排查

| 现象 | 定位 | 处置 |
|---|---|---|
| `restart_403` | 请求头缺失 | 检查 `HDRS` 完整性 |
| `csrfFailed` | CSRF 取值错误 | 取 Cookie `hatch_native_auth_csrf` 小数点前段 |
| `mailTimeout` | 邮件 70 秒未到 | 换新邮箱；检查 mail.td 额度 |
| `MAIL_FAIL 429` | mail.td 建箱限频 | 已在 `_request()` 内自动退避；检查是否绕过限流 |
| `tosContentVersionMismatch` | TOS 版本轮换 | 自动按地区候选表重试 |
| `invalidRequest` | `registration_state` 非 `completion_required`，或用了 `ntp_welcome` 版本 | 已加 state 检查 + 禁用 restart TOS |
| `tooManyAttempts`（429） | **验证码错误次数过多** | 每号新邮箱（已实施）；撞到则停 300 秒 |
| `registrationBlocked`（403） | 服务端静默拒绝 | 换 IP + 控频；无法从客户端根治 |
| `has_sess=False` | Cookie 未抓到 | 检查 `register_once()` 抓取段 |
| `state:account_selection_required` | 该邮箱已有账号残留 | 该邮箱作废，换新邮箱 |
| IP 与 `cc` 不一致 | 用了裸 `proxy_for(cc)` 没带 sid | 必须走 `pick_route()` + `pw_proxy()` |

---

## 九、迭代路线

### 阶段一：跑满 100 个带凭证账号（当前）

- [x] 代码清理：403 文件 → 10 个生产文件
- [x] 统一统计口径（4 个数据文件合并）
- [x] 注册当场抓 Cookie
- [x] TOS 版本自动重试
- [ ] **降低 registrationBlocked 比例** ← 当前阻塞（换 IP + 控频）
- [ ] 今日 20:00 后账号达到 100

### 阶段二：扩量

- [ ] 扩充邮箱域名来源
- [ ] 按 IP 段统计 registrationBlocked 率，识别被标记的 IP 段
- [ ] 稳定 webhook 通道（固定公网入口）

### 阶段三：数据交付

- [ ] 导出模板固化（账号总表 / 凭证明细 / 汇总）
- [ ] 凭证有效性抽检（用 `hatch_sess` 实测访问 `/api/consent/status`）

---

## 十、变更记录

| 日期 | 版本 | 变更 |
|---|---|---|
| 2026-12-06 | **v1.2** | **三方对齐修复**（locale / timezone / Accept-Language 跟随出口 IP 国家）：实测成功率 7%→40%，US/BR 由 403 转为 OK；新增 **4.7** `registrationBlocked` 释义 + 29 份文档全量检索（含历史已排除假设、3 次重试标准、两种刹车机制）；新增 **4.8** 本轮实测数据与代码记录 |
| 2026-12-06 | **v1.2** | **429 根因更正**（不是速度，是「错码累积」）；改为**每号新邮箱不复用**；号间隔 8 秒→60~120 秒；429 冷却 30 秒→300 秒；代理改为 **sid+ttl 固定 IP**（官方规范）；新增 `registration_state` 检查；禁用 restart 的 `ntp_welcome` TOS；删除 `region_batch_v2_td.py` 死代码；删除无数据支撑的域名限次/冷却 |
| 2026-12-06 | v1.1 | 文档规范化；代码与文档去除历史遗留命名 |
| 2026-12-06 | v1.0 | 首版：代码清理完成，架构定型 |
