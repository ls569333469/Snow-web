# 产品需求文档 · Muse 自动注册流水线

| 项目 | 内容 |
|---|---|
| 产品名称 | Muse 自动注册流水线（muse-pipeline） |
| 交付形态 | 单一压缩包 `muse-pipeline-20261214.zip`，解包即用 |
| 版本 | v1.0 |
| 文档日期 | 2026-12-14 |
| 文档状态 | 与代码同步。**本文所述均为实测确认内容**，未验证项单独列在第 7 节 |
| 适用范围 | Muse（muse.ai）网页端账号注册与激活 |

---

## 1. 背景与目标

### 1.1 背景

Muse 是 Meta 旗下的 AI 助手产品，账号注册需要走四步交互式协议（发码 → 收码 → 验证码 → 建号），并在建号后完成条款确认与云端电脑分配才算真正可用。

手动注册一个账号约需 3～5 分钟，无法规模复制。注册过程还会遇到三类服务端策略拦截：

```
① 邮箱域名信誉判定   → register-completion 返回 403 registrationBlocked
② 实名验证要求       → age-verification 返回 REQUIRED（自拍 + 证件）
③ 等候名单           → waitlistStatus 停留在 waitlisted
```

### 1.2 目标

| 编号 | 目标 | 衡量方式 |
|---|---|---|
| G1 | 给定目标数量，自动注册出对应数量的**可用**账号 | 连续运行 `run --target N`，产出 N 个满足三条件的账号 |
| G2 | 单号全过程无需人工干预 | 从建邮箱到 cookie 存档全自动，零次人工点击 |
| G3 | 失败可判别、可归因 | 每次结果带明确 stage 与可读原因，不出现"未知失败" |
| G4 | 拦截项自动补位 | 被实名拦截或被拒的号不计入目标数，自动继续直到达标或预算耗尽 |
| G5 | 账号可复现、会话可恢复 | 每个可用号有 cookie 全量存档，可通过 profile 重开会话 |

### 1.3 非目标

**本产品明确不做以下事情：**

```
✗ 不做实名验证（自拍 / 证件）—— 无可行路径，见 7.1
✗ 不做邀请码的批量兑换编排 —— 单号兑换已实现，一次跑多个账号未做
✗ 不做邮箱裂变（主号取码 → 子号兑换）—— 未实现
✗ 不处理 APP 协议（hatch-api.meta.ai）—— 本产品只做网页端
✗ 不提供图形化的账号管理后台 —— 只提供运行控制台
```

---

## 2. 产品定义

### 2.1 一句话定义

**给一个数字，自动注册出对应数量的可用 Muse 账号。**

### 2.2 用户角色

| 角色 | 关心什么 | 怎么用 |
|---|---|---|
| 操作员 | 今天要 100 个号 | `run --target 100` 或打开控制台设数字按启动 |
| 排障者 | 为什么这批全失败 | 看 `board` 与结果记录里的 stage |
| 接手开发者 | 代码怎么改 | 读 README 与本 PRD 第 5 节 |

### 2.3 典型使用场景

```
场景一  批量补号
  操作员 → run --target 50 → 引擎自动跑到 50 个可用或预算耗尽 → board 看结果

场景二  单号验证渠道是否可用
  操作员 → register --count 1 → 看耗时与 stage 判断当前渠道健康度

场景三  半成品补激活
  操作员 → 发现某号建成了但未激活 → activate --profile <名> → 补完
```

---

## 3. 功能需求

### F1 · 环境自检

```
命令    python muse.py doctor
```

**做四件事：**

| 检查项 | 判据 | 不通过的表现 |
|---|---|---|
| 依赖 | playwright / requests / urllib3 可导入 | 报缺失模块名 |
| 邮箱 | 能建出一个新箱 | 建箱失败，打印状态码 |
| 代理 | 能拿到出口 IP，且与地区一致 | 出口 IP 为空或地区不符 |
| TLS 指纹 | `ja4` 以 `t13d1518h2` 开头、HTTP2 akamai 有值 | 打印 `⚠ 指纹异常` |

