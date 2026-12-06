"""跨模块路由：dag-graph、job-timeline、预约窗口、实际借出/开工核对等横向功能。"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, Query

from app import scheduling
from app.services.book import BookService
from app.services.lend import LendService
from app.services.publish import PublishService
from app.services.restore import RestoreService
from app.services.transcript import TranscriptService

router = APIRouter(prefix="/api", tags=["跨模块"])

publish_svc = PublishService()
restore_svc = RestoreService()
lend_svc = LendService()
transcript_svc = TranscriptService()
book_svc = BookService()


def _payload_values(payload: dict[str, Any]) -> dict[str, Any]:
    values = payload.get("values")
    return values if isinstance(values, dict) else payload


def _query_values(**kwargs: Any) -> dict[str, Any]:
    # 统一查询参数到窗口字段名，领域服务只认一套键
    renamed = {
        "开始时间": kwargs.pop("开始", None),
        "结束时间": kwargs.pop("结束", None),
        **kwargs,
    }
    return {key: value for key, value in renamed.items() if value not in (None, "")}


@router.get("/dag/publish")
def publish_dag():
    """数字发布流程DAG图数据。"""
    return publish_svc.dag_graph()


@router.get("/timeline/restore")
def restore_timeline(
    book_id: str | None = Query(default=None, alias="古籍编号"),
    repairer: str | None = Query(default=None, alias="修复师"),
    period: str | None = Query(default=None, alias="期间"),
    start: str | None = Query(default=None, alias="开始"),
    end: str | None = Query(default=None, alias="结束"),
):
    """修复工序时间线；可按具体古籍、修复师、占用期间筛选。"""
    return restore_svc.job_timeline(
        book_id=book_id, repairer=repairer, period=period, start=start, end=end,
    )


@router.get("/timeline/lend")
def lend_timeline(
    book_id: str | None = Query(default=None, alias="古籍编号"),
    period: str | None = Query(default=None, alias="期间"),
    start: str | None = Query(default=None, alias="开始"),
    end: str | None = Query(default=None, alias="结束"),
):
    """调阅时间线；按古籍、申请期间筛选，按窗口开始时间升序返回。"""
    return lend_svc.lend_timeline(
        book_id=book_id, period=period, start=start, end=end,
    )


@router.get("/timeline/lend/books/{book_id}/windows")
def book_windows(book_id: str):
    """馆员按具体古籍定位该册的借出窗口与工序占用。"""
    return lend_svc.book_windows(book_id)


@router.get("/timeline/lend/books/{book_id}/available")
def book_available_windows(
    book_id: str,
    period: str | None = Query(default=None, alias="期间"),
    start: str | None = Query(default=None, alias="开始"),
    end: str | None = Query(default=None, alias="结束"),
):
    """按古籍 + 申请期间定位可约窗口（另一册的空档不会替代这一册）。"""
    return lend_svc.available_windows(
        book_id, period=period, start=start, end=end,
    )


@router.post("/lend/windows")
@router.post("/lend/reserve")
def reserve_window(payload: dict[str, Any] = Body(default_factory=dict)):
    """申请人在时间线选定区间后提交预约窗口回执。

    幂等：同一份申请重试或刷新后再次提交，只保留一次预约与一张回执。
    """
    return lend_svc.reserve_window(_payload_values(payload))


@router.get("/lend/windows/check")
@router.get("/lend/check")
def check_window(
    book_id: str | None = Query(default=None, alias="古籍编号"),
    period: str | None = Query(default=None, alias="期间"),
    start: str | None = Query(default=None, alias="开始"),
    end: str | None = Query(default=None, alias="结束"),
    receipt_id: str | None = Query(default=None, alias="回执编号"),
):
    """按具体古籍核对借出、预计归还日期与工序占用期间。"""
    return lend_svc.check_window(
        _query_values(古籍编号=book_id, 期间=period, 开始=start, 结束=end),
        receipt_id=receipt_id,
    )


@router.get("/lend/windows/{receipt_id}")
def get_window_receipt(receipt_id: str):
    """按回执编号读取预约窗口回执（须放在 /check 之后注册）。"""
    from app.store import store
    receipt = scheduling.find_receipt(store.rows("lend"), receipt_id)
    if receipt is None:
        return {"ok": False, "message": f"回执 {receipt_id} 不存在"}
    return {"ok": True, "receipt": receipt, "回执": receipt}


@router.get("/restore/occupancy")
def compare_occupancy(
    book_id: str = Query(alias="古籍编号"),
    period: str | None = Query(default=None, alias="期间"),
    start: str | None = Query(default=None, alias="开始"),
    end: str | None = Query(default=None, alias="结束"),
    job_id: int | None = Query(default=None, alias="修复单id"),
):
    """修复师在工序列表对照原占用，核对能否开始办理。"""
    return restore_svc.compare_occupancy(
        _query_values(古籍编号=book_id, 期间=period, 开始=start, 结束=end),
        job_id=job_id,
    )


@router.post("/restore/start")
def start_work(payload: dict[str, Any] = Body(default_factory=dict)):
    """依据预约窗口回执确认实际开工；已实际借出的册不能显示已在库开工。"""
    return restore_svc.start_work(_payload_values(payload))


@router.post("/restore/extend")
def extend_schedule(payload: dict[str, Any] = Body(default_factory=dict)):
    """提交延长工序安排，并核对与同册已受理调阅预约的冲突。"""
    return restore_svc.extend_schedule(_payload_values(payload))


@router.get("/conflicts")
def conflict_board():
    """同一册上借出与工序的待办冲突汇总，供两端经办人凭原回执核对。"""
    return scheduling.conflict_board()


@router.get("/cross/search/transcript")
def search_transcript(q: str = Query(default="", description="模糊搜索关键词"), limit: int = Query(default=20)):
    """释读记录模糊匹配搜索。"""
    return transcript_svc.fuzzy_search(q, limit)


@router.get("/cross/books/confirmed")
def list_confirmed_books():
    """已确认的古籍列表，供其他模块引用。"""
    return book_svc.cross_module_snapshot()


@router.get("/cross/snapshot")
def cross_snapshot():
    """全局跨模块快照：各模块总数与状态分布。"""
    from app.store import store
    modules = {}
    for key in store.module_names():
        rows = store.rows(key)
        modules[key] = {
            "total": len(rows),
            "confirmed": sum(1 for r in rows if r.get("status") == "已确认"),
            "pending": sum(1 for r in rows if r.get("pending")),
            "abnormal": sum(1 for r in rows if r.get("abnormal")),
        }
    return {"modules": modules}
