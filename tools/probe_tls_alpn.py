"""定位：Chrome 走代理访问 muse.ai 被重置，是 ALPN 还是 TLS 版本导致的。

通过 HTTP 代理建立 CONNECT 隧道后，用不同 ALPN / TLS 版本做握手，
看哪一个会被重置。curl 和 requests 都只声明 http/1.1，Chrome 声明 h2。
"""
import base64
import os
import socket
import ssl
import sys

sys.stdout.reconfigure(encoding='utf-8', errors='replace')
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from urllib.parse import urlparse, unquote
from muselib.proxy import proxy_for, new_sid

px = proxy_for('hk', sid=new_sid(), ttl=1200)
u = urlparse(px)
UP_HOST, UP_PORT = u.hostname, u.port or 443
AUTH = base64.b64encode(
    f'{unquote(u.username or "")}:{unquote(u.password or "")}'.encode()
).decode()

TARGET = 'muse.ai'


def tunnel(host, port=443):
    """通过上游代理建 CONNECT 隧道，返回 socket。"""
    s = socket.create_connection((UP_HOST, UP_PORT), timeout=25)
    req = (f'CONNECT {host}:{port} HTTP/1.1\r\nHost: {host}:{port}\r\n'
           f'Proxy-Authorization: Basic {AUTH}\r\n\r\n')
    s.sendall(req.encode())
    buf = b''
    while b'\r\n\r\n' not in buf:
        c = s.recv(4096)
        if not c:
            s.close()
            return None, 'tunnel-closed'
        buf += c
    first = buf.split(b'\r\n')[0].decode('latin-1')
    if ' 200' not in first:
        s.close()
        return None, first[:60]
    return s, 'ok'


def try_tls(alpn, min_ver, max_ver, label):
    raw, info = tunnel(TARGET)
    if not raw:
        print(f'  {label:<34} ❌ 隧道失败: {info}')
        return False
    try:
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        try:
            ctx.minimum_version = min_ver
            ctx.maximum_version = max_ver
        except Exception:
            pass
        if alpn:
            ctx.set_alpn_protocols(alpn)
        ss = ctx.wrap_socket(raw, server_hostname=TARGET)
        ver = ss.version()
        neg = ss.selected_alpn_protocol()
        # 发一个最小 HTTP 请求验证
        req = (f'GET / HTTP/1.1\r\nHost: {TARGET}\r\n'
               f'Connection: close\r\nUser-Agent: probe\r\n\r\n')
        ss.sendall(req.encode())
        data = ss.recv(200)
        first = data.split(b'\r\n')[0].decode('latin-1', 'replace')
        ss.close()
        print(f'  {label:<34} ✅ {ver} alpn={neg} → {first[:40]}')
        return True
    except Exception as e:
        print(f'  {label:<34} ❌ {type(e).__name__}: {str(e)[:60]}')
        try:
            raw.close()
        except Exception:
            pass
        return False


print('=' * 88)
print(f'muse.ai TLS 握手测试   上游={UP_HOST}')
print('=' * 88)

TLSv1_2 = ssl.TLSVersion.TLSv1_2
TLSv1_3 = ssl.TLSVersion.TLSv1_3

try_tls(['http/1.1'], TLSv1_2, TLSv1_2, 'TLS1.2 + ALPN http/1.1')
try_tls(['h2', 'http/1.1'], TLSv1_2, TLSv1_2, 'TLS1.2 + ALPN h2,http/1.1')
try_tls(['http/1.1'], TLSv1_3, TLSv1_3, 'TLS1.3 + ALPN http/1.1')
try_tls(['h2', 'http/1.1'], TLSv1_3, TLSv1_3, 'TLS1.3 + ALPN h2,http/1.1')
try_tls(None, TLSv1_2, TLSv1_3, 'TLS1.2-1.3 无 ALPN')

print('\n  判定：若只有带 h2 的组合失败，说明 ALPN h2 触发重置')
