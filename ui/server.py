#!/usr/bin/env python3
"""muse.py 的本地审查界面。

零依赖（只用 Python 内置 http.server），一个文件跑起来。

    python ui/server.py              默认 http://127.0.0.1:8787
    python ui/server.py --port 9000

界面分三块：
  · 概览   账号/码池/cookie 存档的实时数字
  · 操作   注册、激活、取码、兑换、恢复，带参数表单和实时日志
  · 设计   五阶段链路与代码位置的对照，用来审查功能设计

后端接口：
  GET  /                  页面
  GET  /api/state         数据快照
  GET  /api/jobs          任务列表与日志
  POST /api/run           起一个任务 {"action":"...","args":{...}}
  POST /api/stop/<id>     中止任务
"""
import argparse
import json
import os
import subprocess
import sys
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

ART = os.path.join(ROOT, 'artifacts')
PROFILES = os.path.join(ART, 'profiles')
RESULT_FILE = os.path.join(ART, 'hk_accounts.json')
POOL_FILE = os.path.join(ROOT, 'invite_pool.json')
PY = sys.executable
ENTRY = os.path.join(ROOT, 'muse.py')

# ════════════════════════════════════════════════════════════════════
#  任务管理
# ════════════════════════════════════════════════════════════════════

JOBS = {}
JOB_LOCK = threading.Lock()
MAX_JOBS = 40


class Job:
    def __init__(self, action, cmd, label):
        self.id = uuid.uuid4().hex[:8]
        self.action = action
        self.cmd = cmd
        self.label = label
        self.lines = []
        self.status = 'running'
        self.started = time.time()
        self.finished = None
        self.proc = None
        self.rc = None

    def add(self, line):
        self.lines.append(line.rstrip('\n'))
        if len(self.lines) > 4000:
            del self.lines[:1000]

    def snapshot(self, since=0):
        return {
            'id': self.id, 'action': self.action, 'label': self.label,
            'status': self.status, 'rc': self.rc,
            'started': self.started, 'finished': self.finished,
            'elapsed': round((self.finished or time.time()) - self.started, 1),
            'lines': self.lines[since:], 'total': len(self.lines),
            'cmd': ' '.join(self.cmd),
        }


def launch(action, args, label):
    """把动作翻译成 muse.py 命令并起子进程。"""
    cmd = [PY, '-u', ENTRY]
    if action == 'register':
        cmd += ['register', '--count', str(int(args.get('count') or 1))]
        if args.get('headless'):
            cmd.append('--headless')
    elif action == 'batch':
        cmd += ['batch', '--count', str(int(args.get('count') or 1)),
                '--workers', str(int(args.get('workers') or 5))]
        if args.get('headless'):
            cmd.append('--headless')
    elif action == 'activate':
        cmd += ['activate', '--profile', str(args.get('profile') or '')]
    elif action == 'verify':
        cmd += ['verify', '--profile', str(args.get('profile') or '')]
    elif action == 'restore':
        cmd += ['restore', str(args.get('profile') or '')]
    elif action == 'login':
        cmd += ['login', '--email', str(args.get('email') or '')]
    elif action == 'invite-code':
        cmd += ['invite', 'code', '--profile', str(args.get('profile') or '')]
    elif action == 'invite-redeem':
        cmd += ['invite', 'redeem', '--profile',
                str(args.get('profile') or ''), str(args.get('code') or '')]
    elif action == 'doctor':
        cmd += ['doctor']
    elif action == 'board':
        cmd += ['board']
    else:
        raise ValueError(f'未知动作: {action}')

    job = Job(action, cmd, label or action)
    with JOB_LOCK:
        JOBS[job.id] = job
        if len(JOBS) > MAX_JOBS:
            for k in sorted(JOBS, key=lambda x: JOBS[x].started)[:-MAX_JOBS]:
                JOBS.pop(k, None)

    def runner():
        try:
            job.proc = subprocess.Popen(
                cmd, cwd=ROOT, stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT, text=True,
                encoding='utf-8', errors='replace', bufsize=1)
            for line in job.proc.stdout:
                job.add(line)
            job.rc = job.proc.wait()
            job.status = 'done' if job.rc == 0 else 'failed'
        except Exception as e:
            job.add(f'[启动失败] {type(e).__name__}: {e}')
            job.status = 'failed'
        finally:
            job.finished = time.time()

    threading.Thread(target=runner, daemon=True).start()
    return job


# ════════════════════════════════════════════════════════════════════
#  数据快照
# ════════════════════════════════════════════════════════════════════

def read_json(path, default):
    try:
        with open(path, encoding='utf-8') as f:
            return json.load(f)
    except Exception:
        return default


