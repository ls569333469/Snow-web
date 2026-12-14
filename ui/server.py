#!/usr/bin/env python3
"""Muse 自动注册流水线 · 本地控制台

一个目标，按开始，它自己跑到达标。

    ui/server.py         API 与静态分发
    ui/web/index.html    控制台外壳
    ui/web/app.css       设计系统
    ui/web/app.js        单页仪表盘

启动：python ui/server.py  →  http://127.0.0.1:8787
"""
import argparse
import json
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import unquote, urlparse

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WEB = os.path.join(ROOT, 'ui', 'web')
ART = os.path.join(ROOT, 'artifacts')
PROFILES = os.path.join(ART, 'profiles')
DOCS = os.path.join(ROOT, 'docs')
RESULT_FILE = os.path.join(ART, 'hk_accounts.json')
POOL_FILE = os.path.join(ROOT, 'invite_pool.json')

sys.path.insert(0, ROOT)
from muselib.flow import ENGINE, STATE_FILE      # noqa: E402


def read_json(p, d):
    try:
        with open(p, encoding='utf-8') as f:
            return json.load(f)
    except Exception:
        return d


def inventory():
    """库存：已有多少可用账号、多少存档、多少额度。"""
    rows = read_json(RESULT_FILE, [])
    rows = rows if isinstance(rows, list) else []
    pool = read_json(POOL_FILE, [])
    pool = pool if isinstance(pool, list) else []

    ok = [r for r in rows if r.get('ok')]
    arch = []
    if os.path.isdir(ART):
        for f in os.listdir(ART):
            if f.startswith('cookies_') and f.endswith('.json'):
                d = read_json(os.path.join(ART, f), {})
                arch.append({'profile': f[len('cookies_'):-len('.json')],
                             'email': d.get('email') or '',
                             'full': bool(d.get('cookies_full'))})
    cap = sum(int(r.get('max_uses') or 30) for r in pool
              if r.get('status') == 'available')
    used = sum(int(r.get('use_count') or 0) for r in pool)

    return {
        'usable': len(ok),
        'accounts': len(rows),
        'archives': len(arch),
        'codes': len(pool),
        'quota_left': max(0, cap - used),
        'usable_list': [{'email': r.get('email'), 'profile': r.get('profile'),
                         'ip': r.get('ip')} for r in ok][-60:],
        'archive_list': arch[-60:],
    }


class Handler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'

    def log_message(self, *a):
        pass

    def _out(self, code, body, ctype='application/json; charset=utf-8',
             cache='no-store'):
        if isinstance(body, str):
            body = body.encode('utf-8')
        self.send_response(code)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', cache)
        self.end_headers()
        try:
            self.wfile.write(body)
        except Exception:
            pass

    def _json(self, o, code=200):
        self._out(code, json.dumps(o, ensure_ascii=False))

    def do_GET(self):
        u = urlparse(self.path)
        p, q = u.path, dict(kv.split('=', 1) for kv in u.query.split('&')
                            if '=' in kv)

        if p == '/api/flow':
            try:
                since = int(q.get('since', 0))
            except ValueError:
                since = 0
            return self._json(ENGINE.snapshot(since))
        if p == '/api/inventory':
            return self._json(inventory())
        if p == '/api/docs':
            return self._json(doc_list())
        if p == '/api/doc':
            t = doc_read(q.get('name', ''))
            return (self._json({'name': q.get('name', ''), 'text': t})
                    if t is not None else self._json({'error': 'nf'}, 404))

        if p in ('/', '/index.html'):
            return self._file('index.html')
        if p.startswith('/static/'):
            return self._file(p[len('/static/'):])
        if p == '/favicon.ico':
            return self._out(204, b'', 'image/x-icon')
        return self._json({'error': 'nf'}, 404)

    def _file(self, rel):
        rel = rel.lstrip('/').replace('\\', '/')
        if '..' in rel:
            return self._json({'error': 'bad'}, 400)
        fp = os.path.join(WEB, rel)
        if not os.path.isfile(fp):
            return self._json({'error': 'nf'}, 404)
        mime = {'.html': 'text/html; charset=utf-8',
                '.css': 'text/css; charset=utf-8',
                '.js': 'application/javascript; charset=utf-8',
                '.svg': 'image/svg+xml'}.get(
            os.path.splitext(fp)[1], 'application/octet-stream')
        try:
            data = open(fp, 'rb').read()
        except Exception:
            return self._json({'error': 'read'}, 500)
        self._out(200, data, mime, cache='no-cache')

    def do_POST(self):
        p = urlparse(self.path).path
        try:
            n = int(self.headers.get('Content-Length') or 0)
            body = json.loads(self.rfile.read(n).decode('utf-8') or '{}')
        except Exception:
            body = {}

        if p == '/api/flow/start':
            try:
                obj = (body.get('objective') or 'register').strip()
                target = int(body.get('target') or 1)
                workers = int(body.get('workers') or 5)
                opts = body.get('options') or {}
                if obj == 'invite' and not opts.get('profiles'):
                    inv = inventory()
                    opts['profiles'] = [a['profile']
                                        for a in inv['archive_list']]
                ENGINE.start(obj, target, workers, opts)
                return self._json({'ok': True})
            except Exception as e:
                return self._json({'ok': False, 'error': str(e)}, 400)

        if p == '/api/flow/pause':
            return self._json({'ok': ENGINE.pause()})
        if p == '/api/flow/resume':
            return self._json({'ok': ENGINE.resume()})
        if p == '/api/flow/stop':
            return self._json({'ok': ENGINE.stop()})
        if p == '/api/flow/reset':
            if ENGINE.status in ('running', 'paused'):
                return self._json({'ok': False, 'error': '先停掉'}, 400)
            ENGINE.reset()
            return self._json({'ok': True})
        return self._json({'error': 'nf'}, 404)


def doc_list():
    if not os.path.isdir(DOCS):
        return []
    out = []
    for f in os.listdir(DOCS):
        if f.endswith('.md'):
            out.append({'name': f})

    def key(x):
        h = x['name'].split('-')[0].strip()
        try:
            return (0, int(h), x['name'])
        except ValueError:
            return (1, 0, x['name'])

    return sorted(out, key=key)


def doc_read(name):
    p = os.path.join(DOCS, os.path.basename(unquote(name)))
    if not os.path.isfile(p):
        return None
    try:
        return open(p, encoding='utf-8').read()
    except Exception:
        return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--port', type=int, default=8787)
    ap.add_argument('--host', default='127.0.0.1')
    a = ap.parse_args()
    srv = ThreadingHTTPServer((a.host, a.port), Handler)
    srv.daemon_threads = True
    print('=' * 66)
    print('  Muse 自动注册流水线   http://%s:%d' % (a.host, a.port))
    print('  Ctrl+C 停止')
    print('=' * 66)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        ENGINE.stop()
        print('\n已停止')


if __name__ == '__main__':
    main()
