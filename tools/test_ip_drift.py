"""实测：一次注册全流程中出口 IP 是否漂移。

每一步都查出口 IP，看服务端是否会看到同一账号注册过程中换 IP。
"""
import json
import os
import sys
import time

sys.stdout.reconfigure(encoding='utf-8', errors='replace')
WEB = r'D:\Axiangmu\muse网页端\web'
os.chdir(WEB)
sys.path.insert(0, WEB)

import envload  # noqa: E402
envload.load()
from region_batch_har import (HarFlow, pw_proxy, proxy_for, new_sid,
                              ip_via)  # noqa: E402
from mailtd_adapter import make_mailtd  # noqa: E402
from playwright.sync_api import sync_playwright  # noqa: E402

MBASE = 'https://muse.ai'
UA = ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
      '(KHTML, like Gecko) Chrome/158.0.0.0 Safari/537.36')

REGION = 'BR'
TTL = 600

print('=' * 100, flush=True)
print(f'测试: region={REGION}  sid=新建  ttl={TTL}', flush=True)
print('=' * 100, flush=True)

sid = new_sid()
proxy = proxy_for(REGION, sid=sid, ttl=TTL)
print(f'  sid = {sid}', flush=True)
print(f'  proxy = ...sid-{sid}-ttl-{TTL}...', flush=True)

ips = []


def mark(label):
    ip = ip_via(proxy, timeout=25)
    ips.append((label, ip))
    print(f'  [{time.strftime("%H:%M:%S")}] {label:<28} IP={ip}', flush=True)
    return ip


mark('① 建 sid 后')

mail = make_mailtd()
st, addr, _ = mail.create()
print(f'  邮箱: {addr}', flush=True)

pw = sync_playwright().start()
br = pw.chromium.launch(channel='chrome', headless=True,
                        args=['--ignore-certificate-errors'])
ctx = br.new_context(locale='pt-BR', timezone_id='America/Sao_Paulo',
                     viewport={'width': 1366, 'height': 900},
                     proxy=pw_proxy(proxy), user_agent=UA)
f = HarFlow(ctx, REGION)
f.lang = 'pt-BR,pt;q=0.9,en;q=0.8'

mark('② bootstrapped 前')
print(f'  bootstrap={f.bootstrap()}', flush=True)
mark('③ bootstrap 后')

# 浏览器实际出口
page = ctx.new_page()


def page_ip():
    try:
        page.goto('https://api.ipify.org?format=json', timeout=40000,
                  wait_until='domcontentloaded')
        page.wait_for_timeout(1500)
        return (page.inner_text('body') or '').strip()[:80]
    except Exception as e:
        return f'ERR {type(e).__name__}'


print(f'  浏览器出口: {page_ip()}', flush=True)
mark('④ 浏览器访问后')

sn = mail.snapshot(addr)
t0 = time.time()
s, t = f._do('POST', '/api/auth/native/send-otp',
             {'contact_point': addr, 'region': REGION}, None)
print(f'  send-otp [{s}]  ({time.time() - t0:.1f}s)', flush=True)
mark('⑤ send-otp 后')

code, _ = mail.wait_code(addr, max_wait=140, before_ids=sn)
print(f'  code={code}  (等待 {time.time() - t0:.0f}s)', flush=True)
mark('⑥ 等验证码后')

s2, t2 = f._do('POST', '/api/auth/native/confirm-otp',
               {'otp_code': code, 'remember_device': True,
                'supports_muse_link_transparency': True,
                'security_key_related_origins': True}, None)
j2 = {}
try:
    j2 = json.loads(t2)
except Exception:
    pass
print(f'  confirm-otp [{s2}] state={j2.get("registration_state")}',
      flush=True)
mark('⑦ confirm-otp 后')

ctos = (j2.get('tos') or {}).get('content_version')
s3, t3 = f._do('POST', '/api/auth/native/register-completion',
               {'date_of_birth': '1992-03-08', 'first_name': 'Lucas',
                'last_name': 'Silva', 'tos_content_version': ctos,
                'remember_device': True}, None)
print(f'  register-completion [{s3}]', flush=True)
mark('⑧ register-completion 后')

r = ctx.request.get(MBASE + '/api/hatch/ccv-status', timeout=25000)
print(f'  ccv = {(r.text() or "")[:90]}', flush=True)
mark('⑨ 查 ccv 后')

print()
print('=' * 100, flush=True)
print('IP 漂移分析', flush=True)
print('=' * 100, flush=True)
uniq = []
for label, ip in ips:
    print(f'  {label:<28} {ip}', flush=True)
    if ip not in uniq:
        uniq.append(ip)
print()
print(f'  不同 IP 数量: {len(uniq)}  →  {"⚠ 漂移了" if len(uniq) > 1 else "✅ 全程同一 IP"}', flush=True)
print(f'  IP 列表: {uniq}', flush=True)

with open('ip_drift_test.json', 'w', encoding='utf-8') as fp:
    json.dump({'sid': sid, 'region': REGION, 'ttl': TTL,
               'marks': ips, 'unique': uniq, 'account': addr},
              fp, ensure_ascii=False, indent=2)
print('\n  已保存 ip_drift_test.json', flush=True)

try:
    ctx.close(); br.close(); pw.stop()
except Exception:
    pass
