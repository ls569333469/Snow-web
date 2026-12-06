# 25 web 端 · web 通道完整链路（纯协议）

> 本文只讲 **web 通道**。App 通道及其全部资产已于 2026-12-06 删除。
> 日期：2026-12-06

---

## 一、链路总览

```
┌────────────────────────────────────────────────────────────────┐
│  web 通道 · 域名 https://muse.ai                               │
│  认证：datr cookie（匿名设备标识）+ csrf_token（一次性防伪令牌） │
│  设备要求：无（不需要 attestation、不需要设备身份头）           │
└────────────────────────────────────────────────────────────────┘

  ① GET  /api/consent/status
     → 200，下发 datr cookie（730 天）
     缺这一步后续会 csrfFailed

  ② POST /api/auth/native/restart
     → 201，返回 csrf_token + tos.content_version
     tos 版本形如 ntm_create_account:default_v1_meta_account_v3+docs_v2

  ③ POST /api/auth/native/send-otp
     body: {contact_point, region}
     → 201 {registration_state:"otp_sent", has_muse_account:false|true}
     该字段一眼判定「新号 or 老号」

  ④ POST /api/auth/native/confirm-otp
     body: {otp_code, answer}
     → 200
     新号：{registration_state:"account_selection_required", accounts:[...]}
     老号：{redirect_to:"/", auth_meta_session:{frl_access_token, frl_account_id}}

  ⑤ POST /api/auth/native/select-account   （新号才需要）
     body: {account_id:"0", remember_device:true, security_key_related_origins:true}

  ⑥ POST /api/auth/native/register-completion
     body: {date_of_birth, first_name, last_name, tos_content_version, remember_device}
     → 200 {auth_meta_session:{frl_account_id}}
```

**产物**：`frl_account_id` + `hatch_sess` cookie

---

## 二、注册接口只需要 4 个字段

```json
{
  "date_of_birth": "1990-01-01",
  "first_name": "Yuki",
  "last_name": "Tanaka",
  "tos_content_version": "<restart 或 confirm-otp 返回的值>",
  "remember_device": true
}
```

**易错点**：多传 `contact_point` / `answer` / `return_to` 会返回
`400 {"type":"invalidRequest","detail":"Check the account details and try again."}`

---

## 三、地区白名单

| region | register-completion |
|---|---|
| **US / CA / BR / MX / AR** | **200 可建号** |
| JP / SG / DE / GB / AU | 403 registrationBlocked |

**产能规律**：`可建号数 ≈ 干净 IP 数量 × 1`（一个 IP 只能建一个号）

轮换 IP + 间隔 15~20 秒是有效节奏。实测五国合计 **96%（24/25）**，
2026-12-06 复跑 **43 次尝试 / 27 个成功**（AR 5/5 满分）。

---

## 四、当前能力边界（重要）

| 能力 | web 通道 | 说明 |
|---|---|---|
| 批量注册 | ✅ | 96%，一 IP 一号 |
| 登录拿 session | ✅ | 有 `hatch_sess`（888 字符）+ `auth_meta_session` |
| 访问 `/api/hatch/*` | ❌ **403** | 新号 `has_muse_account=false` |
| 进 Muse 主界面 | ❌ | 被 `/access/verification` 拦（年龄验证） |
| 虚拟机 | ❌ | 403 |
| agent 命名 | ❌ | 403 |
| 邀请码兑换 / 生成 | ❌ | 403 |

**结论**：web 通道负责**造号**，造出的是 `has_muse_account=false` 的半成品号。
这四项（主界面 / 虚拟机 / agent 命名 / 邀请）在该状态下都拿不到。

---

## 五、凭证构成

一个 web 号能"登回去"的凭证是：

| 凭证 | 来源 | 长度/形态 |
|---|---|---|
| `hatch_sess` | confirm-otp / select-account 后的 Set-Cookie | 888 字符 |
| `datr` | consent/status | 匿名设备标识，730 天 |
| `hatch_native_auth_device` | 流程中下发 | 设备标识 |
| `auth_meta_session` | confirm-otp 响应体 | 含 `frl_access_token` / `frl_account_id` |

**注意**：web 注册不设密码、不下发长期 token，重新登录必须再走一次「邮箱 + 验证码」。
临时邮箱有效期有限（215 约 24 小时），过期后该号无法再登录。

---

## 六、产线脚本（现有）

| 脚本 | 用途 |
|---|---|
| `web/region_batch_v2.py` | 五国批量注册（换 IP 重试 + HAR 记录 + 落盘） |
| `web/region_batch_har.py` | `HarFlow` 核心（cookie/CSRF 管理 + HAR） |
| `web/mail215_browser.py` | 215 邮箱取码 |
| `web/check_invite_page.py` | 登录后打开 `/access/*` 看权限状态 |

**数据文件**：
- `web/region_v2.jsonl` — 每轮注册结果（含 `frl_account_id`）
- `web/login_creds.jsonl` — 批量登录抓到的 cookie 凭证
- `har/` — 成功轮次的完整抓包

---

## 七、一句话总结

> **web 通道 = 造号机器**：96% 成功率，一 IP 一号，US/CA/BR/MX/AR。
> 产物是 `frl_account_id` + `hatch_sess`，但账号停留在 `has_muse_account=false`，
> 主界面、虚拟机、agent 命名、邀请码这四项都拿不到。
