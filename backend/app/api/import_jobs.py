"""导入任务 API（PRD #127）。"""
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import ImportJob, ImportJobItem
from app.services import import_service as ims

router = APIRouter(prefix="/api/import-jobs", tags=["import"])


@router.get("/firecrawl-usage")
def firecrawl_usage():
    """Firecrawl 配额使用情况（商品导入页展示）。"""
    from app.scrapers import firecrawl_client
    usage = firecrawl_client.get_usage()
    if usage is None:
        return {"configured": firecrawl_client.is_configured(), "usage": None}
    return {"configured": True, "usage": usage}


class CreateJobIn(BaseModel):
    urls_text: str


def _get_job(db: Session, job_id: int) -> ImportJob:
    job = db.get(ImportJob, job_id)
    if not job:
        raise HTTPException(404, "导入任务不存在")
    return job


@router.post("", status_code=201)
async def create_job(payload: CreateJobIn, db: Session = Depends(get_db)):
    try:
        job = ims.create_job(db, payload.urls_text)
    except ValueError as e:
        raise HTTPException(400, str(e))
    ims.start_job(job.id)  # 后台串行采集（PRD #47）——需在事件循环内创建任务
    db.refresh(job)
    return ims.serialize_job(job)


@router.get("")
def list_jobs(limit: int = 10, db: Session = Depends(get_db)):
    jobs = db.execute(select(ImportJob).order_by(
        ImportJob.id.desc()).limit(limit)).scalars().all()
    return [{"id": j.id, "status": j.status, "total_count": j.total_count,
             "success_count": j.success_count, "failed_count": j.failed_count,
             "created_at": j.created_at.isoformat() if j.created_at else None}
            for j in jobs]


@router.get("/{job_id}")
def get_job(job_id: int, db: Session = Depends(get_db)):
    job = _get_job(db, job_id)
    return ims.serialize_job(job)


@router.post("/{job_id}/resume")
async def resume_job(job_id: int, db: Session = Depends(get_db)):
    """人工验证完成后继续（PRD #140）。"""
    job = _get_job(db, job_id)
    try:
        ims.resume_job(db, job)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"ok": True}


@router.post("/{job_id}/retry/{item_id}")
async def retry_item(job_id: int, item_id: int, db: Session = Depends(get_db)):
    job = _get_job(db, job_id)
    item = db.get(ImportJobItem, item_id)
    if not item or item.import_job_id != job_id:
        raise HTTPException(404, "任务条目不存在")
    ims.retry_item(db, job, item)
    return {"ok": True}
