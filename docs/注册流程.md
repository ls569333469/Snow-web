# Muse Web 端注册流程（生产版）

> 最后更新：2026-12-06
> 目录：`D:\Axiangmu\muse网页端\web`
> 邮箱：**mail.td**

---

## 一、文件结构（9 个文件）

| 文件 | 职责 | 依赖 |
|---|---|---|
| `envload.py` | 读取 `.env` 配置 | — |
| `run_full.py` | HTTP 请求头常量 `HDRS` / API 基址 `BASE` | envload |
| `region_batch_har.py` | `HarFlow` 类：浏览器会话、代理、请求录制；`proxy_for()` / `ip_of()` | envload、run_full |
| `mailtd_adapter.py` | mail.td 邮箱客户端：建箱、收信、等验证码、账号持久化 | — |
| `region_batch_v2_td.py` | `attempt_once()`：**单号注册核心**（一次完整注册流程） | region_batch_har、mailtd_adapter |
| `run.py` | 批量跑量主程序（域名/国家轮换 + 节流 + 落盘） | region_batch_v2_td |
| `verify.py` | 状态核对：账号数、凭证覆盖、域名分布 | — |
| `export.py` | 导出 Excel / CSV（账号总表 + 凭证明细 + 汇总） | — |
| `webhook_receiver.py` | mail.td Webhook 接收端（HMAC-SHA256 校验） | — |

---

## 二、单号注册的完整流程（6 步）

所有请求走 `https://muse.ai`，由 `HarFlow` 负责 Cookie 与请求头。

### 步骤 1：拿设备 Cookie

```
GET /api/consent/status
→ Set-Cookie: datr=...
```

`datr` 是设备标识，后续所有请求都带它。

### 步骤 2：初始化注册会话

```
POST /api/auth/native/restart
Content-Type: application/json
body: {}

→ 201
Set-Cookie: hatch_native_auth_csrf / hatch_native_auth_device / hatch_native_auth_state / hatch_native_auth_temp
→ 响应含 tos.content_version
```

**关键**：后续所有写请求必须带 `X-Hatch-CSRF-Token`，值取 **Cookie `hatch_native_auth_csrf` 的小数点前段**，不是响应体里的。

### 步骤 3：发送邮箱验证码

```
POST /api/auth/native/send-otp
body: {"contact_point": "<邮箱>", "region": "US"}

→ 201 {"registration_state":"otp_sent","flow":"register","has_muse_account":false}
```

`region` 必须是可用国家：**US / CA / BR / MX / AR**（JP/SG/DE/GB/AU 返回 403）。

### 步骤 4：从 mail.td 取验证码

不走 Muse 接口，直接问 mail.td：

```
GET  https://api.mail.td/api/accounts/{account_id}/messages?page=1
GET  https://api.mail.td/api/accounts/{account_id}/messages/{message_id}
```

邮件正文匹配 `\b(\d{6})\b`（Meta/Muse 格式为 `Use code 123456 to log in`）。

**关键**：等码前必须先快照已有邮件 ID，只认新邮件，否则会取到上一轮已消费的旧码。

### 步骤 5：提交验证码

```
POST /api/auth/native/confirm-otp
body: {
  "otp_code": "123456",
  "remember_device": true,
  "supports_muse_link_transparency": true,
  "security_key_related_origins": true
}

→ 200 {"registration_state":"completion_required","tos":{"content_version":"ntm_create_account:..."}}
```

### 步骤 6：建号（最后一步，也是唯一会被拒的一步）

```
POST /api/auth/native/register-completion
body: {
  "date_of_birth": "1990-06-15",
  "first_name": "Yuki",
  "last_name": "Tanaka",
  "tos_content_version": "<步骤5 返回值>",
  "remember_device": true
}

→ 200 {"redirect_to":"/","auth_meta_session":{"frl_access_token":"...","frl_account_id":"..."}}
```

**成功后**：立刻从浏览器 context 取 `.muse.ai` 域下的全部 Cookie（重点是 `hatch_sess`），落盘。

---

## 三、四个必须知道的坑

### 坑 1：TOS 版本会轮换

服务端在下列版本间切换：

```
ntm_create_account:default_v1_meta_account_v3+docs_v2
ntm_create_account:tx_il_v2_meta_account_v3+docs_v2
```

用错版本 → `409 tosContentVersionMismatch`。
**对策**：优先用 `confirm-otp` 返回的版本；409 时换另一版本重试（`attempt_once` 已实现）。

### 坑 2：邮箱域名有额度上限

实测单域名产出：

| 域名 | 表现 |
|---|---|
| `nqmo.com` | 出 2 个后长期拦截 |
| `end.tw` | 出 6 个后拦截，冷却 20~30 分钟后恢复 |
| `qabq.com` / `uuf.me` / `6n9.net` / `sugtbt.com` / `dbker.com` | 各能出若干 |

**对策**：域名轮换 + 冷却回访。要上量必须增加域名（mail.td pro 支持 100 个自定义域名）。

### 坑 3：不能背靠背连打

连续快速尝试会触发 `ATTEMPT_BLOCK`，全部 `registrationBlocked`。
**对策**：每次尝试间隔 **30~40 秒**。

### 坑 4：mail.td 建箱有频率限制

超频返回 `429 {"error":"rate_limit_exceeded"}`（限制约 1 请求/秒）。
**对策**：建箱失败不重建，同一邮箱继续用。

---

## 四、数据落盘（三处，缺一不可）

| 文件 | 内容 | 用途 |
|---|---|---|
| `region_v2.jsonl` | 每号一条：国家 / IP / 邮箱 / acct / TOS / 结果 | 注册记录 |
| `login_creds.jsonl` | `hatch_sess` / `datr` / 设备 Cookie 全量 | **登录凭证** |
| `mailtd_accounts.jsonl` | 邮箱 address / id / password | 邮箱复登 |

`region_batch_v2_td.py` 在 `register-completion` 返回 200 后**当场**抓 Cookie 写 `login_creds.jsonl`，不依赖后续补抓。

---

## 五、怎么跑

```bash
cd D:\Axiangmu\muse网页端\web
set PY=D:\Axiangmu\Snow Auto Register\.venv\Scripts\python.exe

# 跑量到 100 个（20:00 后口径）
%PY% run.py 100 --gap 30

# 指定域名
%PY% run.py 100 --domains end.tw,qabq.com,uuf.me

# 看进度
%PY% verify.py

# 导出 Excel
%PY% export.py
```

---

## 六、Webhook（mail.td 新邮件推送）

mail.td 支持在新邮件到达时推送，比轮询快。

- 注册：`POST /api/user/webhooks {"url": "https://<公网地址>/webhook"}`
- 推送头：`X-Webhook-Signature` = `HMAC-SHA256(secret, raw_body)` 的 hex
- 失败重试 5 次，指数退避
- 每账户最多 1 个 webhook
- 接收端：`webhook_receiver.py`（已实现签名校验、原始报文留档于 `webhook_raw/`）

> 需要公网 HTTPS 地址。本机用 `npx localtunnel --port 8080` 可临时暴露，
> 但隧道不稳定，生产建议用固定 VPS。

---

## 七、当前状态（截至 2026-12-06 21:40）

| 项 | 数值 |
|---|---|
| 全部注册账号 | **107** |
| 今天 20:00 后注册 | **5** |
| 有登录凭证 | **46** |
| 目标 | 100（20:00 后口径） |

**卡点**：单域名额度用尽后大量 `registrationBlocked`。
**解法**：增加 mail.td 自定义域名（每个域名约 2~6 个额度，可用 100 个）。
