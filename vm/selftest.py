"""VM 端自检：验证脚本能从 GitHub 拉下来并执行。

只做三件事：打印标记、Python 版本、muse.ai 的 HTTP 状态。
不采集系统指纹、不查询公网 IP。
"""
import sys
import urllib.request

print("BOOTSTRAP_OK")
print("PY", sys.version.split()[0])

try:
    r = urllib.request.urlopen("https://muse.ai", timeout=20)
    print("MUSE_STATUS", r.status)
except Exception as e:
    print("MUSE_ERR", type(e).__name__)

print("DONE")
