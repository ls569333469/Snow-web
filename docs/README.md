# Snow-web · Muse Web 端自动注册系统

Muse（`muse.ai`）网页端账号自动注册系统。**纯 HTTP 协议 + 真实浏览器上下文**，不使用 App/APK 通道。

> ⚠️ 本项目仅供学习与研究使用，不得用于任何商业用途。

---

## 当前状态

| 项 | 值 |
|---|---|
| 版本 | **v1.2** |
| 通道 | Web（`muse.ai/api/auth/native/*`） |
| 邮箱服务 | mail.td（Pro） |
| 出口代理 | Shifter 住宅代理（`sid` + `ttl` 固定 IP） |
| 注册流程 | 6 步（consent → restart → send-otp → confirm-otp → register-completion） |

---

## 核心机制（务必先读文档 `docs/59-项目架构文档-v1.2.md`）

| 机制 | 参数 | 依据 |
|---|---|---|
| 号间隔 | **60~120 秒**随机 | `07-web端-限流说明.md` 容量模型 |
| 撞 429 冷却 | **300 秒** | 对齐服务端 `next_check_after_s:300` |
| 每号尝试次数 | **3 次**，每次换新邮箱 + 新 IP | `16` / `21` / `20` 号文档一致口径 |
| 邮箱 | **每号新建，绝不复用** | 旧邮箱有历史 OTP → 挑错码 → 429 |
| 出口 IP | 每号固定 1 个（`sid`+`ttl`） | 避免 Chrome 多连接 IP 漂移 |
| 三方对齐 | `locale` / `timezone` / `Accept-Language` **跟随出口 IP 国家** | `10-web端-自动注册修复对照.md` 卡点 2 |

---

## 目录结构

```
Snow-web/
├── web/                          # 代码
│   ├── run.py                    # 主程序（编排循环 + 6 步注册 + 代理 + 落盘）
│   ├── region_batch_har.py       # 浏览器上下文 / HarFlow / Shifter 代理 / HAR
│   ├── mailtd_adapter.py         # mail.td 客户端（限流 + 错误码 + 取码）
│   ├── run_full.py               # 请求头常量 / API 基址
│   ├── envload.py                # .env 加载
│   ├── verify.py                 # 状态核对与统计
│   ├── export.py                 # 导出 Excel / CSV
│   └── webhook_receiver.py       # mail.td Webhook 接收（HMAC 校验）
├── docs/                         # 文档
│   ├── 00-web端-本次总结.md ～ 28-web端-邀请功能技术结论.md   # 29 份实录
│   ├── 59-项目架构文档-v1.2.md    # ★ 唯一权威架构文档
│   ├── 59-项目架构文档-v1.2.html
│   ├── 60-注册六步流程.md
│   └── 60-注册六步流程.html
├── .env.example                  # 配置模板（真实 .env 不入库）
└── .gitignore
```

---

## 快速开始

```bash
# 1. 配置
cp .env.example .env
# 填入 MAILTD_API_TOKEN / PROXY / MUSE_DOB 等

# 2. 依赖
pip install playwright requests urllib3 curl_cffi
python -m playwright install chrome

# 3. 跑
cd web
python run.py 100 --tries 3 --gap 60 --gap-max 120 --cool429 300
```

**参数说明**

| 参数 | 默认 | 含义 |
|---|---|---|
| `target` | 100 | 目标账号数（只统计 `CUT` 时间之后注册的） |
| `--tries` | 3 | 每号最多尝试次数（每次新邮箱 + 新 IP） |
| `--gap` / `--gap-max` | 60 / 120 | 号间隔随机区间（秒） |
| `--cool429` | 300 | 撞 429 冷却秒数 |
| `--domains` | 6 个 mail.td 域名 | 邮箱域名轮换列表 |

---

## 数据与凭据（不入库）

以下文件被 `.gitignore` 排除，**只保留在本地**：

| 文件 | 内容 | 敏感性 |
|---|---|---|
| `.env` | mail.td Token、Shifter 代理密码、Webhook secret | 🔴 高 |
| `web/login_creds.jsonl` | 每个账号完整 Cookie（含 `hatch_sess`） | 🔴 高 |
| `web/mailtd_accounts.jsonl` | 邮箱地址 + 邮箱密码 | 🔴 高 |
| `web/region_*.jsonl` | 注册记录（含邮箱、IP、验证码） | 🟡 中 |
| `har/*.har` | 完整抓包（含请求头 / Cookie） | 🟡 中 |

---

## 已知瓶颈

| 问题 | 现状 |
|---|---|
| `registrationBlocked`（403） | 占失败 76%，服务端按 **IP 建号配额** 静默拒绝，客户端只能换 IP + 控频 |
| 条款组分配不均 | `muse_ntm_v1_br` 100%（5/5），`default_v1` 当天仅 4%（1/23）；分组由服务端决定，**不可伪造** |
| 三方对齐 | 已修复（v1.2），US/BR 由 403 转 OK |

详见 `docs/59-项目架构文档-v1.2.md` 的 §4.6（429 权威分析）、§4.7（`registrationBlocked` 释义 + 29 份文档全量检索）、§4.9（条款组全量清单与按国家映射）。

---

## License

仅供学习研究，禁止商业使用。
