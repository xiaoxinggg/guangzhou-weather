"""和风天气配置"""

import os
import logging

QWEATHER_KEY = os.getenv("QWEATHER_KEY", "")
QWEATHER_HOST = os.getenv("QWEATHER_HOST", "")
QWEATHER_BASE = f"https://{QWEATHER_HOST}/v7" if QWEATHER_HOST else ""

if not QWEATHER_KEY or not QWEATHER_HOST:
    logging.warning("QWEATHER_KEY 或 QWEATHER_HOST 未设置，API 调用将失败")

# 广州 11 区 → 和风天气 LocationID
DISTRICT_IDS = {
    "越秀区": "101280104",
    "荔湾区": "101280103",
    "海珠区": "101280105",
    "天河区": "101280106",
    "白云区": "101280102",
    "黄埔区": "101280107",
    "番禺区": "101280108",
    "花都区": "101280109",
    "南沙区": "101280110",
    "从化区": "101280112",
    "增城区": "101280111",
}

DISTRICTS = list(DISTRICT_IDS.keys())

# SQLite 数据库路径
_DB_DIR = os.path.join(os.path.dirname(__file__), "..", "data")
os.makedirs(_DB_DIR, exist_ok=True)
DB_PATH = os.path.join(_DB_DIR, "weather.db")

# 同步间隔（分钟）
SYNC_INTERVAL_MINUTES = 30