def state():
    rows = read_json(RESULT_FILE, [])
    if not isinstance(rows, list):
        rows = []
    pool = read_json(POOL_FILE, [])
    if not isinstance(pool, list):
        pool = []

    archives = []
    if os.path.isdir(ART):
        for f in sorted(os.listdir(ART)):
            if f.startswith('cookies_') and f.endswith('.json'):
                d = read_json(os.path.join(ART, f), {})
                archives.append({
                    'file': f,
                    'profile': f[len('cookies_'):-len('.json')],
                    'email': d.get('email') or '',
                    'cookies': len(d.get('cookies_full') or
                                   d.get('cookies') or []),
                    'saved_at': d.get('saved_at') or '',
                })

    profs = []
    if os.path.isdir(PROFILES):
        for d in sorted(os.listdir(PROFILES)):
            p = os.path.join(PROFILES, d)
            if os.path.isdir(p):
                try:
                    sz = sum(os.path.getsize(os.path.join(p, x))
                             for x in os.listdir(p)
                             if os.path.isfile(os.path.join(p, x)))
                except Exception:
                    sz = 0
                profs.append({'name': d, 'mb': round(sz / 1048576, 1)})

    ok = [r for r in rows if r.get('ok')]
    needv = [r for r in rows if r.get('verify_required')]
    sess = [r for r in rows if r.get('has_sess')]

    pool_avail = sum(
        1 for r in pool
        if r.get('status') == 'available'
        and int(r.get('use_count') or 0) < int(r.get('max_uses') or 30))
    pool_left = sum(
        int(r.get('max_uses') or 30) - int(r.get('use_count') or 0)
        for r in pool
        if r.get('status') == 'available')

    return {
        'summary': {
            'accounts': len(rows),
            'usable': len(ok),
            'need_verify': len(needv),
            'with_session': len(sess),
            'archives': len(archives),
            'profiles': len(profs),
            'pool_codes': len(pool),
            'pool_available': pool_avail,
            'pool_remaining': pool_left,
        },
        'accounts': rows,
        'pool': pool,
        'archives': archives,
        'profiles': profs[-40:],
        'now': time.time(),
    }


def job_list():
    with JOB_LOCK:
        items = sorted(JOBS.values(), key=lambda j: -j.started)
    return [j.snapshot() for j in items]


# ════════════════════════════════════════════════════════════════════
#  功能矩阵与文档
# ════════════════════════════════════════════════════════════════════

# state: ok=已实现并实测通过 / part=已实现但有限制 / todo=未实现 / block=外部阻断
FEATURES = [
    ('环境自检', 'ok', 'doctor',
     '检查依赖、邮箱建箱、代理出口 IP、TLS 指纹是否像 Chrome、数据概况'),
    ('单号注册', 'ok', 'register --count 1',
     '四步接口：restart → send-otp → confirm-otp → register-completion'),
    ('邮箱快照时序', 'ok', 'register',
     '快照必须在发码之前，否则秒到的邮件被当旧邮件跳过（曾造成 50% 超时）'),
    ('CSRF 轮换处理', 'ok', 'register',
     '每次请求前从 cookie 重读；register 后 cookie 会被删，属正常'),
    ('confirm 400 重试', 'ok', 'register',
     '报「请输入安全码」是瞬时的，换新码重试，最多三次'),
    ('批量注册', 'ok', 'batch --count N --workers M',
     '多子进程并行，逻辑只有一份；启动期崩溃自动重跑一次'),
    ('验证要求探测', 'ok', 'verify --profile X',
     '查 ccv-status 与 age-verification，判 REQUIRED 即跳过激活，省四十秒'),
    ('激活（accept-tos）', 'ok', 'activate --profile X',
     '点披露页按钮触发 accept-tos，把 isTosAccepted 从 false 变 true'),
    ('激活（vm/wake）', 'ok', 'activate --profile X',
     '回首页触发虚拟机唤醒，等到 admitted + hasProvisionedVm=true'),
    ('取邀请码', 'ok', 'invite code --profile X',
     'POST /api/hatch/invite，返回 code 与 30 次额度，自动入池'),
    ('兑换邀请码', 'ok', 'invite redeem --profile X CODE',
     '按 success 字段判定；自己码不能用；未激活返回 403'),
    ('邀请码池', 'ok', 'invite board',
     '取码先预扣、失败退还、死码标记，避免并发重复领'),
    ('cookie 全量存档', 'ok', '任意流程后自动',
     '含 domain/path/expires/httpOnly；会话 cookie 补远期有效期'),
    ('cookie 恢复会话', 'ok', 'restore <存档>',
     '注入存档重建会话，实测拿到 ELIGIBLE 活号并成功兑换'),
    ('profile 自动注入', 'ok', '所有基于 profile 的命令',
     'hatch_sess 不写盘，所以每次打开都从存档注入，实现跨进程复用'),
    ('验证码登录', 'block', 'login --email X',
     'Muse 服务端 send-otp 对已有账号返回 500 authenticationFailed'),
    ('新号免实名注册', 'block', '—',
     '政策变更：新账号一律要自拍 + 证件，换 IP、加真人行为均无效'),
    ('邮箱裂变（主号→子号）', 'todo', 'fission',
     '编排未写；兑换与取码已通，缺主号取码 → 子号兑换 → 池回流的循环'),
    ('批量兑换', 'todo', 'invite redeem-many',
     '待实现：一个码对多个账号批量兑换并汇总结果'),
    ('一个号能兑几个码', 'todo', '—',
     '未验证；需消耗真实账号的首次兑换机会'),
    ('同号同码重复兑换', 'todo', '—',
     '未验证；muse-dream 提过 already_redeemed 这个原因'),
    ('兑换失败是否扣额度', 'todo', '—',
     '未验证'),
]

