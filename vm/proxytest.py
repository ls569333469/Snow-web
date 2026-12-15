"""VM 端代理测试：判断 muse.ai 是否被默认屏蔽，以及能否经代理出去。

不采集系统指纹、不查询出口 IP。
代理地址通过环境变量 PXB64（base64）传入，避免明文出现在对话里。
"""
import base64
import os
import socket
import urllib.request

RAW = os.environ.get('PXB64', '')
px = ''
if RAW:
    try:
        px = base64.b64decode(RAW).decode()
    except Exception as e:
        print('PX_DECODE_ERR', type(e).__name__)

# ① 代理网关的 TCP 可达性
if px:
    host = px.split('@')[-1].split('/')[0]
    h, _, p = host.partition(':')
    try:
        s = socket.create_connection((h, int(p or 443)), timeout=10)
        s.close()
        print('TCP_OK', h, p or 443)
    except Exception as e:
        print('TCP_FAIL', h, p or 443, type(e).__name__)

# ② 直连 muse.ai
try:
    print('DIRECT', urllib.request.urlopen('https://muse.ai', timeout=20).status)
except Exception as e:
    print('DIRECT_FAIL', type(e).__name__, str(e)[:60])

# ③ 经代理访问 muse.ai
if px:
    op = urllib.request.build_opener(
        urllib.request.ProxyHandler({'http': px, 'https': px}))
    try:
        print('PROXY', op.open('https://muse.ai', timeout=30).status)
    except Exception as e:
        print('PROXY_FAIL', type(e).__name__, str(e)[:60])
else:
    print('PROXY_SKIP 没有传入代理')

print('PTDONE')