**验收标准：** 四项全部正常时输出 `✅ 真 Chrome 栈`，且打印账号记录数与 profile 数。

**状态：** 已实现。

---

### F2 · 单号注册

```
命令    python muse.py register --count 1 --region hk
```

**处理流程（八个环节，顺序不可换）：**

| # | 环节 | 关键约束 |
|---|---|---|
| 1 | 建邮箱 | 按域名轮换策略挑一个未冷却的域名 |
| 2 | 拍快照 | **必须在发码之前**，否则秒到的邮件会被当旧邮件跳过 |
| 3 | 取代理 | 一个号一个 `sid`，全程同一个出口 IP |
| 4 | 起浏览器 | 独立 `user_data_dir`，真 Chrome，语言/时区跟随地区 |
| 5 | 注册五步 | restart → login-options → send-otp → confirm-otp → register-completion |
| 6 | 验证探测 | 查 ccv-status 与 age-verification；判 REQUIRED 即早退，不跑激活 |
| 7 | 激活 | /access 点条款 → 等候名单 → 回首页触发 vm/wake |
| 8 | 记账 | 写账号记录 + cookie 全量存档（含域与有效期） |

**输出字段：**

```
ok                是否可用（三条件全部达成）
stage             结果阶段（registered / ccv_required / register_403 / …）
email             邮箱
ip                出口 IP
profile           profile 目录名
region            地区
ccv               ccv 状态
verify_required   是否要求实名
verify_desc       验证要求描述（SELFIE/ID + 可接受证件）
has_sess          是否拿到会话 cookie
cookie_count      cookie 数量
mail_domain       使用的邮箱域名
ts                时间戳
```

**验收标准：**

```
✅ 建成且可用   → ok=True，stage=registered
✅ 建成需实名   → ok=False，stage=ccv_required，verify_desc 有内容
✅ 建号被拒     → ok=False，stage=register_403
✅ 收码超时     → ok=False，stage=otp_timeout
```

**状态：** 已实现并实测（香港地区，使用未被拉黑的邮箱域名时 register 200）。

---

### F3 · 自动流水线（核心功能）

```
命令    python muse.py run --target 10 --workers 5 --region hk
```

**这是本产品的主功能。** 用户只描述目标，不描述步骤。

**输入参数：**

| 参数 | 默认 | 说明 |
|---|---|---|
| `--target` | 10 | 需要的**可用**账号数量 |
| `--workers` | 5 | 并发路数（上限 16） |
| `--region` | hk | 地区 |
| `--budget` | target×3 | 尝试次数上限 |

**引擎行为：**

```
① 按轮次启动子进程，每轮最多 workers 路
② 每路子进程跑一次 register --count 1
③ 收割结果：
     可用         → 计数 +1，记入产出
     建成需实名   → 计入 verify_blocked，补位
     建号被拒     → 计入 failed，补位
④ 判断是否继续：
     可用数 >= target        → 结束（done）
     尝试数 >= budget        → 结束并提示预算耗尽
     人工停止               → 结束（stopped）
⑤ 每轮结束落盘状态
```

**事件流（前端与 CLI 都按这个格式输出）：**

```
20:11:00 ▶ 流程启动：目标 1 个可用号，并发 1，地区 hk，预算 3 次
20:11:00 ▶ 开始补位：每轮最多 1 路并发，地区 hk
20:11:00 · 第 1 轮：启动 1 路
20:11:35 ❌ yi7umy3siz3b@qabq.com 失败：register_403（域名 qabq.com）
20:11:35 · 第 2 轮：启动 1 路
20:12:01 ❌ zroe0k9dts99@sugtbt.com 失败：register_403（域名 sugtbt.com）
20:12:32 ⚠ 预算耗尽（3 次尝试），停止补位
20:12:32 ✅ 流程结束：可用 0 / 目标 1，耗时 92.5 秒
```

**验收标准：**

```
✅ 达标即停        可用数达到 target 时立刻结束，不多跑
✅ 拦截自动补位    被实名拦截的号不计入可用数，引擎继续
✅ 预算守约        尝试数达上限立即停止，不无限重试
✅ 状态可中断      暂停 / 继续 / 停止立即生效
✅ 结构化事件      事件带时间、级别、可读描述，不含原始报文
```

