"""本地中继代理：绕过 CONNECT 域名封锁。

问题：Chrome/requests 走 HTTPS 代理时会先发明文
        CONNECT muse.ai:443
      墙在握手阶段看到域名就直接 RST，隧道建不起来。

解法：
      让 Chrome 连本地中继（localhost，没有墙）
      中继把域名换成 IP 再向 Shifter 发 CONNECT
        CONNECT 57.144.44.141:443
      内层 TLS 的 SNI 仍是 muse.ai，在隧道里加密，墙看不到
      Meta 服务器因此正常返回

用法：
    python local_relay.py                    # 默认 127.0.0.1:8081
    python local_relay.py --port 8081 --upstream-check

Chrome 里把代理填成 http://127.0.0.1:8081 即可（不需要认证）。

为什么不用 hosts 文件：
    HTTP 代理模式下 Chrome 不看 hosts，直接发 CONNECT 域名。必须在中继层改写。
"""
import argparse
import select
import socket
import sys
import threading
import time

sys.stdout.reconfigure(encoding='utf-8', errors='replace')

BUFSIZE = 65536
TIMEOUT = 30


def log(m):
    print(f'[{time.strftime("%H:%M:%S")}] {m}', flush=True)


# ════════════════════════════════════════════════════════════════════
#  IP 映射（域名 → IP）
# ════════════════════════════════════════════════════════════════════

class IPMap:
    """域名到 IP 的映射，带 TTL 缓存。未命中的域名走系统解析。"""

    DEFAULT = {
        'muse.ai': ['57.144.44.141'],
        'auth.muse.ai': ['57.144.44.141'],
        'platform.muse.ai': ['57.144.44.141'],
    }

    def __init__(self, ttl=600):
        self.ttl = ttl
        self._cache = {k: (list(v), time.time()) for k, v in
                       self.DEFAULT.items()}

    # 只改写这些域名，其它一律透传原域名（本机 DNS 被污染，不能乱解析）
    WHITELIST = ('muse.ai',)

    def resolve(self, host):
        """返回要用的 IP；不在白名单或解析失败返回 None（保持原域名）。"""
        if not any(host == w or host.endswith('.' + w)
                   for w in self.WHITELIST):
            return None
        now = time.time()
        hit = self._cache.get(host)
        if hit and now - hit[1] < self.ttl:
            return hit[0][0]
        try:
            ips = sorted({a[4][0] for a in socket.getaddrinfo(
                host, 443, socket.AF_INET)})
            if ips:
                self._cache[host] = (ips, now)
                return ips[0]
        except Exception:
            pass
        return None


IPMAP = IPMap()


# ════════════════════════════════════════════════════════════════════
#  上游代理
# ════════════════════════════════════════════════════════════════════

class Upstream:
    """Shifter 上游代理（带认证）。"""

    def __init__(self, url):
        from urllib.parse import urlparse, unquote
        u = urlparse(url)
        self.host = u.hostname
        self.port = u.port or 443
        self.user = unquote(u.username or '')
        self.pwd = unquote(u.password or '')
        import base64
        token = base64.b64encode(f'{self.user}:{self.pwd}'.encode()).decode()
        self.auth = f'Proxy-Authorization: Basic {token}\r\n'

    def connect(self, host, port):
        """向上游建 CONNECT 隧道，成功返回 socket。"""
        s = socket.create_connection((self.host, self.port), timeout=TIMEOUT)
        req = (f'CONNECT {host}:{port} HTTP/1.1\r\n'
               f'Host: {host}:{port}\r\n'
               f'{self.auth}'
               f'Proxy-Connection: keep-alive\r\n\r\n')
        s.sendall(req.encode())
        # 读响应头
        buf = b''
        while b'\r\n\r\n' not in buf:
            chunk = s.recv(4096)
            if not chunk:
                s.close()
                return None, 'no-response'
            buf += chunk
            if len(buf) > 16384:
                break
        head = buf.split(b'\r\n\r\n')[0].decode('latin-1', 'replace')
        first = head.split('\r\n')[0]
        if ' 200' not in first:
            s.close()
            return None, first[:80]
        return s, head


# ════════════════════════════════════════════════════════════════════
#  连接处理
# ════════════════════════════════════════════════════════════════════

