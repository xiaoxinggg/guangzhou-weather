"""数据同步 — 和风天气 API 对接与数据库写入"""

import asyncio
import logging
from datetime import datetime, timedelta, timezone

import httpx

from config import DISTRICT_IDS, DISTRICTS, QWEATHER_KEY, QWEATHER_BASE
from models import get_db, upsert_actual, upsert_forecast, set_meta

logger = logging.getLogger(__name__)

TZ = timezone(timedelta(hours=8))  # Asia/Shanghai


def _hour_str(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%d %H:00")


def _now_str() -> str:
    return datetime.now(TZ).strftime("%Y-%m-%d %H:%M:%S")


async def _get(client: httpx.AsyncClient, url: str) -> dict:
    resp = await client.get(url, timeout=15)
    resp.raise_for_status()
    data = resp.json()
    if data.get("code") != "200":
        raise RuntimeError(f"QWeather API error: {data}")
    return data


async def fetch_current_precip(client: httpx.AsyncClient) -> list[dict]:
    """获取 11 个区当前实况（过去 1 小时降雨量 mm）"""
    results = []
    for name, loc_id in DISTRICT_IDS.items():
        url = f"{QWEATHER_BASE}/weather/now?location={loc_id}&key={QWEATHER_KEY}"
        try:
            data = await _get(client, url)
            precip = float(data["now"]["precip"])
            now = datetime.now(TZ).replace(minute=0, second=0, microsecond=0)
            results.append({
                "district": name,
                "hour": _hour_str(now),
                "precipitation": precip,
            })
        except Exception as e:
            logger.error(f"获取 {name} 实况失败: {e}")
    return results


async def fetch_168h_forecast(client: httpx.AsyncClient) -> list[dict]:
    """获取 11 个区未来 7 天逐小时预报"""
    results = []
    issued_at = _now_str()
    for name, loc_id in DISTRICT_IDS.items():
        url = f"{QWEATHER_BASE}/weather/168h?location={loc_id}&key={QWEATHER_KEY}"
        try:
            data = await _get(client, url)
            for h in data.get("hourly", []):
                fx_time_str = h["fxTime"]  # "2026-05-20T00:00+08:00"
                dt = datetime.fromisoformat(fx_time_str)
                precip = float(h["precip"])
                results.append({
                    "district": name,
                    "target_hour": _hour_str(dt),
                    "precipitation": precip,
                })
        except Exception as e:
            logger.error(f"获取 {name} 168h预报失败: {e}")
    return results


async def fetch_historical_10d(client: httpx.AsyncClient) -> list[dict]:
    """尝试获取过去 10 天逐小时历史数据（和风 Time Machine），失败则返回空列表"""
    results = []
    today = datetime.now(TZ).replace(hour=23, minute=0, second=0, microsecond=0)
    for days_ago in range(10, 0, -1):
        d = today - timedelta(days=days_ago)
        date_str = d.strftime("%Y%m%d")
        for name, loc_id in DISTRICT_IDS.items():
            url = f"{QWEATHER_BASE}/historical/weather?location={loc_id}&date={date_str}&key={QWEATHER_KEY}"
            try:
                data = await _get(client, url)
                for h in data.get("weatherHourly", []):
                    # Time Machine 返回: { "time": "2026-05-15T00:00+08:00", "precip": "0.0", ... }
                    t = datetime.fromisoformat(h["time"])
                    precip = float(h["precip"])
                    results.append({
                        "district": name,
                        "hour": _hour_str(t),
                        "precipitation": precip,
                    })
            except Exception as e:
                logger.info(f"历史数据不可用 ({name} {date_str}): {e}")
                return results  # 遇到失败立即返回已获取的数据
    return results


async def cold_start():
    """首次运行：尝试回填 10 天历史 + 拉取当前实况 + 未来预报"""
    logger.info("=== 冷启动开始 ===")
    async with httpx.AsyncClient() as client:
        db = await get_db()
        try:
            # 1. 尝试拉取 10 天历史
            logger.info("尝试获取近10天历史数据...")
            history = await fetch_historical_10d(client)
            if history:
                for r in history:
                    await upsert_actual(db, r["district"], r["hour"], r["precipitation"], _now_str())
                logger.info(f"历史数据写入完成: {len(history)} 条")
                # 更新最新数据时间
                latest_hour = max(r["hour"] for r in history)
                await set_meta(db, "latest_actual_hour", latest_hour)
            else:
                logger.warning("无历史数据可用，从现在开始积累")

            # 2. 拉取当前实况
            logger.info("获取当前实况...")
            now_data = await fetch_current_precip(client)
            for r in now_data:
                await upsert_actual(db, r["district"], r["hour"], r["precipitation"], _now_str())
            if now_data:
                await set_meta(db, "latest_actual_hour", now_data[0]["hour"])
            logger.info(f"当前实况写入完成: {len(now_data)} 条")

            # 3. 拉取未来预报
            logger.info("获取未来7天预报...")
            fc_data = await fetch_168h_forecast(client)
            for r in fc_data:
                await upsert_forecast(
                    db, r["district"], r["target_hour"], r["precipitation"], _now_str()
                )
            logger.info(f"预报数据写入完成: {len(fc_data)} 条")

            await db.commit()
        finally:
            await db.close()
    logger.info("=== 冷启动完成 ===")


async def scheduled_sync():
    """定时任务：拉取当前实况 + 更新预报"""
    logger.info(f"定时同步开始: {_now_str()}")
    async with httpx.AsyncClient() as client:
        db = await get_db()
        try:
            now_data = await fetch_current_precip(client)
            for r in now_data:
                await upsert_actual(db, r["district"], r["hour"], r["precipitation"], _now_str())
            if now_data:
                await set_meta(db, "latest_actual_hour", now_data[0]["hour"])

            fc_data = await fetch_168h_forecast(client)
            for r in fc_data:
                await upsert_forecast(
                    db, r["district"], r["target_hour"], r["precipitation"], _now_str()
                )

            await db.commit()
            logger.info(f"定时同步完成: 实况{len(now_data)}条, 预报{len(fc_data)}条")
        finally:
            await db.close()