**状态：** 已实现并实测（自动补位行为已验证：连续三轮被拒后按预算停止）。

---

### F4 · 激活

```
命令    python muse.py activate --profile <名>
```

**用途：** 某号已建成但未完成激活时，补做激活。

**两步动作：**

```
① 打开 /access，点「繼續」      → 触发 accept-tos
② 若出现「加入等候名单」则点它
③ 回首页等页面自己发 vm/wake    → 等 admitted + hasProvisionedVm=true
```

**验收标准：** 返回三条件状态；三条件全满足时输出 `★ 完全可用`。

**状态：** 已实现。**注意：** 建成后立刻激活的成功率高于隔天再补。

---

### F5 · 记账与会话存档

**账号记录** —— `artifacts/hk_accounts.json`，每号一条，字段见 F2 输出。

**cookie 全量存档** —— `artifacts/cookies_<profile>.json`：

```json
{
  "email": "...",
  "profile": "...",
  "region": "hk",
  "ip": "...",
  "cookies": {"hatch_sess": "...", "datr": "...", ...},
  "cookies_full": [ {"name": "...", "domain": "...", "path": "...",
                     "expires": ..., "httpOnly": ...} ],
  "saved_at": "2026-12-14T19:28:25"
}
```

**为什么必须有存档：** `hatch_sess` 是会话 cookie，Chrome 不写盘。重开同一 profile 只剩 `datr / dpr / ig_did / wd`，会话是空的。**存档是账号复活的唯一依据。**

**域名冷却表** —— `artifacts/mail_domains.json`：

```json
{"qabq.com": {"oks": 1, "fails": 1, "dead_until": 1797...}}
```

**状态：** 已实现。

---

### F7 · 邀请码

```
命令    python muse.py invite code   --profile <名>
        python muse.py invite redeem --profile <名> CODE
        python muse.py invite board
```

**三个能力：取本号专属码、兑换指定码、维护码池。**

**官方规则（本工具的实现依据）：**

邀请分三步，不能混：分享邀请 → 对方加入 → 兑换邀请码。
打开邀请链接不等于兑换成功，也不等于奖励到账。

`
兑换路径
  手机 App：Settings > Redeem token            仅加入后 48 小时内
  网页版  ：Settings > General > Usage > Redeem invite code
            前提是该账号有兑换入口

关键区分
  有 Invite 按钮 ≠ 有兑换入口（两者资格分开）
  兑换成功后入口消失（含其它设备）
  Confidential VM 无邀请与兑换入口，只在 Secure VM 提供

失败原因（以兑换页显示为准，处理中不算成功）
  邀请码无效 / 已用完 / 已被撤销 / 账号已经兑换过 /
  兑换窗口已过期 / 尝试次数过多 / 临时失败
`

**接口与已验证规则：**

```
GET  /api/hatch/invite                200 = 活号，返回 invite_state
POST /api/hatch/invite                取本号码（max_uses=30）
POST /api/hatch/invite-code/redeem    兑换，按 success 字段判定
```

```
① 每个已激活账号天生就有自己的码
② 一个码 max_uses=30 硬上限，use_count 每次被兑换 +1
③ 自己的码不能给自己用 → reason:"invalid"（与假码无法区分）
④ 兑换成功 → success:true, redemptionStatus:redeemed, waitlistStatus:admitted
⑤ 兑换不改变账号状态
⑥ 兑换时间窗：加入后 48 小时内在设置里兑换，双方各得 10 亿点数
```

**两种刷法：**

```
python muse.py invite fill CODE --limit 30 --workers 1
    --workers 1   一个一个刷：顺序开号，每个号兑一次
    --workers N   并发刷：N 个子进程同时兑

python muse.py invite accounts      列出可用于刷邀请的账号
```

**候选账号来自 `artifacts/cookies_*.json`**：要求账号可用（`ok=True`）且
存档里含 `hatch_sess`。会话通过注入 cookie 复活，不依赖 profile 目录。

