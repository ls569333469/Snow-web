"""导出全部账号数据与登录凭证（含 mail.td 邮箱，可长期重新登录）。

数据来源：
  region_v2.jsonl     历史注册账号
  region_v2_td.jsonl  mail.td 账号
  login_creds.jsonl   已抓取的 hatch_sess cookie

输出：
  存档-<日期>-全部账号.xlsx   三个 sheet：账号总表 / 登录凭证 / 汇总
  存档-<日期>-全部账号.csv
"""
import csv
import json
import os
import sys
from collections import Counter
from datetime import datetime

sys.stdout.reconfigure(encoding='utf-8', errors='replace')

D = r'D:\Axiangmu\muse网页端'
WEB = os.path.join(D, 'web')

REG_FILES = [
    os.path.join(WEB, 'region_v2.jsonl'),
    os.path.join(WEB, 'region_v2_td.jsonl'),
]
CRED_FILE = os.path.join(WEB, 'login_creds.jsonl')
MAILBOX_FILE = os.path.join(WEB, 'mailtd_accounts.jsonl')

MAILTD_PASSWORD = os.environ.get('MAILTD_PASSWORD') or ''
MAILTD_DOMAIN = os.environ.get('MAILTD_DOMAIN') or 'nqmo.com'

# ── 0. 读邮箱账号表（mail.td 的 id，用于永久复登）──
mailboxes = {}
if os.path.exists(MAILBOX_FILE):
    for line in open(MAILBOX_FILE, encoding='utf-8'):
        line = line.strip()
        if not line:
            continue
        try:
            m = json.loads(line)
        except Exception:
            continue
        if m.get('address'):
            mailboxes[m['address']] = m
print(f'邮箱账号表: {len(mailboxes)} 条')

# ── 1. 读注册结果（去重邮箱）──
regs = {}
for path in REG_FILES:
    if not os.path.exists(path):
        continue
    for line in open(path, encoding='utf-8'):
        line = line.strip()
        if not line:
            continue
        try:
            r = json.loads(line)
        except Exception:
            continue
        if r.get('result') != 'OK':
            continue
        addr = r.get('addr')
        if not addr:
            continue
        # 后到的覆盖先到的（保留最新一次）
        regs[addr] = r

print(f'注册账号（去重）: {len(regs)}')

# ── 2. 读 cookie 凭证 ──
creds = {}
if os.path.exists(CRED_FILE):
    for line in open(CRED_FILE, encoding='utf-8'):
        line = line.strip()
        if not line:
            continue
        try:
            c = json.loads(line)
        except Exception:
            continue
        if c.get('result') == 'OK' and c.get('cookies', {}).get('hatch_sess'):
            creds[c.get('email')] = c

print(f'已抓 cookie 凭证: {len(creds)}')

# ── 3. 组装 ──
COLS = ['序号', '注册时间', '国家', '邮箱', '邮箱类型', '邮箱密码', '邮箱账号ID',
        'frl_account_id', '出口IP', 'register状态', 'TOS版本',
        'hatch_sess', 'datr', 'hatch_native_auth_device', 'hatch_native_auth_temp',
        'auth_meta_session', '有cookie', 'HAR文件']

rows = []
for i, (addr, r) in enumerate(sorted(regs.items(), key=lambda x: x[1].get('ts') or ''), 1):
    c = creds.get(addr) or {}
    ck = c.get('cookies') or {}
    mb = mailboxes.get(addr) or {}
    is_td = addr.split('@')[-1] in ('nqmo.com', 'end.tw', 'uuf.me', '6n9.net',
                                    'sugtbt.com', 'qabq.com')
    ams = c.get('auth_meta_session')
    rows.append({
        '序号': i,
        '注册时间': r.get('ts'),
        '国家': r.get('cc'),
        '邮箱': addr,
        '邮箱类型': ('mail.td' if is_td else '临时邮箱(已过期风险)'),
        '邮箱密码': (mb.get('password') or MAILTD_PASSWORD) if is_td else '',
        '邮箱账号ID': mb.get('id', ''),
        'frl_account_id': r.get('acct'),
        '出口IP': r.get('ip'),
        'register状态': r.get('register'),
        'TOS版本': r.get('tos_confirm') or r.get('tos_used'),
        'hatch_sess': ck.get('hatch_sess', ''),
        'datr': ck.get('datr', ''),
        'hatch_native_auth_device': ck.get('hatch_native_auth_device', ''),
        'hatch_native_auth_temp': ck.get('hatch_native_auth_temp', ''),
        'auth_meta_session': (json.dumps(ams, ensure_ascii=False) if ams else ''),
        '有cookie': '是' if ck.get('hatch_sess') else '否',
        'HAR文件': r.get('har'),
    })

