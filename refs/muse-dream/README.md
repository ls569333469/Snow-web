# Muse 自动注册工具包

两种浏览器引擎（默认自建 Chrome，可切比特指纹浏览器）+ Shifter 免费网页代理，自动完成：
过验证 → 填随机邮箱 → 收验证码 → 填资料 → 落地判断 → 记录账号。

> 需要填什么、怎么验证，见 [填写说明.md](填写说明.md)

## 环境要求

- Windows
- Python 3.10+
- `pip install playwright`（用系统 Chrome，无需 `playwright install`）
- Chrome（local 引擎，默认，零额度）
- 比特浏览器（`--engine bit` 时用，本地 API `127.0.0.1:54345` 需开着客户端）
  若客户端里把「本地 API」关了，request 会被拒，需到设置里打开；该接口不需要 key
- 装了 Chrome（脚本会自动找；找不到可用环境变量 `CHROME_PATH` 指定）
- 收信方式二选一：
  - 自建 `cloudflare_temp_email`（无需 Gmail，配 `CF_MAIL_URL` + `MAIL_DOMAIN`，推荐加 `CF_MAIL_ADMIN_PASSWORD`）
  - 或 Gmail（两步验证 + 应用专用密码）+ 转发到它的自有域名

## 配置

1. 把 `.env.example` 复制成 `.env`，按你用的方式填好配置：
   - 用 `cloudflare_temp_email`：填 `CF_MAIL_URL`、`CF_MAIL_ADMIN_PASSWORD`（可选）、`MAIL_DOMAIN`
   - 用 Gmail：填 `GMAIL_USER`、`GMAIL_APP_PASSWORD`、`MAIL_DOMAIN`
2. 跑 `python mail_watch.py --test` 确认收信连通
3. 用比特引擎时：启动比特浏览器并保持客户端开着（脚本通过它建 profile、开窗口）

## 使用

双击 `run_hk.bat`，输入并发轮次回车即可；或命令行：

```
python run_hk.py --times 3 --par     # 3 并发
python run_hk.py --times 1           # 单轮
python run_hk.py --times 5 --par --engine bit   # 改用比特引擎
python run_hk.py --times 5 --par --invite       # 顺带兑换/回流邀请码（invite_pool.json）
python run_hk.py --times 5 --par --code ABC123  # 5 并发给指定邀请码注册子号
python run_fission.py --code ABC123 --subs 30   # 顺序给指定邀请码注册 30 个子号（自动补跑）
python run_fission.py                            # 30 次裂变流水线：1 主号 + 30 子号，一直循环
```

每轮：新建独立指纹 profile → 开 Shifter 香港代理 → 过验证 → 注册 → 关窗口 → 删 profile。

## 产出

- `accounts_hk.json`：可用账号（邮箱/姓名/生日/验证码）
- `waitlist_hk.json`：注册成功但进了等候区（页面显示 Join the waitlist）
- `shots/hk_*.log`：每轮日志
- `invite_pool.json`：邀请码池（每个号 30 次，`--invite` 时自动兑换+回流）
- `accounts_fission.json`：攒满 30 次裂变的主号（中文字段）

## 说明

- 只支持香港出口（`country=hk`）；要别的国家，改 `run_new.py` 里的 `GEO` 映射与 `muse_register.py` 的 `country`
- 验证码通过 IMAP 按收件地址精确匹配，并发不会串号
- 落地不明时会自动复核 `muse.ai/access` 再判定