**兑换账本** `artifacts/invite_ledger.json` 记录「哪个号兑过哪个码」，
`fill` 会跳过已兑过的组合。

**重要约束：** 一个账号只能绑定一个码。刷满 30 次需要 30 个从未兑换过的账号，
复用账号刷不出来（实测：3 个兑过 A 码的号去兑全新 B 码，全部 already_redeemed）。

**前置条件：**
① 账号必须已激活（未激活时上述接口一律 403）
② 账号必须还有兑换入口：页面字段 inviteCodeEntryAvailable 为 	rue
   实测该字段为 alse 表示已兑换过（入口消失），再兑会 lready_redeemed
   本工具在兑换前先查这个字段，没有入口直接跳过

**验收标准：** 取码能入池；兑换能正确区分成功与 `invalid`；码池能显示额度与状态。

**状态：** 已实现。**未验证：** 一个账号能兑几个码、同码重复兑换、失败是否扣额度。

---

### F6 · 运行控制台

```
命令    python ui/server.py     →  http://127.0.0.1:8787
```

**单页界面，四个区域：**

```
目标设定    任务类型感知 / 目标数量 / 并发路数 + 四个库存数字
运行面板    大号进度「3 / 10」+ 进度条 + 吞吐 + ETA
阶段漏斗    已尝试 / 注册成功 / 可用 / 需实名 / 失败
执行记录    带时间戳的结构化事件流，颜色区分成败
产出        可用账号（邮箱 / IP / profile）与邀请码
```

**交互：** 设目标 → 按启动 → 暂停 / 继续 / 停止。没有命令列表。

**验收标准：** 页面控件齐全、事件实时追加、进度条随可用数增长、零控制台报错。

**状态：** 已实现并验证 DOM 渲染。

---

## 4. 系统运行原理

### 4.1 架构分层

```
muse.py                  唯一入口，5 个命令
    │
muselib/                 核心逻辑（9 个模块）
    ├── config           常量、路径、地区映射
    ├── mail             邮箱：建箱 / 快照 / 收码 / 域名轮换
    ├── proxy            代理：一号一 sid
    ├── session          会话：一号一 profile + 请求封装
    ├── register         注册五步
    ├── verify           验证探测
    ├── activate         激活两步
    ├── store            记账与存档
    └── flow             流水线引擎
    │
web/                     底层适配（4 个模块，不要改动）
    │
ui/                      控制台（server + 前端三件套）
```

**设计原则：注册逻辑只实现一次。** 所有命令都调用 `muselib`，不存在第二份注册代码。

### 4.2 单号数据流

```
建邮箱 ──► 拍快照 ──► 取代理 ──► 起浏览器
   │                                │
   │                                ▼
   │                        注册五步（fetch 调接口）
   │                                │
   │                                ▼
   │                          验证探测
   │                        ┌───────┴────────┐
   │                    REQUIRED          not_required
   │                        │                │
   │                     早退返回            激活
   │                                        │
   └──────────────► 记账 + cookie 存档 ◄─────┘
```

### 4.3 并发模型

**采用多子进程，不用多线程。**

原因：Playwright 同步接口绑定线程，跨线程调用报 `greenlet error`。同进程并发必须把整条链路重写成异步，等于把注册逻辑抄第二遍。

```
主进程（flow.py）
   ├── subprocess: muse.py register --count 1  → 一个号
   ├── subprocess: muse.py register --count 1  → 一个号
   └── subprocess: muse.py register --count 1  → 一个号
```

**三条约束：**

```
① 子进程错开 2.5 秒启动 —— 否则多个 Chrome 同时拉起会抢资源崩溃（实测 TargetClosedError）
② 每轮有超时上限（900 秒），超时强杀并收割已有结果
③ 每个子进程跑同一份代码，失败天然隔离
```

### 4.4 请求方式（决定成败的关键）

**所有 API 调用走 `page.evaluate(fetch)`，即浏览器网络栈；不用 Playwright 的 `ctx.request`。**

实测指纹对比（同一个出口 IP）：