stamp = datetime.now().strftime('%Y%m%d')
base = os.path.join(D, f'存档-{stamp}-全部账号')
csv_path = base + '.csv'
xlsx_path = base + '.xlsx'

with open(csv_path, 'w', encoding='utf-8-sig', newline='') as f:
    w = csv.DictWriter(f, fieldnames=COLS)
    w.writeheader()
    for r in rows:
        w.writerow(r)

try:
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill, Alignment
    from openpyxl.utils import get_column_letter

    wb = Workbook()
    hdr_fill = PatternFill('solid', fgColor='1F4E79')
    hdr_font = Font(color='FFFFFF', bold=True, size=11)
    ok_fill = PatternFill('solid', fgColor='E2EFDA')
    no_fill = PatternFill('solid', fgColor='FFF2CC')

    ws = wb.active
    ws.title = '账号总表'
    ws.append(COLS)
    for ci in range(1, len(COLS) + 1):
        cell = ws.cell(row=1, column=ci)
        cell.fill = hdr_fill
        cell.font = hdr_font
        cell.alignment = Alignment(horizontal='center', vertical='center')
    for r in rows:
        ws.append([r.get(k, '') for k in COLS])
        ri = ws.max_row
        fill = ok_fill if r['有cookie'] == '是' else no_fill
        for ci in range(1, len(COLS) + 1):
            ws.cell(row=ri, column=ci).fill = fill

    widths = {'序号': 6, '注册时间': 20, '国家': 8, '邮箱': 36, '邮箱类型': 14,
              '邮箱密码': 20, '邮箱账号ID': 38, 'frl_account_id': 22, '出口IP': 17, 'register状态': 14,
              'TOS版本': 46, 'hatch_sess': 30, 'datr': 26,
              'hatch_native_auth_device': 30, 'hatch_native_auth_temp': 30,
              'auth_meta_session': 30, '有cookie': 10, 'HAR文件': 40}
    for i, col in enumerate(COLS, 1):
        ws.column_dimensions[get_column_letter(i)].width = widths.get(col, 16)
    ws.freeze_panes = 'E2'

    # sheet2：完整凭证明细
    ws2 = wb.create_sheet('登录凭证明细')
    C2 = ['邮箱', '邮箱密码', '国家', 'frl_account_id', 'hatch_sess', 'datr',
          'hatch_native_auth_device', 'hatch_native_auth_temp', 'auth_meta_session']
    ws2.append(C2)
    for ci in range(1, len(C2) + 1):
        cell = ws2.cell(row=1, column=ci)
        cell.fill = hdr_fill
        cell.font = hdr_font
    for r in rows:
        if not r['hatch_sess']:
            continue
        ws2.append([r.get(k, '') for k in C2])
    for i, wd in enumerate([36, 20, 8, 22, 92, 26, 30, 30, 60], 1):
        ws2.column_dimensions[get_column_letter(i)].width = wd

    # sheet3：汇总
    ws3 = wb.create_sheet('汇总')
    ws3.append(['项目', '数值'])
    for ci in (1, 2):
        ws3.cell(row=1, column=ci).fill = hdr_fill
        ws3.cell(row=1, column=ci).font = hdr_font
    ws3.append(['导出时间', datetime.now().strftime('%Y-%m-%d %H:%M')])
    ws3.append(['账号总数', len(rows)])
    ws3.append(['有 cookie 凭证', sum(1 for r in rows if r['hatch_sess'])])
    ws3.append(['无 cookie 凭证', sum(1 for r in rows if not r['hatch_sess'])])
    ws3.append([])
    ws3.append(['按国家', '数量'])
    for cc, n in sorted(Counter(r['国家'] for r in rows).items()):
        ws3.append([cc, n])
    ws3.append([])
    ws3.append(['按邮箱类型', '数量'])
    for t, n in sorted(Counter(r['邮箱类型'] for r in rows).items()):
        ws3.append([t, n])
    ws3.column_dimensions['A'].width = 22
    ws3.column_dimensions['B'].width = 18

    wb.save(xlsx_path)
except Exception as e:
    xlsx_path = f'Excel 失败: {e}'

print(f'\n✅ 导出完成')
print(f'  Excel: {xlsx_path}')
print(f'  CSV  : {csv_path}')
print(f'  账号: {len(rows)}  有cookie: {sum(1 for r in rows if r["hatch_sess"])}')