def pipe(a, b, label):
    """双向转发直到任一端关闭。"""
    total = [0, 0]
    socks = [a, b]
    try:
        while True:
            r, _, x = select.select(socks, [], socks, TIMEOUT)
            if x:
                break
            if not r:
                break
            for s in r:
                try:
                    data = s.recv(BUFSIZE)
                except Exception:
                    return
                if not data:
                    side = 'up' if s is a else 'down'
                    log(f'{label}  {side} closed '
                        f'(sent={total[0]} recv={total[1]})')
                    return
                total[0 if s is a else 1] += len(data)
                other = b if s is a else a
                try:
                    other.sendall(data)
                except Exception as e:
                    log(f'{label}  转发失败 {type(e).__name__} '
                        f'(上{total[0]} 下{total[1]})')
                    return
    finally:
        for s in (a, b):
            try:
                s.close()
            except Exception:
                pass


def handle(client, addr, upstream, verbose=True):
    tag = f'{addr[0]}:{addr[1]}'
    try:
        # 读请求头
        buf = b''
        while b'\r\n\r\n' not in buf:
            chunk = client.recv(8192)
            if not chunk:
                client.close()
                return
            buf += chunk
            if len(buf) > 32768:
                break
        head_raw, _, rest = buf.partition(b'\r\n\r\n')
        head = head_raw.decode('latin-1', 'replace')
        lines = head.split('\r\n')
        if not lines:
            client.close()
            return
        method, target, ver = (lines[0].split(' ') + ['', '', ''])[:3]

        if method.upper() != 'CONNECT':
            # 非 CONNECT（明文 HTTP），简单回绝，本工具只服务 HTTPS
            client.sendall(b'HTTP/1.1 405 Only CONNECT Supported\r\n\r\n')
            client.close()
            return

        host, _, port_s = target.partition(':')
        port = int(port_s or 443)

        ip = IPMAP.resolve(host)
        dst = ip or host
        if verbose:
            log(f'{tag}  CONNECT {host}:{port}  →  {dst}')

        up, info = upstream.connect(dst, port)
        if not up:
            log(f'{tag}  ✗ 上游失败: {info}')
            client.sendall(b'HTTP/1.1 502 Bad Gateway\r\n\r\n')
            client.close()
            return

        if verbose:
            log(f'{tag}  ✓ 隧道建立 {host} → {dst}')
        client.sendall(b'HTTP/1.1 200 Connection Established\r\n\r\n')
        if rest:
            up.sendall(rest)
        pipe(client, up, tag)
    except Exception as e:
        log(f'{tag}  异常 {type(e).__name__}: {str(e)[:60]}')
        try:
            client.close()
        except Exception:
            pass


def serve(port, upstream_url, verbose=True):
    up = Upstream(upstream_url)
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(('127.0.0.1', port))
    srv.listen(512)
    log(f'本地中继启动  127.0.0.1:{port}  →  上游 {up.host}:{up.port}')
    log('Chrome 代理填 http://127.0.0.1:%d（无需认证）' % port)
    while True:
        try:
            c, a = srv.accept()
            threading.Thread(target=handle, args=(c, a, up, verbose),
                             daemon=True).start()
        except KeyboardInterrupt:
            break
        except Exception as e:
            log(f'accept 异常 {type(e).__name__}')


def self_test(port, host):
    """中继自检：通过本地中继访问目标。"""
    import requests
    import urllib3
    urllib3.disable_warnings()
    px = {'http': f'http://127.0.0.1:{port}',
          'https': f'http://127.0.0.1:{port}'}
    for url in (f'https://{host}/', 'https://ipinfo.io/json'):
        try:
            t0 = time.time()
            r = requests.get(url, proxies=px, timeout=30, verify=False,
                             headers={'User-Agent': 'Mozilla/5.0'})
            log(f'  自检 [{r.status_code}] {url}  {len(r.content)} 字节  '
                f'{round(time.time() - t0, 1)}s')
        except Exception as e:
            log(f'  自检 [ERR] {url}  {type(e).__name__}: {str(e)[:50]}')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--port', type=int, default=8081)
    ap.add_argument('--upstream', default=None,
                    help='Shifter 代理 URL，默认从 .env 的 PROXY 读')
    ap.add_argument('--self-test', action='store_true')
    ap.add_argument('--quiet', action='store_true')
    args = ap.parse_args()

    up = args.upstream
    if not up:
        import os
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        envp = os.path.join(root, '.env')
        if os.path.exists(envp):
            for line in open(envp, encoding='utf-8'):
                line = line.strip()
                if line.startswith('PROXY='):
                    up = line.split('=', 1)[1].strip().strip('"\'')
                    break
    if not up:
        log('没有上游代理，请用 --upstream 指定')
        return

    if args.self_test:
        threading.Thread(target=serve,
                         args=(args.port, up, not args.quiet),
                         daemon=True).start()
        time.sleep(1.5)
        log('--- 自检 ---')
        self_test(args.port, 'muse.ai')
        return

    serve(args.port, up, not args.quiet)


if __name__ == '__main__':
    main()
