# Muse 自动注册流水线

给一个目标数字，自动注册出对应数量的可用账号。

---

## 上手

```bash
pip install playwright requests && playwright install chromium
# 本机需装 Google Chrome

cp .env.example .env      # 填 MAILTD_API_TOKEN / MAILTD_BASE_URL / MAILTD_DOMAIN / PROXY

python muse.py doctor                             # 自检
python muse.py register --count 1 --region hk     # 单号验证
python muse.py run --target 10 --workers 5 --region hk
```

控制台：`python ui/server.py` → http://127.0.0.1:8787

---

## 命令

```
doctor                        环境自检
run --target N                自动跑到凑够 N 个可用号
register --count 1            单号注册
activate --profile <名>       续做激活
board                         结果总览
invite code   --profile <名>         取本号专属邀请码并入池
invite redeem --profile <名> CODE    兑换指定邀请码
invite accounts                      列出可拿来刷邀请的账号
invite fill CODE --limit 30 --workers 1
                                     --workers 1 一个一个刷；>1 并发刷
invite board                         看码池
```

`run` 参数：`--target` 数量 / `--workers` 并发 / `--region` 地区 / `--budget` 尝试上限

地区实测只验证过 `hk`（免实名）和 `us`（强制实名）。

---

## 可用判定

```python
ccvStatus == 'not_required' and waitlistStatus == 'admitted' and hasProvisionedVm == 'true'
```

从页面内嵌状态读，不调接口（建号后 CSRF 被删，接口一律 403）。

---

## 出问题

| 现象 | 看哪篇 |
|---|---|
| `register 403` | [docs/74-403阻断的判定与解决办法.md](docs/74-403阻断的判定与解决办法.md) |
| 某个结论有没有依据 | [docs/01-今日确认清单.md](docs/01-今日确认清单.md) |
| 想加预热 | [docs/75-预热实验与结论.md](docs/75-预热实验与结论.md) |
| 全部设计与交接 | [docs/00-产品需求文档-PRD.md](docs/00-产品需求文档-PRD.md) |

**当前唯一瓶颈是邮箱域名：真实邮箱能过，mail.td 的免费域名会被快速拉黑。**

---

## 注意

`.env` 与 `artifacts/` 含凭据，不要提交、不要外传。并发控制在 5 路以内，批次间隔 5～10 分钟。