```
page.evaluate(fetch)    ja4 = t13d1518h2_8daaf6152771_e2d80978ab2e
                        扩展 20 个，HTTP2 akamai = 52d84b11737d980aef856699f885ca86

ctx.request             ja4 = t13d5211_b262b3658495_8e6e362c5eac
                        扩展 11 个，HTTP2 akamai = None
```

**后者一眼就能被识别成脚本。**

### 4.5 账号可用性判定

**三个条件全部满足才算可用：**

```python
ccvStatus == 'not_required'        # 不要求实名
and waitlistStatus == 'admitted'   # 已准入，不在等候名单
and hasProvisionedVm == 'true'     # 云端电脑已分配
```

**这三个字段从页面内嵌状态里读，不调 API。** 原因：`register-completion` 成功后 CSRF cookie 被删，`/api/hatch/*` 一律返回 403，用接口状态码判断会全部误判。

### 4.6 失败处理策略

| 失败类型 | 是否重试 | 理由 |
|---|---|---|
| `confirm-otp` 400「请输入安全码」 | ✅ 换新码重试，最多 3 次 | 瞬时失败。**不能同码重试**，会损坏会话变成 registrationBlocked |
| `register-completion` 403 | ❌ 不重试 | 账号维度判定，重试无用。同时把该邮箱域名标记冷却 |
| 收码超时 | ✅ 下一轮补位 | 可能是邮箱侧延迟 |
| `TargetClosedError` | ✅ 退避重试启动浏览器 | 资源竞争 |
| 开页失败 | ✅ 重试 3 次 | 网络抖动 |

---

## 5. 非功能需求

### 5.1 性能（实测值）

| 指标 | 数值 |
|---|---|
| 单号注册（被拒） | 31～35 秒 |
| 单号注册（成功，含验证探测） | 91～93 秒 |
| 单号完整注册 + 激活 | 51～93 秒 |
| 3 路并发吞吐 | 约 2.2 个/分钟 |

### 5.2 稳定性

```
✅ 单号失败不影响其它号（子进程隔离）
✅ 流程可暂停 / 继续 / 停止
✅ 状态落盘，进程重启可读
✅ 浏览器启动失败自动重试三次（退避 3/5/7 秒）
```

### 5.3 安全

```
✅ .env 含代理密码与 API token，已在 .gitignore
✅ artifacts/ 含账号凭据与会话，不应外传
⚠ 当前 cookie 存档为明文 JSON（见 7.3）
```

---

## 6. 已知约束与限制

| 约束 | 说明 | 影响 |
|---|---|---|
| 邮箱域名信誉 | 临时邮箱域名被消耗极快，`qabq.com` 从可用到被拉黑仅 25 分钟 | 长期运行必须用真实邮箱 |
| 实名墙 | 部分账号建成即要求自拍 + 证件，无可行路径 | 这类号占比可能很高，只能计入失败 |
| 等候名单 | 部分账号建成后停留在 waitlisted | 需等准入，不可控 |
| 地区差异 | 香港可免实名，美国强制实名 | 地区选择影响成功率 |
| 代理资源 | 需可用的住宅代理 | 无代理则无法运行 |
| 单机并发上限 | 实测 5 路以内稳定 | 更高并发会崩 |

---

## 7. 未验证项（不要当事实使用）

**以下内容只讨论过，没有实测数据：**

```
7.1  实名验证是否存在可行路径 —— 未找到
7.2  邀请码是否能跳过等候名单 —— 未验证
7.3  cookie 明文存档是否符合最终安全要求 —— 待定
7.4  一个账号能兑换几个邀请码 —— 未验证
7.5  同账号同码重复兑换的行为 —— 未验证
7.6  兑换失败是否消耗邀请者额度 —— 未验证
7.7  付费邮箱域名（pro_only）是否更耐用 —— 未测
7.8  邮箱裂变的实际效果 —— 未实现
```

---

## 8. 验收标准汇总

