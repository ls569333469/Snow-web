"""VM 端：检查几个站点的可达性，定位为什么 muse.ai 报 URLError。

只做 HTTP 可达性判断，不采集系统指纹、不查询出口 IP。
"""
import os
import urllib.request

TARGETS = [
    "https://example.com",
    "https://github.com",
    "https://www.google.com",
    "https://muse.ai",
]

for k in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY",
          "http_proxy", "https_proxy", "no_proxy"):
    v = os.environ.get(k)
    if v:
        print("ENV", k, "=", v[:70])

for url in TARGETS:
    try:
        r = urllib.request.urlopen(url, timeout=15)
        print("OK  ", url, r.status)
    except Exception as e:
        print("FAIL", url, type(e).__name__, str(e)[:70])

print("NETDONE")
