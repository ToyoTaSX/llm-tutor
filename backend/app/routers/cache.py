"""Управление и статистика семантического кэша (только для лектора, spec semantic-cache)."""
from fastapi import APIRouter, Depends, Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from ..auth.deps import CurrentUser, get_db, get_settings, require_lecturer
from ..config import Settings
from ..models import QaLog

router = APIRouter(prefix="/api/cache", tags=["cache"])


@router.get("/stats")
async def cache_stats(
    request: Request,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    _: CurrentUser = Depends(require_lecturer),
):
    cache = getattr(request.app.state, "cache", None)
    entries = await run_in_threadpool(cache.count) if cache is not None else 0
    course_total = (
        db.scalar(
            select(func.count(QaLog.id)).where(QaLog.status == "ok", QaLog.mode == "course")
        )
        or 0
    )
    hits_total = (
        db.scalar(
            select(func.count(QaLog.id)).where(
                QaLog.status == "ok", QaLog.mode == "course", QaLog.cache_hit.is_(True)
            )
        )
        or 0
    )
    hit_rate = round(hits_total / course_total, 4) if course_total else None
    return {
        "enabled": settings.cache_enabled,
        "entries": int(entries),
        "threshold": settings.cache_threshold,
        "ttl_s": settings.cache_ttl_s,
        "hits_total": int(hits_total),
        "course_total": int(course_total),
        "hit_rate": hit_rate,
    }


@router.delete("")
async def clear_cache(
    request: Request,
    _: CurrentUser = Depends(require_lecturer),
):
    cache = getattr(request.app.state, "cache", None)
    cleared = await run_in_threadpool(cache.clear) if cache is not None else 0
    return {"ok": True, "cleared": int(cleared)}
