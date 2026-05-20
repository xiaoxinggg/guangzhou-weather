"""数据库模型与操作 — 基于 aiosqlite 异步 SQLite"""

import aiosqlite
from config import DB_PATH

INIT_SQL = """
CREATE TABLE IF NOT EXISTS actual_rainfall (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    district TEXT NOT NULL,
    hour TEXT NOT NULL,
    precipitation REAL NOT NULL,
    fetched_at TEXT NOT NULL,
    UNIQUE(district, hour)
);

CREATE TABLE IF NOT EXISTS forecast_rainfall (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    district TEXT NOT NULL,
    target_hour TEXT NOT NULL,
    precipitation REAL NOT NULL,
    forecast_issued_at TEXT NOT NULL,
    UNIQUE(district, target_hour, forecast_issued_at)
);

CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT
);
"""


async def get_db() -> aiosqlite.Connection:
    db = await aiosqlite.connect(DB_PATH)
    db.row_factory = aiosqlite.Row
    await db.executescript(INIT_SQL)
    await db.commit()
    return db


async def query_actual(
    db: aiosqlite.Connection, start: str, end: str, districts: list[str]
) -> list[dict]:
    """查询实际降雨数据"""
    placeholders = ",".join("?" for _ in districts)
    cursor = await db.execute(
        f"SELECT district, hour, precipitation FROM actual_rainfall "
        f"WHERE hour >= ? AND hour <= ? AND district IN ({placeholders}) "
        f"ORDER BY district, hour",
        [start, end] + districts,
    )
    rows = await cursor.fetchall()
    return [{"district": r[0], "hour": r[1], "precipitation": r[2]} for r in rows]


async def query_forecast(
    db: aiosqlite.Connection, start: str, end: str, districts: list[str]
) -> list[dict]:
    """查询未来预估数据 — 同一 target_hour 取最新预报值"""
    placeholders = ",".join("?" for _ in districts)
    cursor = await db.execute(
        f"SELECT district, target_hour, precipitation, forecast_issued_at FROM forecast_rainfall "
        f"WHERE target_hour >= ? AND target_hour <= ? AND district IN ({placeholders}) "
        f"ORDER BY district, target_hour, forecast_issued_at DESC",
        [start, end] + districts,
    )
    rows = await cursor.fetchall()
    latest: dict[tuple[str, str], dict] = {}
    for r in rows:
        key = (r[0], r[1])
        if key not in latest:
            latest[key] = {"district": r[0], "target_hour": r[1], "precipitation": r[2]}
    return list(latest.values())


async def upsert_actual(
    db: aiosqlite.Connection, district: str, hour: str, precipitation: float, fetched_at: str
):
    await db.execute(
        "INSERT OR REPLACE INTO actual_rainfall (district, hour, precipitation, fetched_at) "
        "VALUES (?, ?, ?, ?)",
        [district, hour, precipitation, fetched_at],
    )


async def upsert_forecast(
    db: aiosqlite.Connection,
    district: str,
    target_hour: str,
    precipitation: float,
    forecast_issued_at: str,
):
    await db.execute(
        "INSERT OR REPLACE INTO forecast_rainfall "
        "(district, target_hour, precipitation, forecast_issued_at) "
        "VALUES (?, ?, ?, ?)",
        [district, target_hour, precipitation, forecast_issued_at],
    )


async def get_meta(db: aiosqlite.Connection, key: str) -> str | None:
    cursor = await db.execute("SELECT value FROM meta WHERE key = ?", [key])
    row = await cursor.fetchone()
    return row[0] if row else None


async def set_meta(db: aiosqlite.Connection, key: str, value: str):
    await db.execute(
        "INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)", [key, value]
    )
