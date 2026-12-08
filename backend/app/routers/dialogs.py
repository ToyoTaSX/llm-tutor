"""Управление диалоговыми сессиями пользователя (spec dialog-memory, design D5)."""
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..auth.deps import CurrentUser, current_user, get_db
from ..models import Dialog, QaLog, iso
from .history import qa_full

router = APIRouter(prefix="/api/dialogs", tags=["dialogs"])


def _owned_dialog(db: Session, dialog_id: int, user_id: int) -> Dialog:
    d = db.get(Dialog, dialog_id)
    if d is None or d.user_id != user_id:
        raise HTTPException(status_code=404, detail="Диалог не найден")
    return d


@router.get("")
def list_dialogs(
    page: int = Query(1, ge=1),
    limit: int = Query(30, ge=1, le=100),
    user: CurrentUser = Depends(current_user),
    db: Session = Depends(get_db),
):
    base = select(Dialog).where(Dialog.user_id == user.id)
    total = db.scalar(select(func.count()).select_from(base.subquery())) or 0
    dialogs = list(
        db.scalars(
            base.order_by(Dialog.updated_at.desc(), Dialog.id.desc())
            .offset((page - 1) * limit)
            .limit(limit)
        )
    )
    items = []
    if dialogs:
        d_ids = [d.id for d in dialogs]
        counts = dict(
            db.execute(
                select(QaLog.dialog_id, func.count(QaLog.id))
                .where(QaLog.dialog_id.in_(d_ids))
                .group_by(QaLog.dialog_id)
            ).all()
        )
        # Последний режим ответа в каждом диалоге
        last_rows = db.scalars(
            select(QaLog)
            .where(QaLog.dialog_id.in_(d_ids))
            .order_by(QaLog.created_at.desc(), QaLog.id.desc())
        )
        last_mode: dict[int, str] = {}
        for r in last_rows:
            if r.dialog_id is not None and r.dialog_id not in last_mode:
                last_mode[r.dialog_id] = r.mode or "course"
        for d in dialogs:
            items.append(
                {
                    "id": d.id,
                    "title": d.title,
                    "created_at": iso(d.created_at),
                    "updated_at": iso(d.updated_at),
                    "turns_count": int(counts.get(d.id, 0)),
                    "last_mode": last_mode.get(d.id, "course"),
                }
            )
    return {"items": items, "total": total, "page": page, "limit": limit}


@router.get("/{dialog_id}")
def get_dialog(
    dialog_id: int,
    user: CurrentUser = Depends(current_user),
    db: Session = Depends(get_db),
):
    d = _owned_dialog(db, dialog_id, user.id)
    turns = list(
        db.scalars(
            select(QaLog)
            .where(QaLog.dialog_id == d.id)
            .order_by(QaLog.created_at.asc(), QaLog.id.asc())
        )
    )
    return {
        "id": d.id,
        "title": d.title,
        "created_at": iso(d.created_at),
        "updated_at": iso(d.updated_at),
        "turns": [qa_full(r) for r in turns],
    }


@router.delete("/{dialog_id}")
def delete_dialog(
    dialog_id: int,
    user: CurrentUser = Depends(current_user),
    db: Session = Depends(get_db),
):
    d = _owned_dialog(db, dialog_id, user.id)
    db.delete(d)
    db.commit()
    return {"ok": True}
