# 26 web 端 · 邀请能力边界（专题汇总 · 含 2026-12-06 实测）

> 汇总散落在 00 / 02 / 03 / 12 / 13 / 14 号文档里的邀请相关证据，并附本轮 55 个号的实测结果。
> 日期：2026-12-06

---

## 一、结论（一句话）

> **web 号能否填邀请码，唯一分界线是「有没有过 `auth.meta.com` 的 security checkpoint」。**
> web 新注册的号全部 `has_muse_account=false`，所有 `/api/hatch/*` 一律 **403 `checkpointRequired`**。
> 而该 checkpoint 挂在 `auth.meta.com`，需要 **Meta 账号登录态 + reCAPTCHA + 人脸自拍**，纯协议过不去。

**但**：过了 checkpoint 的号（`has_muse_account=true`），web 兑换接口是能用的
（`docs/00` 记录：`0I2IH2` 从 30 次 → 28 次，实测成功 2 次）。

---

## 二、实测证据 · 55 个号 100% 被拦

本轮批量登录拿到的真实 `hatch_sess`，逐个打 `/api/hatch/invite`：

```
凭证记录 57 条
去重成功 43 个账号
带 hatch_sess 55 个
─────────────────────────────
hatch_invite 状态分布：
  HTTP 403 : 55 个（100%）
```

**按国家**：

| 国家 | 号数 | `/api/hatch/invite` |
|---|---|---|
| US | 13 | 全 403 |
| CA | 13 | 全 403 |
| BR | 12 | 全 403 |
| MX | 9 | 全 403 |
| AR | 8 | 全 403 |
| **合计** | **55** | **100% 403** |

**三个接口同时被拦**（取 3 个号验证）：

```
GET  /api/hatch/invite              → 403  checkpointRequired
POST /api/hatch/invite-code/redeem  → 403  {"error":"Forbidden"}
GET  /api/hatch/access              → 403  checkpointRequired
```

**完整 403 响应**：

```json
{
  "type": "checkpointRequired",
  "title": "Checkpoint required",
  "detail": "This account must complete a security checkpoint on the web.",
  "status": 403,
  "checkpoint_url": "https://auth.meta.com/checkpoints/675270400317265/?source_app_id=1302642031697155"
}
```

> `checkpoint_url` 里的 `675270400317265` 是**固定值**，所有 web 新号都指向同一个 checkpoint。

---

## 三、实测证据 · 已开通号确实能邀请

拿 8 个已开通号（`waitlist=admitted`、`tos=True`、`vm=True`、`av=[]`）测试：

```
4xwa5i73qt@nqmo.com
  GET /hatch/invite → 200
  {"invite_state":"eligible",
   "title":"邀请好友，获得额外使用额度",
   "subtitle":"邀请好友，只要 TA 在加入后 48 小时内通过\"设置\"兑现邀请码，
              你们就能分别获得 10 亿个 Muse 词元。"}

953xbs3feau@euploading.com  → 200 eligible（同上）
```

**对比 web 号：403。**

**所以接口本身没问题，问题在号的状态。**

---

## 四、关键机制 · `lease_vm` 会自动标记已兑换

对 8 个已开通号逐个查 `has_redeemed_invite_code`：

```
4xwa5i73qt@nqmo.com        redeemed=True  code=PRYW84
953xbs3feau@euploading.com redeemed=True  code=JHC400
cno1bs7euzw@euploading.com redeemed=True  code=9MQEFH
34mc6ye5pfu@euploading.com redeemed=True  code=EX93J5
jxjomfa1zkx@euploading.com redeemed=True  code=Q3OYPE
6h2cqxm3fa6@euploading.com redeemed=True  code=99D468
ymqhmf4ldzf@euploading.com redeemed=True  code=MH5G9T
kpnee3ie55q@euploading.com redeemed=True  code=Y0T56C

未兑换过的号: 0 个
```

**一个都没主动兑过，但全部 `redeemed=True`。**

**原因**：`lease_vm` 让 `waitlist_status` 变 `admitted`，
而 `admitted` 在服务端语义里就等于「已被邀请进来」，于是自动打上 `has_redeemed_invite_code=true`。

---

## 五、兑换的真实时序（这段最关键）

```
注册 → 检查 av=[] → accept_tos → waitlist/join（waitlisted）
                                          ↓
                        ┌─────────────────┴─────────────────┐
                        ↓                                   ↓
              ★兑换邀请码★（→ admitted）          lease_vm（→ admitted）
              这才真正用掉"填写邀请码"的资格        没兑码，但被自动标记已兑换
```

**正面证据**：`d3ky042ik@zjwu.ccwu.cc` 在 `waitlisted` 状态兑 `0I2IH2`：

