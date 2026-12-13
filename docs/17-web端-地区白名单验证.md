# 17 web 端 · Web 通道的 region 白名单（这才是 JP 全灭的真因）

日期：2026-12-05 ｜ 通道：`muse.ai` 的 `/api/auth/native/*` ｜ 每个 region 用**独立 sticky IP**（全新出口，排除"IP 脏"）

## 一、实测结果

| region | 出口 IP（全新） | confirm-otp | register-completion | 结果 |
|---|---|---|---|---|
| **US** | 多次，含 108.212.190.34 / 23.241.2.62 等 | 200 | 200 | ✅ 可建号（16 轮 10 成） |
| **CA** | 69.166.116.49 | 200 | **200** | ✅ acct 1539744829214849 |
| **BR** | 132.255.219.252 | 200 | **200** | ✅ acct 1418760821331110 |
| JP | 125.202.119.89（全新 sticky）、多个轮换 IP | 200 | **403** | ❌ registrationBlocked |
| SG | 101.127.247.206 | 200 | **403** | ❌ |
| DE | 46.114.196.139 | 200 | **403** | ❌ |
| GB | 92.16.13.38 | 200 | **403** | ❌ |
| AU | 180.150.114.5 | 200 | **403** | ❌ |

> 所有 case 的 `restart/send-otp/confirm-otp` **全部 201/200**，只有最后 `register-completion` 被拒 —— 说明是**建号放行策略**，不是协议、不是验证码、不是 IP 复用。

## 二、结论（纠正之前的判断）

1. **我之前说"JP IP 不干净"是错的**。JP 用**全新 IP**（`sid-jpnewtest01` → 125.202.119.89，首次使用）**第一轮就 403**。
   → 真实原因是 **`region` 是 web 通道的放量白名单 key，JP 不在名单里**。
2. **web 通道当前可建号地区：US / CA / BR**（实测 200 并拿到 frl_account_id）。
   不可建号：JP / SG / DE / GB / AU（全部 403，且都是新 IP 首轮）。
3. **`region` 不只是条款文案/语言**，它直接决定服务端是否允许建号。
   （我们能自由传 `region`（JP/US/CN/GB 都能 send-otp 201），但**只有名单内地区能过最后一步**。）
4. 规律推测：北美（US/CA）+ 巴西 已放量；EU（DE/GB）与亚太（JP/SG/AU）暂未开放 web 建号。

## 三、这解释了你说的矛盾

> 「MuMu 里 APK 用 JP IP 注册 Muse 成功率 90%+，web 用 JP 全灭」

**因为这是两条不同的通道，放量名单不同：**

| | web 通道（`/api/auth/native/*`） | APK 通道（`/hatch/auth/*`） |
|---|---|---|
| 设备证明 | 无（只有 datr/cookie） | 有（Keystore attestation + device_id/fdid/os_age_range） |
| 单 IP 配额 | **1 个/IP**（A 组实测） | 你实测 JP 可 90%+（未见 1 IP 限制） |
| 可用 region | US / CA / BR | **含 JP**（你实测 90%） |
| 风控口径 | 严（按 region+IP） | 宽（有设备证明） |

所以：**要做 JP → 必须走 APK 通道（MuMu/Frida）**；web 通道只能做 **US/CA/BR**。

## 四、web 通道要成规模的条件（已量化）

- region ∈ {US, CA, BR}
- 每个号一个**全新出口 IP**（403 就换 IP 重试）
- 遇 503 / 取码延迟 → 重试
- 实测稳定率：US 16 轮 10 成（62%）、单 IP 严格 1 个（A 组 1/4）

## 五、补充：web 前端真实埋点序列（抓包得到，供完整性对照）

真 Chrome 完整 UI 流程里，`POST /api/auth/caa-events` 上报两条事件流的全过程：

```
caa_acquisition_client_events_rl:
  registration_flow_state / state=registration_start / step=contactpoint / entry_point=login_home
caa_acquisition_client_events_rl:
  confirmation_flow_state / state=confirmation_flow_sent
  confirmation_flow_state / state=confirmation_next
  confirmation_flow_state / state=confirmation_success
  registration_flow_state / state=birthday_start
  registration_flow_state / state=birthday_next
  registration_flow_state / state=create_attempt        ← 提交前
  registration_flow_state / state=create_failure         ← 失败后，exception_type=registrationBlocked
```

结论：**埋点不是 403 的原因**（真浏览器发全套埋点也 403，且它自己上报 `create_failure: registrationBlocked`）。
但它对排查很有用：以后可以用 `create_attempt/create_failure` 事件直接区分"是客户端提交了但被拒"还是"根本没提交"。

## 六、复现

```powershell
cd "D:\Axiangmu\Snow Auto Register网页端\web"

# region 白名单扫描（每个 region 独立 sticky IP）
python region_scan.py CA AU BR
python region_scan.py SG DE GB

# 结果文件
#   region_scan_result.json（最后一次扫描，会覆盖）
```

## 七、下一步（可选）

- 继续扫更多地区（MX / IN / ID / PH / FR / IT / ES …）把 web 白名单补全（每个 region 约 1 分钟 + 1 个邮箱）
- 若要 JP：接回 APK 通道（你项目 `platforms/muse/app_protocol.py` + `attestation_client.py`，MuMu 侧你已 90%）
