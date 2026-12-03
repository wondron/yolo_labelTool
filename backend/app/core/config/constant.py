"""项目常量：项目定下来后基本不变的值。

随机器变化的（默认保存位置、上限、抽帧默认值）在 config/param/config.yaml，见 app.core.config.settings。
"""

from __future__ import annotations

from pathlib import Path


SERVICE_NAME = "yolo26-annotation"
VERSION = "0.1.0"

# backend/ 目录：配置里的相对路径都从这里算，与启动时所在的目录无关
BACKEND_DIR = Path(__file__).resolve().parents[3]
DEFAULT_YAML_PATH = BACKEND_DIR / "config" / "param" / "config.yaml"
OUTPUT_DIR = BACKEND_DIR / "output"

# 没有登录鉴权，所以只监听本机。要开放给局域网时改成 0.0.0.0，并自行限制谁能访问
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8330

# 前端开发服务器的地址（frontend/vite.config.ts）。默认走同源代理，用不到跨域；
# 只有设置了 VITE_API_BASE_URL 让浏览器直连后端时才需要
CORS_ORIGINS = ("http://localhost:5174", "http://127.0.0.1:5174")

# 抽帧间隔的允许范围（秒）：配置和接口共用
INTERVAL_MIN_SECONDS = 0.01
INTERVAL_MAX_SECONDS = 3600.0

# 自动标注的置信度阈值的允许范围：配置和接口共用
CONFIDENCE_MIN = 0.01
CONFIDENCE_MAX = 0.99

# 列表缩略图的长边（像素）和 JPEG 质量
THUMB_LONG_SIDE = 320
THUMB_JPEG_QUALITY = 80
