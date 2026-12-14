"""代理：包装 web/region_batch_har。

Shifter 住宅代理的语义：
    带 sid + ttl  → 粘性 IP（同一 sid 全程不变）
    不带 sid      → 每次连接换 IP

一个账号必须一个 sid，才能保证全程一个出口 IP。
"""
from .config import log

from region_batch_har import (  # noqa: E402
    proxy_for, new_sid, pw_proxy, ip_via,
)

def ip_check(proxy_url, timeout=25):
    """查代理出口 IP。用 requests（本机 curl_cffi 的 SSL 已损坏）。"""
    import requests
    import urllib3
    urllib3.disable_warnings()
    px = {'http': proxy_url, 'https': proxy_url}
    sources = [
        ('https://api.ipify.org?format=json', 'ip'),
        ('https://api64.ipify.org?format=json', 'ip'),
        ('https://ipinfo.io/json', 'ip'),
    ]
    for url, key in sources:
        try:
            r = requests.get(url, proxies=px, timeout=timeout, verify=False)
            if r.status_code != 200:
                continue
            ip = (r.json() or {}).get(key) or ''
            if ip:
                return str(ip)
        except Exception:
            continue
    return '?'


__all__ = ['proxy_for', 'new_sid', 'pw_proxy', 'ip_via', 'ip_check',
           'new_proxy']


def new_proxy(region='hk', ttl=2400):
    """要一个新代理（新 sid = 新出口 IP），返回 (proxy_url, sid, ip)。"""
    sid = new_sid()
    proxy = proxy_for(region, sid=sid, ttl=ttl)
    return proxy, sid, ip_check(proxy)
