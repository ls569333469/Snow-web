#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
run_hk.py — 香港专用入口（代码走 muse_register.py）

    python run_hk.py                 # 1 个香港窗口
    python run_hk.py --times 3       # 3 轮，串行（每轮跑完关窗口并删 profile）
    python run_hk.py --times 3 --par # 3 轮并行
    python run_hk.py --times 5 --par --code ABC123   # 5 并发给指定邀请码注册子号
    python run_hk.py --keep          # 跑完保留窗口和 profile
    python run_hk.py --fission       # 30 次裂变流水线（一直循环，等价于 run_fission.py）

产出：accounts_hk.json / waitlist_hk.json，日志 shots/hk_<n>.log
默认：每轮结束 → 关闭窗口 → 删除该 profile（省免费额度）
"""

from __future__ import annotations
from common import chrome_path as _chrome_path  # noqa: E402


import os

import sys

import run_new as core

COUNTRY = "hk"
SCRIPT = "muse_register.py"


def main() -> int:
    if "--fission" in sys.argv:
        import run_fission
        return run_fission.main()
    times = 1
    keep = "--keep" in sys.argv
    par = "--par" in sys.argv
    if "--times" in sys.argv:
        times = int(sys.argv[sys.argv.index("--times") + 1])
    extra: list[str] = []
    code = ""
    for flag in ("--code", "--redeem-code"):
        if flag in sys.argv:
            idx = sys.argv.index(flag)
            if idx + 1 >= len(sys.argv):
                raise SystemExit(f"参数 {flag} 缺少邀请码")
            code = sys.argv[idx + 1].strip().upper()
            break
    if code:
        extra += ["--redeem-code", code]
    elif "--invite" in sys.argv:
        extra += ["--invite"]
    print(f"[run_hk] 国家={COUNTRY} 代码={SCRIPT} 轮次={times} 模式={'并行' if par else '串行'} "
          f"附加={extra or '无'} 跑完{'保留' if keep else '关窗并删profile'}", flush=True)

    core.cleanup_all()   # 开跑前清空旧 profile，避免撞额度

    if par:
        return core.run_parallel(times, keep, [COUNTRY], SCRIPT, extra=extra)

    ok = 0
    for i in range(times):
        print(f"===== 香港 第 {i+1}/{times} 轮 =====", flush=True)
        if core.run_parallel(1, keep, [COUNTRY], SCRIPT, extra=extra) == 0:
            ok += 1
    print(f"[run_hk] 完成，可用 {ok}/{times}", flush=True)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())