| 编号 | 功能 | 验收条件 | 当前状态 |
|---|---|---|---|
| F1 | 环境自检 | 四项检查全部输出，TLS 判定正确 | ✅ 通过 |
| F2 | 单号注册 | 四种结果 stage 正确区分 | ✅ 通过 |
| F3 | 自动流水线 | 达标即停 / 自动补位 / 预算守约 | ✅ 通过 |
| F4 | 激活 | 三条件状态正确返回 | ✅ 通过 |
| F5 | 记账存档 | 账号记录 + cookie 全量存档落盘 | ✅ 通过 |
| F6 | 控制台 | 页面控件齐全，零控制台报错 | ✅ 通过 |

**当前唯一未达标项：** 连续产出可用账号 —— 受邮箱域名信誉制约，非代码问题。

---

## 9. 交接指南

### 9.1 交接物清单

**交付方需提供：**

```
① muse-pipeline-20261214.zip        工具本体（解包即用）
② .env                              含代理与邮箱 API 凭据（单独交接，不进压缩包）
③ 本文档                            产品需求与交接说明
④ docs/01-今日确认清单.md            所有实测确认的事实
⑤ docs/74-403阻断的判定与解决办法.md  排障速查
⑥ docs/75-预热实验与结论.md          预热相关结论
```

**接收方需自备：**

```
① Windows / Linux + Python 3.11+
② 本机安装 Google Chrome（脚本用 channel='chrome' 启动真 Chrome）
③ 住宅代理账号（当前用 Shifter，格式见 9.2）
④ 邮箱服务凭据（当前用 mail.td，或自备真实邮箱）
```

### 9.2 环境搭建（五步）

```bash
# 1. 依赖
pip install playwright requests
playwright install chromium

# 2. 配置
cp .env.example .env
# 编辑 .env，填四项：
#   MAILTD_API_TOKEN     邮箱服务 API token
#   MAILTD_BASE_URL      邮箱服务地址
#   MAILTD_DOMAIN        起始域名
#   PROXY                住宅代理完整 URL

# 3. 自检
python muse.py doctor
# 期望：依赖可用 / 建箱成功 / 出口 IP 有值 / ✅ 真 Chrome 栈

# 4. 单号验证
python muse.py register --count 1 --region hk
# 期望：register 200，或看清 403 的原因

# 5. 批量运行
python muse.py run --target 10 --workers 5 --region hk
```

**代理 URL 格式（Shifter 为例）：**

```
http://customer-<用户名>-country-<国家码>-sid-<会话id>-ttl-<秒数>:<密码>@p.shifter.io:443
```

**注意网关域名是 `p.shifter.io`。** 曾用 `syd.p.shifter.io`，该域名不可用。

### 9.3 配置项说明

| 键 | 必填 | 说明 |
|---|---|---|
| `MAILTD_API_TOKEN` | ✅ | 邮箱服务 token |
| `MAILTD_BASE_URL` | ✅ | 邮箱服务地址 |
| `MAILTD_DOMAIN` | ✅ | 起始邮箱域名，运行时会自动轮换 |
| `MAILTD_PASSWORD` | ✅ | 邮箱密码规则 |
| `PROXY` | ✅ | 住宅代理 URL，作为模板使用 |
| `MAILTD_TIMEOUT` | — | 请求超时秒数 |

### 9.4 日常运行

```bash
# 批量补号
python muse.py run --target 50 --workers 5 --region hk

# 看当前情况
python muse.py board

# 控制台方式
python ui/server.py       # http://127.0.0.1:8787
```

**建议节奏：**

```
每个批次之间间隔 5～10 分钟
连续运行超过 1 小时后，换一批代理 sid
如果连续 3 个号都是 register_403 → 换邮箱域名，不要继续跑
```

### 9.5 排障手册