```
兑换前: av=[]  redeemed=False  waitlist=waitlisted
POST /hatch/invite_code/redeem → 200
       {"success":true,"redemptionStatus":"redeemed","waitlistStatus":"admitted"}
兑换后: redeemed=True  waitlist=admitted
```

**所以**：要真正「填写邀请码」，必须停在 `waitlisted` 阶段先兑，再 `lease_vm`。

---

## 六、checkpoint 到底要什么（实测）

| 访问方式 | 结果 |
|---|---|
| 直连 `https://auth.meta.com/checkpoints/675270400317265/` | **400**，返回 `Error` 页面（1558 字节） |
| 走 Shifter 代理 | **407** Proxy Authentication Required |
| 走本地 7897 | ProxyError（端口未监听） |

**400 的含义**：该 checkpoint 挂在 `auth.meta.com`，需要 **Meta / Facebook 账号的登录会话**。
而 web 注册的号**没有关联任何 Meta 账号**，所以进不去。

`docs/12` 行 259 记录的完整链条：

```
checkpoint 链条：邮箱码 → reCAPTCHA Enterprise → 上传自拍人脸验证
```

| 环节 | 纯协议可行性 |
|---|---|
| 邮箱验证码 | ✅ 能 |
| reCAPTCHA Enterprise | ⚠️ 有打码服务，不是 100% |
| **上传自拍人脸 + 活体检测** | ❌ **不能** |

补充：`POST /api/auth/checkpoint/terminate` 返回 `200 {"redirect_to":"/"}`，
但 `docs/12` 明确标注「**仅终止流程，不放行**」—— 不能绕过。

---

## 七、被 checkpoint 拦住的接口清单

| 接口 | 未开户（false） | 已开户（true） |
|---|---|---|
| `GET /api/hatch/access` | **403 checkpointRequired** | 200 |
| `GET /api/hatch/invite` | **403 checkpointRequired** | 200 `eligible` |
| `GET /api/hatch/invite_code` | **403 checkpointRequired** | 200 |
| `POST /api/hatch/invite-code/redeem` | **403 Forbidden** | 200 `{"success":true}` |
| `GET /api/hatch/feature-invites/mine` | 403 | 200 `{"can_send_invites":false}` |
| `POST /api/auth/check` | 403 checkpointRequired | 分支值 |

---

## 八、web 通道能力总表

| 能力 | 状态 | 说明 |
|---|---|---|
| 批量注册 | ✅ **96%** | 五国，一 IP 一号，43 个号已产出 |
| 登录拿 `hatch_sess` | ✅ | 55 个凭证已抓取 |
| 访问 `/api/hatch/*` | ❌ **403** | 55/55 全被 checkpoint 拦 |
| 进 Muse 主界面 | ❌ | `/access/*` 跳 `/access/verification` |
| 虚拟机 | ❌ | 403 |
| agent 命名 | ❌ | 403 |
| **填写（兑换）邀请码** | ❌ | 403（除非号已过 checkpoint） |
| 生成邀请码 | ❌ | 403 |

---

## 九、`0I2IH2` 那 2 次成功的真相

`docs/00` 原文：

> - **已实测两次成功**（`0I2IH2` 从 30 次 → 28 次，用户前端确认）
> - **关键**：`can_send_invites: false` 但 `invite_state: ELIGIBLE` → **分享与兑换是两个独立能力**

`docs/12` 页面表现表：

| 打开对象 | 显示 |
|---|---|
| **已激活号 + 真码 `0I2IH2`** | 「邀请码已兑现」✅ |
| 已激活号 + 假码 `ZZZZZZ` | 「Show in library」 |
| **有 session 未激活号 + 任意码** | **「Show in library」** ❌ |
| 卡 checkpoint 的号 + 任意码 | 「Something went wrong」 |

**矛盾不存在**：那 2 次用的是**已开户号**；今天的 55 个 web 号是**未开户号**。

---

## 十、相关文档索引

| 文档 | 相关内容 |
|---|---|
| `00-web端-本次总结.md` | `0I2IH2` 两次成功的原始记录 |
| `02-web端-字段字典.md` | checkpoint 相关字段（21 处） |
| `03-web端-账号状态映射.md` | 账号状态与 checkpoint 关系（13 处） |
| `12-web端-邀请码机制.md` | **邀请码完整逆向（23 处 checkpoint 记录，行 147/153/180/258/259 最关键）** |
| `13-web端-数据归档.md` | 全量数据（29 处 checkpoint 记录） |
| `14-web端-完整地图.md` | 端点全图 |
| `25-web端-完整链路.md` | web 通道 6 步注册链路 |
