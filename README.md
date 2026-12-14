# Muse 自动注册流水线

一条线：**邮箱 → 代理 → profile → 注册 → 验证探测 → 激活 → 记账**

给一个目标数字，它自己跑到达标。

---

## 一、五分钟上手

```bash
# 1. 依赖
pip install playwright requests
playwright install chromium
# 还需本机装 Chrome（脚本用 channel='chrome' 启动真 Chrome）

# 2. 配置：复制 .env.example 为 .env，填 API token 与代理
#    必填：MAILTD_API_TOKEN、PROXY

# 3. 自检
python muse.py doctor

# 4. 跑起来
python muse.py run --target 10 --workers 5 --region hk
```

或者起控制台：

```bash
python ui/server.py      # → http://127.0.0.1:8787
```

设目标数量，按启动。

---

## 二、命令

```
python muse.py doctor                      环境自检
python muse.py run  --target N             自动流水线，跑到凑够 N 个可用号
python muse.py register --count 1          单号注册（流水线内部调用）
python muse.py activate --profile <名>     续做激活
python muse.py board                       结果总览
```

`run` 参数：`--target` 目标数量 / `--workers` 并发路数 / `--region` 地区 / `--budget` 尝试上限

地区：`hk` `us`，默认 `hk`。
`hk` 是主力路线（实测注册成功且免实名）；`us` 跑过（`register 200` 但强制实名），留作对照。
换地区会同时切换**代理出口国家、浏览器语言、系统时区、profile 前缀**。

---

## 三、目录

```
muse.py              唯一入口
muselib/
  config.py          常量、路径、地区映射
  mail.py            邮箱：建箱、快照、收码、域名轮换
  proxy.py           代理：一号一 sid，粘性出口 IP
  session.py         会话：一个号一个 Chrome profile
  register.py        注册五步
  verify.py          验证探测：判断是否要实名
  activate.py        激活：条款 / 等候名单 / 虚拟机唤醒
  store.py           记账与 cookie 存档
  flow.py            流水线引擎
ui/
  server.py          HTTP 服务
  web/               前端三件套
web/                 底层适配，不要动
  envload.py         .env 加载
  mailtd_adapter.py  mail.td 客户端
  region_batch_har.py 代理 URL 拼装
  run_full.py        常量与密码编码
artifacts/           运行数据（账号记录、cookie 存档、profile）
docs/                结论文档
.env / .env.example
README.md
```

---

## 四、六个环节

### 1. 邮箱 `mail.py`

建箱、拍快照、等验证码。

**快照必须在发码之前**：

```python
sn = mail.snapshot(addr)   # 先拍基线
send_otp(addr)             # 再发码
code = mail.wait_code(addr, before_ids=sn)
```

顺序错了会表现为「收码超时」—— 邮件 2 秒就到，会被当成基线里的旧邮件跳过。这个坑曾造成 50% 失败率。

**域名轮换**：Meta 对邮箱域名做信誉判定，一个域名被大量使用后几十分钟内就被拉黑。所以：

- 从候选域名里挑没被标记的
- 建号被拒（403）就把该域名记进冷却表 `artifacts/mail_domains.json`，冷却 1 小时
- 并发时不同账号尽量用不同域名

### 2. 代理 `proxy.py`

一号一个 `sid`，粘性 IP 全程不漂移。

**重开同一 profile 必须复用同一条代理** —— 否则出口 IP 变化会让服务端作废 pending 流程（表现为验证码 400）。

### 3. 会话 `session.py`

一个号一个 `launch_persistent_context` 目录（真隔离，不是共享浏览器里的 `new_context`）。

**所有请求走 `page.evaluate(fetch)`**，走 Chrome 网络栈。实测指纹对比：

```
page.evaluate(fetch)   ja4 = t13d1518h2_8daaf6152771_e2d80978ab2e
                       扩展 20 个，HTTP2 akamai = 52d84b11737d980aef856699f885ca86

ctx.request            ja4 = t13d5211_b262b3658495_8e6e362c5eac
                       扩展 11 个，HTTP2 akamai = None
```

### 4. 注册 `register.py`

```
[1]  POST /api/auth/native/restart
[1b] POST /api/auth/native/login-options      ← 容易漏，官方前端会调
[2]  POST /api/auth/native/send-otp
[3]  POST /api/auth/native/confirm-otp
[4]  POST /api/auth/native/register-completion
```

