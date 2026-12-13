#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""公共启动逻辑：切到脚本自身目录、定位 Chrome。"""

from __future__ import annotations

import os
import pathlib
import shutil

BASE = pathlib.Path(__file__).resolve().parent
os.chdir(BASE)   # 无论从哪个目录启动，相对路径都以脚本所在目录为准

# 库文件与运行产物都在这里
SHOTS = BASE / "shots"


def chrome_path() -> str:
    """找本机 Chrome；可用环境变量 CHROME_PATH 指定。"""
    for c in (os.environ.get("CHROME_PATH"),
              r"C:\Program Files\Google\Chrome\Application\chrome.exe",
              r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
              shutil.which("chrome"), shutil.which("google-chrome")):
        if c and os.path.exists(c):
            return c
    return "chrome"