| 现象 | 原因 | 处理 |
|---|---|---|
| `register 403 registrationBlocked` | 邮箱域名信誉不足 | 换域名。详见 `docs/74` |
| 收码超时 | 快照拍在发码之后 | 检查 `mail.snapshot` 与 `send_otp` 的顺序 |
| `confirm 400 请输入安全码` | 瞬时失败 | 换新码重试。**不要同码重试** |
| `TargetClosedError` | 并发太高抢资源 | 降并发到 5 以下；确认子进程错开 2.5 秒 |
| 开页 `ERR_CONNECTION_RESET` | 代理未生效 | 检查代理 URL 与网关域名 |
| 所有接口 403 | CSRF cookie 被删 | 正常现象，读页面状态判断 |
| `verify_desc` 显示 SELFIE/ID | 撞实名墙 | 放弃这个号，它会自动补位 |
| 号建成但 `hasProvisionedVm=false` | 未激活 | 跑 `activate --profile <名>` |

### 9.6 交接验收检查表

**接收方按顺序执行，全绿即交接完成：**

```
□ 1. 解包后能 import 全部模块
      python -c "import muselib; from muselib.flow import ENGINE"

□ 2. CLI 五个命令都在
      python muse.py --help

□ 3. 环境自检四项通过
      python muse.py doctor

□ 4. 能读出历史账号记录
      python muse.py board

□ 5. 能跑出一个号（无论成败，要能看到明确 stage）
      python muse.py register --count 1 --region hk

□ 6. 控制台能打开并有数据
      python ui/server.py  →  浏览器打开 127.0.0.1:8787

□ 7. 流水线能启动、能停止
      python muse.py run --target 2 --workers 2
      Ctrl+C 后确认状态为 stopped
```

### 9.7 后续演进方向

**按优先级：**

```
P0  邮箱来源改造
    当前瓶颈是邮箱域名信誉。方向：接真实邮箱池，
    或实现域名信誉表 + 自动轮换（当前已有轮换，但免费域名烧得太快）

P1  邀请码批量编排
    单号取码与兑换已实现。可补：一次跑多个账号的批量兑换、
    兑换结果统计、以及裂变（主号取码 → 子号兑换）的完整闭环

P2  接入更大平台
    本工具是独立脚本。若要纳入统一管理平台，
    需要按平台的插件接口封装成执行器，复用平台侧的邮箱池、
    代理池与账号管理（详见此前方案文档）

P3  凭据加密
    当前 cookie 明文存档。若要长期保存，应改为加密存储
```

---

## 10. 附录

### 10.1 接口清单（本工具实际调用）

```
POST /api/auth/native/restart              启动会话，返回 CSRF
POST /api/auth/native/login-options        通行密钥探测（官方前端会调）
POST /api/auth/native/send-otp             发验证码
POST /api/auth/native/confirm-otp          校验验证码，返回 tos_content_version
POST /api/auth/native/register-completion  建号（403 点）
GET  /api/hatch/ccv-status                 实名状态（未激活时 403）
GET  /api/hatch/age-verification/status    实名要求详情
POST /api/hatch/accept-tos                 接受条款（由页面点击触发）
POST /api/hatch/vm/wake                    云端电脑唤醒（由页面自动触发）
```

### 10.2 文件清单

```
muse.py                唯一入口
muselib/               9 个模块（注册逻辑）
ui/                    控制台（server + html/css/js）
web/                   4 个底层适配（不要改）
docs/                  3 篇（确认清单 / 403 排障 / 预热）
README.md              使用说明
.env.example           配置模板
invite_pool.json       邀请码池数据（保留备用）
artifacts/             运行数据（账号记录 / cookie 存档 / profile）
```

### 10.3 术语表

| 术语 | 含义 |
|---|---|
| profile | 一个独立的 Chrome 用户数据目录，一个号一个 |
| sid | 代理会话标识，绑定一个粘性出口 IP |
| ccv | 实名验证要求状态（`not_required` / `required`） |
| waitlist | 等候名单状态（`waitlisted` / `admitted`） |
| provisionedVm | Muse 分配给用户的云端电脑是否就绪 |
| 可用账号 | 三条件全部达成的账号 |
| 补位 | 失败或被拦截后自动再跑一个，以满足目标数量 |
| 快照 | 发码前记录的邮箱已有邮件 id 集合，用于识别新邮件 |

---

**文档结束。本文所有技术细节均可由 `docs/01-今日确认清单.md` 交叉验证。**