每请求前从 cookie 重读 CSRF（服务端会轮换），并带 `X-Hatch-Waterfall-Id`。

`confirm-otp` 返回 400「Enter the security code」是瞬时的 —— **换新码重试，不要用同一个码重试**（会损坏会话变成 `registrationBlocked`）。

`register-completion` 成功后 `hatch_native_auth_csrf` 会被删掉，之后接口返回 403 是正常的 —— **判定看页面状态，不看 API 状态码**。

### 5. 验证探测 `verify.py`

注册成功后立刻查 `ccv-status` 与 `age-verification/status`。判 `REQUIRED` 就跳过激活，省 40 秒。

### 6. 激活 `activate.py`

```
/access  →  点「繼續」触发 accept-tos
         →  点「加入等候名单」（如果有）
         →  回首页触发 vm/wake
```

三个条件全满足才算可用：

```python
ccvStatus == 'not_required' and waitlistStatus == 'admitted' and hasProvisionedVm == 'true'
```

---

## 五、怎么判断注册成败

### 三个信号

**① HTTP 状态码 —— 最硬**

```json
POST /api/auth/native/register-completion  →  403
{"type":"registrationBlocked","title":"Registration Blocked"}
```

前面三步全是 201/200，**必须走到最后一步才知道结果**。

**② 耗时 —— 最快旁证**

```
register 200   91~93 秒   走完全流程（含验证探测）
register 403   31~35 秒   最后一步被快速拒
```

**③ 验证探测**

```
状态不明（ccv=unknown(403) state=unknown(403)）  ← 号建成了（403 是 CSRF 已删）
需实名验证（SELFIE/ID）                          ← 号建成但被要求实名
```

### 定位问题用单变量法

403 是「邮箱域名 × 出口 IP × 设备指纹」的**联合判定**。定位时必须控制变量：

```
固定：地区、代理、浏览器配置、姓名生日
只变：邮箱域名
各跑 1 个号
```

---

## 六、实测结论（2026-12-14）

### 邮箱域名是决定因素

| 邮箱 | register | 结论 |
|---|---|---|
| 真实 Hotmail | **200** | 可用 |
| `qabq.com` | 200 → 之后 403 | 25 分钟内被烧 |
| `sugtbt.com` | 200 → 之后 403 | 同上 |
| `end.tw` `nqmo.com` `uuf.me` `6n9.net` | 403 | 已拉黑 |

**mail.td 的免费域名被消耗得很快。长期跑必须用真实邮箱，或不断补充新域名。**

### 地区差异

| 出口 | register | 政策 |
|---|---|---|
| 香港住宅 | 200 | 视邮箱域名而定 |
| 美国住宅 | 200 | 强制实名 SELFIE + ID |
| 中国（Shifter） | 连不上 muse.ai | — |

### 性能

```
单号注册        31~93 秒
完整激活        88~190 秒
3 路并发        约 2.2 个/分钟
```

---

## 附：文档

只保留今天实测确认的内容。没在清单里的就是没确认过，不要当事实用。

| 文档 | 内容 |
|---|---|
| docs/01-今日确认清单.md | 今天确认的全部事实，每条注明怎么确认的 |
| docs/74-403阻断的判定与解决办法.md | 被 403 挡住时怎么定位、怎么解 |
| docs/75-预热实验与结论.md | 预热有没有用、什么时候有用 |

---|---|
| docs/74-403阻断的判定与解决办法.md | 注册被 403 挡住时怎么定位、怎么解（含七条已排除原因） |
| docs/75-预热实验与结论.md | 预热到底有没有用、什么时候有用 |

---

## 七、注意事项

- `.env` 含代理密码与 API token，已在 `.gitignore` 里，不要提交
- `artifacts/` 含账号凭据与 cookie，不要外传
- 并发建议 5 路以内；子进程错开 2.5 秒启动，否则多个 Chrome 抢资源会崩
- Playwright 同步接口绑定线程，跨线程报 `greenlet error` —— 并发必须用子进程
- `hatch_sess` 是会话 cookie，Chrome 不写盘，重开 profile 必须从 `cookies_*.json` 注入
