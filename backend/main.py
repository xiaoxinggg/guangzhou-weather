"""FastAPI 应用入口 — 广州气象降雨监测仪表盘后端"""

import logging
from datetime import datetime, timezone, timedelta
from contextlib import asynccontextmanager

from fastapi import FastAPI, Query, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse
from apscheduler.schedulers.asyncio import AsyncIOScheduler

from config import DISTRICTS, SYNC_INTERVAL_MINUTES
from models import get_db, query_actual, query_forecast, get_meta
from sync import cold_start, scheduled_sync

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(name)s] %(message)s")
logger = logging.getLogger(__name__)

TZ = timezone(timedelta(hours=8))

scheduler = AsyncIOScheduler()


@asynccontextmanager
async def lifespan(app: FastAPI):
    """应用生命周期：启动时冷启动 + 启动定时器"""
    logger.info("应用启动，执行冷启动...")
    try:
        await cold_start()
    except Exception as e:
        logger.error(f"冷启动失败: {e}")

    scheduler.add_job(
        scheduled_sync,
        "interval",
        minutes=SYNC_INTERVAL_MINUTES,
        id="weather_sync",
    )
    scheduler.start()
    logger.info(f"定时任务已启动，间隔 {SYNC_INTERVAL_MINUTES} 分钟")
    yield
    scheduler.shutdown()


app = FastAPI(title="广州气象降雨监测", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

def _to_hour_str(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%d %H:00")


# ─── API 路由 ───────────────────────────────────────────────


@app.get("/api/meta")
async def api_meta():
    """返回元信息：行政区列表、最新实际数据时间、当天 00:00"""
    db = await get_db()
    try:
        latest = await get_meta(db, "latest_actual_hour")
        today_start = _to_hour_str(datetime.now(TZ).replace(hour=0, minute=0, second=0, microsecond=0))
        return {
            "districts": DISTRICTS,
            "latest_actual_hour": latest,
            "today_start": today_start,
        }
    finally:
        await db.close()


@app.get("/api/actual")
async def api_actual(
    start: str = Query(description="起始时间，格式 YYYY-MM-DD HH:00"),
    end: str = Query(description="结束时间"),
    districts: str = Query(default="", description="逗号分隔的行政区，空=全部"),
):
    """查询实际降雨数据"""
    db = await get_db()
    try:
        district_list = [d.strip() for d in districts.split(",") if d.strip()] or DISTRICTS
        # 验证行政区
        invalid = set(district_list) - set(DISTRICTS)
        if invalid:
            raise HTTPException(400, f"无效的行政区: {', '.join(invalid)}")

        # 限制上限不超过最新数据时间
        latest = await get_meta(db, "latest_actual_hour")
        if latest and end > latest:
            end = latest

        data = await query_actual(db, start, end, district_list)
        return {"data": data, "effective_end": end}
    finally:
        await db.close()


@app.get("/api/forecast")
async def api_forecast(
    start: str = Query(description="起始时间，不得早于今天 00:00"),
    end: str = Query(description="结束时间"),
    districts: str = Query(default="", description="逗号分隔的行政区，空=全部"),
):
    """查询未来预估数据"""
    db = await get_db()
    try:
        district_list = [d.strip() for d in districts.split(",") if d.strip()] or DISTRICTS
        invalid = set(district_list) - set(DISTRICTS)
        if invalid:
            raise HTTPException(400, f"无效的行政区: {', '.join(invalid)}")

        # 限制下限不低于今天 00:00
        today_start = _to_hour_str(datetime.now(TZ).replace(hour=0, minute=0, second=0, microsecond=0))
        if start < today_start:
            start = today_start

        data = await query_forecast(db, start, end, district_list)
        return {"data": data, "effective_start": start}
    finally:
        await db.close()


@app.get("/api/export/actual")
async def api_export_actual(
    start: str = Query(),
    end: str = Query(),
    districts: str = Query(default=""),
):
    """导出实际降雨为 Excel（HTML 表格格式 .xls）"""
    db = await get_db()
    try:
        district_list = [d.strip() for d in districts.split(",") if d.strip()] or DISTRICTS
        invalid = set(district_list) - set(DISTRICTS)
        if invalid:
            raise HTTPException(400, f"无效的行政区: {', '.join(invalid)}")

        latest = await get_meta(db, "latest_actual_hour")
        if latest and end > latest:
            end = latest

        data = await query_actual(db, start, end, district_list)

        # 按 district × hour 构建矩阵
        hours = sorted(set(r["hour"] for r in data))
        html = "<table><tr><th>行政区</th>"
        for h in hours:
            html += f"<th>{h}</th>"
        html += "</tr>"

        for d in district_list:
            html += f"<tr><td>{d}</td>"
            for h in hours:
                val = next((r["precipitation"] for r in data if r["district"] == d and r["hour"] == h), 0)
                html += f"<td>{val:.1f}</td>"
            html += "</tr>"
        html += "</table>"

        full = f'<html><head><meta charset="UTF-8"></head><body>{html}</body></html>'
        return HTMLResponse(content=full, headers={
            "Content-Disposition": "attachment; filename=actual_rainfall.xls"
        })
    finally:
        await db.close()


@app.get("/api/export/forecast")
async def api_export_forecast(
    start: str = Query(),
    end: str = Query(),
    districts: str = Query(default=""),
):
    """导出未来预估为 Excel"""
    db = await get_db()
    try:
        district_list = [d.strip() for d in districts.split(",") if d.strip()] or DISTRICTS
        invalid = set(district_list) - set(DISTRICTS)
        if invalid:
            raise HTTPException(400, f"无效的行政区: {', '.join(invalid)}")

        today_start = _to_hour_str(datetime.now(TZ).replace(hour=0, minute=0, second=0, microsecond=0))
        if start < today_start:
            start = today_start

        data = await query_forecast(db, start, end, district_list)

        hours = sorted(set(r["target_hour"] for r in data))
        html = "<table><tr><th>行政区</th>"
        for h in hours:
            html += f"<th>{h}</th>"
        html += "</tr>"

        for d in district_list:
            html += f"<tr><td>{d}</td>"
            for h in hours:
                val = next((r["precipitation"] for r in data if r["district"] == d and r["target_hour"] == h), 0)
                html += f"<td>{val:.1f}</td>"
            html += "</tr>"
        html += "</table>"

        full = f'<html><head><meta charset="UTF-8"></head><body>{html}</body></html>'
        return HTMLResponse(content=full, headers={
            "Content-Disposition": "attachment; filename=forecast_rainfall.xls"
        })
    finally:
        await db.close()


@app.post("/api/refresh")
async def api_refresh():
    """手动触发数据刷新"""
    try:
        await scheduled_sync()
        return {"status": "ok", "message": "数据已刷新"}
    except Exception as e:
        raise HTTPException(500, f"刷新失败: {e}")


# 前端页面路由
import os as _os
_FRONTEND = _os.path.join(_os.path.dirname(__file__), "..", "frontend")

@app.get("/")
async def root():
    try:
        with open(_os.path.join(_FRONTEND, "index.html"), encoding="utf-8") as f:
            return HTMLResponse(f.read())
    except FileNotFoundError:
        raise HTTPException(404, "index.html not found")

@app.get("/{name}.html")
async def html_page(name: str):
    if name not in ("index", "actual", "forecast"):
        raise HTTPException(404)
    try:
        with open(_os.path.join(_FRONTEND, f"{name}.html"), encoding="utf-8") as f:
            return HTMLResponse(f.read())
    except FileNotFoundError:
        raise HTTPException(404, f"{name}.html not found")


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("main:app", host="0.0.0.0", port=8001, reload=True)
