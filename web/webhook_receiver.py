"""mail.td Webhook 接收端：校验 HMAC-SHA256 签名，落地新邮件，供 OTP 快速取码。

签名：请求头 X-Webhook-Signature = hex(HMAC-SHA256(secret, raw_body))
      也兼容 sha256=<hex> 前缀写法。

落地：
  webhook_inbox.jsonl   每条新邮件一行（含 address / subject / text）
  webhook_secret.txt    签名密钥（可从文件热加载，无需重启）

用法：
  python webhook_receiver.py [port] [secret]
"""
import hashlib
import hmac
import json
import os
import re
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.stdout.reconfigure(encoding='utf-8', errors='replace')

HERE = os.path.dirname(os.path.abspath(__file__))
INBOX = os.path.join(HERE, 'webhook_inbox.jsonl')
SECRET_FILE = os.path.join(HERE, 'webhook_secret.txt')
RAW_DIR = os.path.join(HERE, 'webhook_raw')
os.makedirs(RAW_DIR, exist_ok=True)

_PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 8080
_CLI_SECRET = sys.argv[2] if len(sys.argv) > 2 else ''
_lock = threading.Lock()


def current_secret():
    """从文件或命令行读取密钥（文件优先，支持热更新）。自动剥离 BOM 与空白。"""
    if os.path.exists(SECRET_FILE):
        try:
            with open(SECRET_FILE, 'rb') as f:
                raw = f.read()
            if raw.startswith(b'\xef\xbb\xbf'):
                raw = raw[3:]
            s = raw.decode('utf-8', 'replace').strip()
            if s:
                return s
        except Exception:
            pass
    return _CLI_SECRET


def verify(raw: bytes, sig_header: str, ts_header: str = '') -> bool:
    """按官方规则校验：HMAC-SHA256(secret, timestamp + "." + raw_body)。

    官方头：
      X-Webhook-Timestamp: 1785740000
      X-Webhook-Signature: sha256=<hex>
    """
    secret = current_secret()
    if not secret:
        print('  ⚠️ 未配置 webhook secret，跳过校验', flush=True)
        return True
    if not sig_header:
        return False
    provided = sig_header.strip()
    if provided.lower().startswith('sha256='):
        provided = provided.split('=', 1)[1]

    # 官方算法：timestamp + "." + raw_body
    if ts_header:
        signed = ts_header.strip().encode() + b'.' + (raw or b'')
        expected = hmac.new(secret.encode(), signed, hashlib.sha256).hexdigest()
        if hmac.compare_digest(provided.lower(), expected.lower()):
            return True

    # 兼容：仅对 body 签名
    expected2 = hmac.new(secret.encode(), raw or b'', hashlib.sha256).hexdigest()
    return hmac.compare_digest(provided.lower(), expected2.lower())


def extract_code(text: str):
    if not text:
        return None
    for pat in (r'[Uu]se code\s+(\d{6})', r'[Cc]onfirmation code\s*(\d{6})',
                r'\b(\d{6})\b'):
        m = re.search(pat, text)
        if m:
            return m.group(1)
    return None


class Handler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'

    def log_message(self, fmt, *args):
        pass

    def _send(self, code, body=b'ok'):
        self.send_response(code)
        self.send_header('Content-Type', 'text/plain')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path.startswith('/health'):
            self._send(200, b'healthy')
            return
        if self.path.startswith('/inbox'):
            # 供脚本查询：?address=xxx 或最新一条
            try:
                items = []
                if os.path.exists(INBOX):
                    for line in open(INBOX, encoding='utf-8'):
                        line = line.strip()
                        if line:
                            items.append(json.loads(line))
                body = json.dumps({'items': items[-50:]}, ensure_ascii=False).encode()
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            except Exception as e:
                self._send(500, str(e).encode())
            return
        self._send(404, b'not found')

    def do_POST(self):
        ts = time.strftime('%Y-%m-%dT%H:%M:%S')
        try:
            length = int(self.headers.get('Content-Length') or 0)
            raw = self.rfile.read(length) if length else b''
            sig = self.headers.get('X-Webhook-Signature') or ''
            ok = verify(raw, sig, self.headers.get('X-Webhook-Timestamp') or '')
            print(f'[{ts}] POST {self.path} len={length} sig_ok={ok}', flush=True)

            # 原始报文 + 全部请求头留档（便于反推签名算法）
            try:
                fn = os.path.join(RAW_DIR, f'{int(time.time()*1000)}.json')
                open(fn, 'wb').write(raw if raw else b'{}')
                hdrs = {k: v for k, v in self.headers.items()}
                open(fn + '.headers.json', 'w', encoding='utf-8').write(
                    json.dumps(hdrs, ensure_ascii=False, indent=1))
            except Exception:
                pass

            if not ok:
                self._send(401, b'invalid signature')
                return

            try:
                payload = json.loads(raw.decode('utf-8')) if raw else {}
            except Exception:
                payload = {'_raw': raw.decode('utf-8', 'replace')}

            # 兼容多种字段命名
            def pick(*keys):
                for k in keys:
                    v = payload.get(k)
                    if v:
                        return v
                return ''

            address = pick('address', 'to', 'recipient', 'email')
            subject = pick('subject', 'title')
            text = pick('text_body', 'text', 'body', 'html_body', 'html', 'content')
            code = extract_code(f'{subject}\n{text}')

            rec = {'received_at': ts, 'address': address, 'subject': subject,
                   'text': str(text)[:4000], 'code': code, 'payload': payload}
            with _lock:
                with open(INBOX, 'a', encoding='utf-8') as f:
                    f.write(json.dumps(rec, ensure_ascii=False) + '\n')
            if code:
                print(f'          ✉ {address}  验证码={code}', flush=True)
            else:
                print(f'          ✉ {address}  {subject[:50]}', flush=True)
            self._send(200)
        except Exception as e:
            print(f'[{ts}] 处理异常: {type(e).__name__}: {e}', flush=True)
            self._send(500, b'error')


if __name__ == '__main__':
    print(f'webhook 接收端启动: http://0.0.0.0:{_PORT}', flush=True)
    print(f'  健康检查: /health', flush=True)
    print(f'  收件查询: /inbox', flush=True)
    print(f'  密钥文件: {SECRET_FILE}（存在则热加载）', flush=True)
    print(f'  落盘: {INBOX}', flush=True)
    ThreadingHTTPServer(('0.0.0.0', _PORT), Handler).serve_forever()