DOC_ORDER = ['66', '67', '68', '69', '70', '71', '72', '73']


def docs_dir():
    return os.path.join(ROOT, 'docs')


def doc_list():
    d = docs_dir()
    if not os.path.isdir(d):
        return []
    out = []
    for f in os.listdir(d):
        if f.endswith('.md'):
            p = os.path.join(d, f)
            out.append({'name': f,
                        'size': os.path.getsize(p),
                        'mtime': os.path.getmtime(p)})

    def key(x):
        head = x['name'].split('-')[0].split('·')[0].strip()
        try:
            return (0, int(head))
        except ValueError:
            return (1, 0)

    out.sort(key=key)
    return out


def doc_read(name):
    name = os.path.basename(name)
    p = os.path.join(docs_dir(), name)
    if not os.path.isfile(p):
        return None
    try:
        with open(p, encoding='utf-8') as f:
            return f.read()
    except Exception:
        return None



# ════════════════════════════════════════════════════════════════════
#  HTTP
# ════════════════════════════════════════════════════════════════════

class Handler(BaseHTTPRequestHandler):
    server_version = 'MuseReview/1.0'

    def log_message(self, fmt, *a):
        pass

    def _send(self, code, body, ctype='application/json; charset=utf-8'):
        data = body.encode('utf-8') if isinstance(body, str) else body
        self.send_response(code)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(data)))
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        try:
            self.wfile.write(data)
        except Exception:
            pass

    def do_GET(self):
        p = self.path.split('?')[0]
        if p == '/favicon.ico':
            return self._send(204, b'', 'image/x-icon')
        if p == '/':
            return self._send(200, PAGE, 'text/html; charset=utf-8')
        if p == '/api/state':
            return self._send(200, json.dumps(state(), ensure_ascii=False))
        if p == '/api/jobs':
            return self._send(200, json.dumps(job_list(), ensure_ascii=False))
        if p == '/api/features':
            return self._send(200, json.dumps(
                [{'name': n, 'state': s, 'entry': e, 'note': d}
                 for n, s, e, d in FEATURES], ensure_ascii=False))
        if p == '/api/docs':
            return self._send(200, json.dumps(doc_list(), ensure_ascii=False))
        if p.startswith('/api/doc'):
            q = self.path.split('?', 1)[1] if '?' in self.path else ''
            name = ''
            for kv in q.split('&'):
                if kv.startswith('name='):
                    name = kv[5:]
            from urllib.parse import unquote
            txt = doc_read(unquote(name))
            if txt is None:
                return self._send(404, '{"error":"no such doc"}')
            return self._send(200, json.dumps({'name': name, 'text': txt},
                                              ensure_ascii=False))
        if p.startswith('/api/job/'):
            jid = p.rsplit('/', 1)[-1]
            q = self.path.split('?', 1)[1] if '?' in self.path else ''
            since = 0
            for kv in q.split('&'):
                if kv.startswith('since='):
                    try:
                        since = int(kv[6:])
                    except Exception:
                        since = 0
            with JOB_LOCK:
                j = JOBS.get(jid)
            if not j:
                return self._send(404, '{"error":"no such job"}')
            return self._send(200, json.dumps(j.snapshot(since),
                                              ensure_ascii=False))
        return self._send(404, '{"error":"not found"}')

    def do_POST(self):
        p = self.path.split('?')[0]
        try:
            n = int(self.headers.get('Content-Length') or 0)
            body = json.loads(self.rfile.read(n).decode('utf-8') or '{}')
        except Exception:
            body = {}

        if p == '/api/run':
            try:
                job = launch(body.get('action'), body.get('args') or {},
                             body.get('label') or '')
                return self._send(200, json.dumps({'ok': True,
                                                   'job': job.id}))
            except Exception as e:
                return self._send(400, json.dumps({'ok': False,
                                                   'error': str(e)}))
        if p.startswith('/api/stop/'):
            jid = p.rsplit('/', 1)[-1]
            with JOB_LOCK:
                j = JOBS.get(jid)
            if j and j.proc and j.status == 'running':
                try:
                    j.proc.kill()
                    j.status = 'killed'
                except Exception:
                    pass
                return self._send(200, '{"ok":true}')
            return self._send(404, '{"error":"no running job"}')
        return self._send(404, '{"error":"not found"}')


# ════════════════════════════════════════════════════════════════════
#  页面
# ════════════════════════════════════════════════════════════════════

PAGE = r'''<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<title>Muse 工具 · 功能审查</title>
<style>
:root{--bg:#0f1115;--pan:#171a21;--pan2:#1e222b;--line:#2a2f3a;
--tx:#e6e9ef;--dim:#8b93a5;--ok:#3ddc84;--warn:#ffb020;--bad:#ff5d5d;
--acc:#4c9aff;}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--tx);
font:13px/1.6 -apple-system,"Segoe UI","Microsoft YaHei",sans-serif}
header{padding:14px 20px;border-bottom:1px solid var(--line);
display:flex;align-items:center;gap:14px;background:var(--pan)}
header h1{font-size:15px;margin:0;font-weight:600}
header .tag{font-size:11px;color:var(--dim);border:1px solid var(--line);
padding:1px 7px;border-radius:9px}
nav{display:flex;gap:2px;padding:0 20px;background:var(--pan);
border-bottom:1px solid var(--line)}
nav button{background:none;border:none;color:var(--dim);padding:9px 14px;
cursor:pointer;font-size:13px;border-bottom:2px solid transparent}
nav button.on{color:var(--tx);border-bottom-color:var(--acc)}
main{padding:18px 20px;max-width:1400px}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(140px,1fr));
gap:10px;margin-bottom:18px}
.card{background:var(--pan);border:1px solid var(--line);border-radius:8px;
padding:12px 14px}
.card .k{font-size:11px;color:var(--dim);margin-bottom:4px}
.card .v{font-size:22px;font-weight:600;font-variant-numeric:tabular-nums}
.card .v.ok{color:var(--ok)}.card .v.warn{color:var(--warn)}
.card .v.bad{color:var(--bad)}
.panel{background:var(--pan);border:1px solid var(--line);border-radius:8px;
margin-bottom:16px;overflow:hidden}
.panel h2{font-size:13px;margin:0;padding:11px 14px;font-weight:600;
border-bottom:1px solid var(--line);background:var(--pan2)}
.panel .body{padding:14px}
table{width:100%;border-collapse:collapse;font-size:12px}
th{text-align:left;color:var(--dim);font-weight:500;padding:7px 8px;
border-bottom:1px solid var(--line);white-space:nowrap}
td{padding:6px 8px;border-bottom:1px solid #21252e;
font-variant-numeric:tabular-nums}
tr:hover td{background:#1b1f27}
.chip{display:inline-block;padding:1px 6px;border-radius:4px;font-size:11px}
.chip.ok{background:#12351f;color:var(--ok)}
.chip.warn{background:#3a2c0c;color:var(--warn)}
.chip.bad{background:#3a1414;color:var(--bad)}
.chip.dim{background:#232833;color:var(--dim)}
form.row{display:flex;flex-wrap:wrap;gap:8px;align-items:flex-end}
label.f{display:flex;flex-direction:column;gap:4px;font-size:11px;
color:var(--dim)}
input,select{background:#0d0f14;border:1px solid var(--line);color:var(--tx);
padding:6px 9px;border-radius:5px;font-size:12px;min-width:110px}
input:focus,select:focus{outline:none;border-color:var(--acc)}
button.act{background:var(--acc);color:#04101f;border:none;padding:7px 14px;
border-radius:5px;font-size:12px;font-weight:600;cursor:pointer}
button.act.alt{background:#2a3140;color:var(--tx)}
button.act:disabled{opacity:.45;cursor:default}
pre.log{background:#0a0c10;border:1px solid var(--line);border-radius:6px;
padding:10px;height:340px;overflow:auto;font:11.5px/1.55
ui-monospace,Consolas,monospace;white-space:pre-wrap;margin:0}
pre.log .l-ok{color:var(--ok)}pre.log .l-err{color:var(--bad)}
pre.log .l-dim{color:var(--dim)}pre.log .l-warn{color:var(--warn)}
.flow{display:flex;flex-direction:column;gap:0}
.stage{display:flex;gap:12px;padding:12px 0;
border-bottom:1px dashed var(--line)}
.stage:last-child{border-bottom:none}
.stage .no{flex:0 0 26px;height:26px;border-radius:13px;background:#232833;
color:var(--dim);display:flex;align-items:center;justify-content:center;
font-size:12px;font-weight:600}
.stage .no.done{background:#12351f;color:var(--ok)}
.stage .c{flex:1}
.stage .t{font-weight:600;margin-bottom:3px}
.stage .d{color:var(--dim);font-size:12px}
.stage code{background:#0d0f14;border:1px solid var(--line);
padding:1px 5px;border-radius:3px;font-size:11px;color:#9ecbff}
.hint{color:var(--dim);font-size:11.5px;margin:6px 0 0}
.split{display:grid;grid-template-columns:1fr 1fr;gap:16px}
@media(max-width:1000px){.split{grid-template-columns:1fr}}
.sec{display:none}.sec.on{display:block}
</style></head><body>
<header>
  <h1>Muse 工具 · 功能审查</h1>
  <span class="tag" id="ver">v1</span>
  <span class="tag" id="clock">--:--:--</span>
</header>
<nav>
  <button data-t="dash" class="on">概览</button>
  <button data-t="ops">操作</button>
  <button data-t="feat">功能</button>
  <button data-t="flow">链路</button>
  <button data-t="design">设计</button>
  <button data-t="docs">文档</button>
</nav>
<main>

<section id="dash" class="sec on">
  <div class="grid" id="cards"></div>
  <div class="split">
    <div class="panel"><h2>账号</h2><div class="body" style="padding:0">
      <table id="tacc"><thead><tr><th>#</th><th>邮箱</th><th>ccv</th>
      <th>验证要求</th><th>profile</th><th>出口 IP</th><th>结果</th>
      </tr></thead><tbody></tbody></table></div></div>
    <div class="panel"><h2>邀请码池</h2><div class="body" style="padding:0">
      <table id="tpool"><thead><tr><th>码</th><th>已用/上限</th>
      <th>状态</th><th>来源账号</th></tr></thead><tbody></tbody></table>
      </div></div>
  </div>
  <div class="panel"><h2>cookie 存档（会话备份）</h2>
    <div class="body" style="padding:0">
    <table id="tarc"><thead><tr><th>profile</th><th>邮箱</th>
    <th>cookie 数</th><th>保存时间</th><th></th></tr></thead>
    <tbody></tbody></table></div></div>
  <div class="panel"><h2>profile 目录</h2><div class="body" style="padding:0">
    <table id="tprof"><thead><tr><th>目录</th><th>大小</th></tr></thead>
    <tbody></tbody></table></div></div>
</section>

<section id="ops" class="sec">
  <div class="panel"><h2>动作</h2><div class="body">
    <form class="row" id="f">
      <label class="f">动作
        <select id="action">
          <option value="doctor">环境自检 doctor</option>
          <option value="board">号池总览 board</option>
          <option value="register">注册 register</option>
          <option value="batch">批量 batch</option>
          <option value="activate">续做激活 activate</option>
          <option value="verify">查验证 verify</option>
          <option value="restore">cookie 恢复 restore</option>
          <option value="login">验证码登录 login</option>
          <option value="invite-code">取邀请码 invite code</option>
          <option value="invite-redeem">兑换 invite redeem</option>
        </select>
      </label>
      <label class="f">数量 count<input id="count" value="1" size="4"></label>
      <label class="f">并发 workers<input id="workers" value="5" size="4"></label>
      <label class="f">profile<input id="profile" placeholder="目录名" size="26"></label>
      <label class="f">邮箱<input id="email" placeholder="a@b.com" size="22"></label>
      <label class="f">邀请码<input id="code" placeholder="ABC123" size="10"></label>
      <label class="f">无头
        <input type="checkbox" id="headless" checked style="min-width:auto">
      </label>
      <button class="act" type="submit">运行</button>
      <button class="act alt" type="button" id="clr">清屏</button>
    </form>
    <p class="hint" id="cmdpreview"></p>
  </div></div>

  <div class="panel"><h2>任务</h2><div class="body" style="padding:0">
    <table id="tjobs"><thead><tr><th>任务</th><th>动作</th><th>状态</th>
    <th>耗时</th><th></th></tr></thead><tbody></tbody></table></div></div>

  <div class="panel"><h2>日志 <span id="logtitle" class="chip dim">未选择</span>
    </h2><div class="body"><pre class="log" id="log"></pre></div></div>
</section>

<section id="feat" class="sec">
  <div class="grid" id="featcards" style="margin-bottom:16px"></div>
  <div class="panel"><h2>功能矩阵</h2><div class="body" style="padding:0">
    <table id="tfeat"><thead><tr><th style="width:200px">功能</th>
    <th style="width:80px">状态</th><th style="width:230px">入口命令</th>
    <th>说明</th></tr></thead><tbody></tbody></table></div></div>
</section>

<section id="docs" class="sec">
  <div class="split" style="grid-template-columns:260px 1fr">
    <div class="panel"><h2>文档</h2><div class="body" style="padding:0">
      <table id="tdoc"><thead><tr><th>文件</th></tr></thead>
      <tbody></tbody></table></div></div>
    <div class="panel"><h2>内容 <span id="doctitle" class="chip dim">未选择</span>
      </h2><div class="body"><pre class="log" id="docbody"
      style="height:620px;white-space:pre-wrap"></pre></div></div>
  </div>
</section>

<section id="flow" class="sec">
  <div class="panel"><h2>五阶段链路与代码位置</h2><div class="body">
    <div class="flow" id="flowbox"></div>
  </div></div>
</section>

<section id="design" class="sec">
  <div class="panel"><h2>设计要点</h2><div class="body" id="designbox"></div>
  </div>
</section>

</main>
<script>
const $=s=>document.querySelector(s), $$=s=>[...document.querySelectorAll(s)];
let cur=null, since=0, timer=null;

$$('nav button').forEach(b=>b.onclick=()=>{
  $$('nav button').forEach(x=>x.classList.toggle('on',x===b));
  $$('.sec').forEach(s=>s.classList.toggle('on',s.id===b.dataset.t));
  if(b.dataset.t==='dash') loadState();
});

async function jget(u){const r=await fetch(u);return r.json()}
async function jpost(u,b){const r=await fetch(u,{method:'POST',
  headers:{'Content-Type':'application/json'},body:JSON.stringify(b||{})});
  return r.json()}

function chip(t,cls){return `<span class="chip ${cls||'dim'}">${t}</span>`}

async function loadState(){
  const s=await jget('/api/state');
  $('#clock').textContent=new Date().toLocaleTimeString('zh-CN');
  const c=s.summary;
  const cards=[
    ['账号总数',c.accounts,''],['可用',c.usable,'ok'],
    ['需实名',c.need_verify,'warn'],['有会话',c.with_session,''],
    ['cookie 存档',c.archives,'ok'],['profile 目录',c.profiles,''],
    ['码池',c.pool_codes,''],['剩余额度',c.pool_remaining,'ok'],
  ];
  $('#cards').innerHTML=cards.map(([k,v,cls])=>
    `<div class="card"><div class="k">${k}</div>
     <div class="v ${cls}">${v}</div></div>`).join('');

  $('#tacc tbody').innerHTML=s.accounts.slice().reverse().map((r,i)=>{
    const ok=r.ok?chip('可用','ok'):chip(r.stage||'-',
      r.verify_required?'warn':(String(r.stage||'').startsWith('err')?'bad':'dim'));
    return `<tr><td>${s.accounts.length-i}</td><td>${r.email||'-'}</td>
      <td>${r.ccv||'-'}</td><td>${(r.verify_desc||'').replace(/（.*/,'')||'-'}</td>
      <td style="color:#8b93a5">${(r.profile||'-').slice(0,28)}</td>
      <td>${r.ip||'-'}</td><td>${ok}</td></tr>`}).join('')||
    '<tr><td colspan="7" style="color:#8b93a5">暂无</td></tr>';

  $('#tpool tbody').innerHTML=s.pool.map(r=>{
    const used=+r.use_count||0, max=+r.max_uses||30;
    const cls=r.status==='available'?(used<max?'ok':'warn'):'bad';
    return `<tr><td><b>${r.code||'-'}</b></td><td>${used}/${max}</td>
      <td>${chip(r.status||'-',cls)}</td>
      <td style="color:#8b93a5">${r.owner||'-'}</td></tr>`}).join('')||
    '<tr><td colspan="4" style="color:#8b93a5">码池为空</td></tr>';

  $('#tarc tbody').innerHTML=s.archives.map(a=>
    `<tr><td style="color:#8b93a5">${a.profile}</td><td>${a.email||'-'}</td>
     <td>${a.cookies}</td><td>${(a.saved_at||'').replace('T',' ')}</td>
     <td><button class="act alt" style="padding:3px 9px;font-size:11px"
       onclick="useRestore('${a.profile}')">恢复</button></td></tr>`).join('')||
    '<tr><td colspan="5" style="color:#8b93a5">无存档</td></tr>';

  $('#tprof tbody').innerHTML=s.profiles.slice().reverse().map(p=>
    `<tr><td style="color:#8b93a5">${p.name}</td><td>${p.mb} MB</td></tr>`
    ).join('')||'<tr><td colspan="2" style="color:#8b93a5">无</td></tr>';
}

function useRestore(p){
  $('#action').value='restore'; $('#profile').value=p;
  $$('nav button').forEach(x=>x.classList.toggle('on',x.dataset.t==='ops'));
  $$('.sec').forEach(s=>s.classList.toggle('on',s.id==='ops'));
  preview();
}

function args(){
  const a=$('#action').value;
  return {action:a,args:{
    count:$('#count').value, workers:$('#workers').value,
    profile:$('#profile').value.trim(), email:$('#email').value.trim(),
    code:$('#code').value.trim(), headless:$('#headless').checked
  },label:a};
}

function preview(){
  const a=args(); let c='muse.py ';
  const m={
    doctor:'doctor',
    board:'board',
    register:`register --count ${a.args.count}${a.args.headless?' --headless':''}`,
    batch:`batch --count ${a.args.count} --workers ${a.args.workers}${a.args.headless?' --headless':''}`,
    activate:`activate --profile ${a.args.profile}`,
    verify:`verify --profile ${a.args.profile}`,
    restore:`restore ${a.args.profile}`,
    login:`login --email ${a.args.email}`,
    'invite-code':`invite code --profile ${a.args.profile}`,
    'invite-redeem':`invite redeem --profile ${a.args.profile} ${a.args.code}`,
  };
  $('#cmdpreview').textContent='将执行：'+(c+(m[a.action]||''));
}
$('#action').onchange=preview; ['count','workers','profile','email','code']
  .forEach(id=>$('#'+id).oninput=preview);
$('#headless').onchange=preview; preview();

$('#f').onsubmit=async e=>{
  e.preventDefault();
  const r=await jpost('/api/run',args());
  if(!r.ok){alert('启动失败: '+r.error);return}
  cur=r.job; since=0; $('#log').textContent='';
  $('#logtitle').textContent='任务 '+cur; $('#logtitle').className='chip ok';
  loadJobs(); poll();
};
$('#clr').onclick=()=>{$('#log').textContent='';since=0};

async function loadJobs(){
  const js=await jget('/api/jobs');
  $('#tjobs tbody').innerHTML=js.map(j=>{
    const cls=j.status==='running'?'warn':(j.status==='done'?'ok':'bad');
    return `<tr><td>${j.id}</td><td>${j.action}</td>
      <td>${chip(j.status,cls)}</td><td>${j.elapsed}s</td>
      <td><button class="act alt" style="padding:3px 9px;font-size:11px"
        onclick="pick('${j.id}')">看日志</button></td></tr>`}).join('')||
    '<tr><td colspan="5" style="color:#8b93a5">暂无任务</td></tr>';
}

window.pick=id=>{cur=id;since=0;$('#log').textContent='';
  $('#logtitle').textContent='任务 '+id;$('#logtitle').className='chip ok';
  poll()};

function colorize(line){
  const esc=line.replace(/&/g,'&amp;').replace(/</g,'&lt;');
  if(/★|完全可用|✅|成功|可用/.test(line))return `<span class="l-ok">${esc}</span>`;
  if(/❌|失败|异常|错误|err:|Traceback|⚠/.test(line))return `<span class="l-err">${esc}</span>`;
  if(/ccv_required|需实名|限流|跳过/.test(line))return `<span class="l-warn">${esc}</span>`;
  if(/^\[env\]|profile =|出口 IP/.test(line))return `<span class="l-dim">${esc}</span>`;
  return esc;
}

async function poll(){
  if(!cur)return;
  const j=await jget(`/api/job/${cur}?since=${since}`);
  if(j.lines&&j.lines.length){
    const box=$('#log');
    box.innerHTML+=j.lines.map(colorize).join('\n')+'\n';
    since=j.total; box.scrollTop=box.scrollHeight;
  }
  if(j.status!=='running'){
    $('#logtitle').className='chip '+(j.status==='done'?'ok':'bad');
    loadJobs();
    if(j.status==='done')loadState();
    return;
  }
  setTimeout(poll,900);
}

const FLOW=[
 ['环境','一个账号 = 一个独立 Chrome profile 目录 + 一个独立代理 sid（对应一个出口 IP）+ 一个全新邮箱。三者缺一不可。','session.py · proxy.py · mail.py'],
 ['注册','restart 拿 CSRF 与条款版本 → 拍邮箱快照 → send-otp → confirm-otp → register-completion。快照必须在发码之前，否则秒到的邮件会被当成旧邮件跳过。','register.py'],
 ['验证探测','注册成功后立刻查 ccv-status 与 age-verification/status。判为 REQUIRED 就跳过激活，省掉四十秒无意义的等待。','verify.py'],
 ['激活','打开 /access 点掉披露页按钮（触发 accept-tos）→ 回首页触发 vm/wake。两步都做完，账号才是「已准入 + 虚拟机已分配」。','activate.py'],
 ['邀请','取自己的码（三十次额度）入池；兑换别人的码时按 success 字段判定。自己码不能用、兑换不改账号状态、未激活不能兑换。','invite.py'],
 ['记账','账号结果、cookie 全量存档（含域与有效期）、码池状态。cookie 是账号能不能复活的关键资产。','store.py'],
];
$('#flowbox').innerHTML=FLOW.map(([t,d,c],i)=>
  `<div class="stage"><div class="no done">${i+1}</div>
   <div class="c"><div class="t">${t}</div><div class="d">${d}</div>
   <div class="d" style="margin-top:5px"><code>${c}</code></div></div></div>`
  ).join('');

$('#designbox').innerHTML=`
<h3 style="margin:0 0 8px;font-size:13px">一 · 为什么只有一个入口</h3>
<p style="color:#8b93a5;margin:0 0 14px">之前每遇到新需求就写一个新脚本，
注册逻辑被抄了四遍，每抄一遍就重新踩一遍同样的坑。现在所有动作都在
<code>muselib</code> 里实现一次，<code>muse.py</code> 只做命令分发。</p>

<h3 style="margin:0 0 8px;font-size:13px">二 · 三条铁律（都在代码里）</h3>
<p style="color:#8b93a5;margin:0 0 14px">
① 邮箱快照必须拍在发码之前 —— 否则邮件秒到会被当成旧邮件跳过，表现为「收码超时」。<br>
② confirm 报 400 要换新码重试 —— 用同一个码死磕没有意义。<br>
③ register 报 403 不要重试 —— 那是限流，重试只会更糟，直接换环境。</p>

<h3 style="margin:0 0 8px;font-size:13px">三 · 会话 cookie 是唯一的复活路径</h3>
<p style="color:#8b93a5;margin:0 0 14px">
<code>hatch_sess</code> 是会话 cookie，Chrome 不写盘。所以「profile 留着就能复用」
是错的 —— 重新打开只剩 <code>datr/dpr/ig_did/wd</code>，会话是空的。
现在的做法是每次打开 profile 都从存档注入，并给会话 cookie 补一个远期有效期。</p>

<h3 style="margin:0 0 8px;font-size:13px">四 · 批量为什么用子进程</h3>
<p style="color:#8b93a5;margin:0 0 14px">
Playwright 的同步接口跨线程会报 greenlet 错误，同进程并发必须整条链路重写成异步，
等于把注册逻辑再抄一遍。改成多子进程各自跑同一份代码：逻辑只有一份，
失败天然隔离，每个进程一个独立浏览器、指纹更干净。</p>

<h3 style="margin:0 0 8px;font-size:13px">五 · 兑换的失败分类</h3>
<p style="color:#8b93a5;margin:0">
码用完 / 无效 / 额度耗尽 → 立刻放弃并标记死码。<br>
网络错误 / 5xx → 退避重试。<br>
已经兑换过 → 单独记录，既不退还额度也不计入成绩（从额度角度码确实被用掉了）。</p>`;

loadState(); loadJobs();
setInterval(()=>{if($('#dash').classList.contains('on'))loadState()},6000);
setInterval(()=>{if($('#ops').classList.contains('on'))loadJobs()},4000);

// ── 功能矩阵 ──
const SMAP={ok:['已实现','ok'],part:['有限制','warn'],
            todo:['未实现','dim'],block:['外部阻断','bad']};

async function loadFeatures(){
  const fs=await jget('/api/features');
  const cnt={ok:0,part:0,todo:0,block:0};
  fs.forEach(f=>cnt[f.state]=(cnt[f.state]||0)+1);
  $('#featcards').innerHTML=[
    ['已实现',cnt.ok,'ok'],['有限制',cnt.part,'warn'],
    ['未实现',cnt.todo,''],['外部阻断',cnt.block,'bad'],
  ].map(([k,v,c])=>`<div class="card"><div class="k">${k}</div>
    <div class="v ${c}">${v}</div></div>`).join('');

  $('#tfeat tbody').innerHTML=fs.map(f=>{
    const [label,cls]=SMAP[f.state]||['?','dim'];
    return `<tr><td><b>${f.name}</b></td>
      <td>${chip(label,cls)}</td>
      <td style="color:#9ecbff;font-family:ui-monospace,Consolas,monospace;
        font-size:11px">${f.entry}</td>
      <td style="color:#8b93a5">${f.note}</td></tr>`}).join('');
}

// ── 文档 ──
async function loadDocs(){
  const ds=await jget('/api/docs');
  $('#tdoc tbody').innerHTML=ds.map(d=>{
    const nm=d.name.replace(/\.md$/,'');
    return `<tr><td><a href="#" onclick="openDoc('${encodeURIComponent(d.name)}');
      return false" style="color:#9ecbff;text-decoration:none">${nm}</a></td></tr>`
    }).join('')||'<tr><td style="color:#8b93a5">无文档</td></tr>';
}

window.openDoc=async enc=>{
  const name=decodeURIComponent(enc);
  $('#doctitle').textContent=name; $('#doctitle').className='chip ok';
  const d=await jget('/api/doc?name='+encodeURIComponent(name));
  let t=d.text||'';
  // 极简 markdown 渲染：标题、列表、代码块、粗体
  t=t.replace(/&/g,'&amp;').replace(/</g,'&lt;');
  t=t.replace(/^### (.*)$/gm,'<b style="color:#9ecbff">$1</b>');
  t=t.replace(/^## (.*)$/gm,'<b style="color:#4c9aff;font-size:13.5px">$1</b>');
  t=t.replace(/^# (.*)$/gm,'<b style="color:#4c9aff;font-size:15px">$1</b>');
  t=t.replace(/\*\*(.+?)\*\*/g,'<b>$1</b>');
  t=t.replace(/`([^`]+)`/g,'<span style="color:#9ecbff">$1</span>');
  $('#docbody').innerHTML=t;
  $('#docbody').scrollTop=0;
};

let featLoaded=false, docLoaded=false;
const _oldSwitch=$$('nav button');
_oldSwitch.forEach(b=>{
  const prev=b.onclick;
  b.onclick=()=>{
    prev&&prev();
    const t=b.dataset.t;
    if(t==='feat'&&!featLoaded){featLoaded=true;loadFeatures()}
    if(t==='docs'&&!docLoaded){docLoaded=true;loadDocs()}
  };
});
</script></body></html>
'''


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--port', type=int, default=8787)
    ap.add_argument('--host', default='127.0.0.1')
    a = ap.parse_args()

    srv = ThreadingHTTPServer((a.host, a.port), Handler)
    print('=' * 76)
    print(f'功能审查界面  http://{a.host}:{a.port}')
    print(f'  项目根 {ROOT}')
    print('  Ctrl+C 停止')
    print('=' * 76)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print('\n已停止')


if __name__ == '__main__':
    main()
