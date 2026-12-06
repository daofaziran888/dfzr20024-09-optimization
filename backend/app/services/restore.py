"""修复工序领域服务：工序时间线、原占用核对、实际开工确认与排期延长。"""
from __future__ import annotations
from datetime import datetime, timedelta
from typing import Any

from app.services.base import BaseModuleService
from app.store import store
from app import scheduling


class RestoreService(BaseModuleService):
    MODULE = "restore"
    ENTITY = "修复单"
    OPERATION_TERM = "提交确认"
    ACTION_HOLD = None
    LIST_FIELDS = ["古籍编号", "损坏描述", "修复方案", "修复师", "预计工时", "开始日期", "当前状态"]
    REQUIRED_FIELDS = ["古籍编号", "损坏描述", "修复方案"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {
        "提交确认": "待确认",
        "提交修复单": "已确认",
        "确认实际开工": "已确认",
        "延长工序安排": "已确认",
        "撤回记录": "已撤回",
    }
    NEGATIVE_ACTIONS = ["撤回记录"]

    def _create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        missing = [
            field for field in self.REQUIRED_FIELDS
            if not str(values.get(field) or "").strip()
        ]
        if missing:
            return None, missing
        start_date = str(values.get("开始日期", "")).strip()
        if start_date:
            try:
                sd = datetime.strptime(start_date, "%Y-%m-%d")
                if sd > datetime.now():
                    return None, [f"开始日期 {start_date} 不能晚于今天"]
            except ValueError:
                return None, [f"开始日期 {start_date} 格式不正确，请使用YYYY-MM-DD格式"]
        book_id = str(values.get("古籍编号", "")).strip()
        if book_id:
            book_rows = [r for r in store.rows("book") if str(r.get("馆藏编号", "")) == book_id]
            if not book_rows:
                return None, [f"古籍编号 {book_id} 在古籍登记中未找到，请先登记古籍"]
        rows = store.rows(self.MODULE)
        entry = {"id": max((int(row.get("id", 0)) for row in rows), default=0) + 1}
        entry.update({field: values.get(field) for field in self.LIST_FIELDS})
        for key in ("占用开始", "占用结束", "占用期间", "关联回执"):
            if values.get(key) not in (None, ""):
                entry[key] = values.get(key)
        entry["status"] = self.STATUS_ORDER[0]
        entry["pending"] = True
        entry["abnormal"] = False
        entry["实际开工"] = False
        rows.append(entry)
        return entry, []

    # ------------------------------------------------------------------ 工序时间线

    def job_timeline(
        self,
        *,
        book_id: str | None = None,
        repairer: str | None = None,
        period: str | None = None,
        start: str | None = None,
        end: str | None = None,
    ) -> list[dict[str, Any]]:
        """返回修复工序时间线（保持按占用开始降序，近的在前，无时间的排最后）。"""
        rows = list(store.rows(self.MODULE))
        if book_id and str(book_id).strip():
            wanted = str(book_id).strip()
            rows = [r for r in rows if str(r.get("古籍编号", "")) == wanted]
        if repairer and str(repairer).strip():
            wanted = str(repairer).strip()
            rows = [r for r in rows if str(r.get("修复师", "")) == wanted]
        if not (book_id or repairer):
            rows = [r for r in rows if r.get("status") != "已撤回"]

        period_start, period_end = self._parse_period(period, start, end)
        if period_start or period_end:
            kept = []
            for row in rows:
                row_start, row_end = scheduling.restore_interval(row)
                if scheduling.overlaps(period_start, period_end, row_start, row_end):
                    kept.append(row)
            rows = kept

        timeline = []
        for r in rows:
            start_dt, end_dt = scheduling.restore_interval(r)
            timeline.append({
                "id": r["id"],
                "古籍编号": r.get("古籍编号"),
                "损坏描述": r.get("损坏描述"),
                "修复师": r.get("修复师"),
                "开始日期": r.get("开始日期"),
                "预计工时": r.get("预计工时"),
                "状态": r.get("status"),
                "当前进度": r.get("当前状态"),
                "占用开始": scheduling.display(start_dt),
                "占用结束": scheduling.display(end_dt),
                "占用": scheduling.interval_display(start_dt, end_dt),
                "实际开工": bool(r.get("实际开工")),
                "实际开工时间": r.get("实际开工时间") or "",
                "关联回执": r.get("关联回执") or "",
                # 尚未实际开工、且该册此刻并未实际借出时，才可在库开工
                "在库可开工": (
                    not bool(r.get("实际开工"))
                    and scheduling.currently_lent(str(r.get("古籍编号", ""))) is None
                ),
                "_sort": start_dt.strftime("%Y-%m-%d %H:%M") if start_dt else "",
            })
        timeline.sort(key=lambda x: (x["_sort"] != "", x["_sort"]), reverse=True)
        for item in timeline:
            item.pop("_sort", None)
        return timeline

    def _parse_period(
        self, period: str | None, start: str | None, end: str | None,
    ) -> tuple[datetime | None, datetime | None]:
        if period:
            return scheduling.parse_interval({"期间": period}, range_keys=("期间",))
        return (
            scheduling.parse_datetime(start),
            scheduling.parse_datetime(end, end_of_day=True),
        )

    # ------------------------------------------------------------------ 对照 / 核对

    def compare_occupancy(self, values: dict[str, Any], *, job_id: int | None = None) -> dict[str, Any]:
        """修复师在工序列表对照原占用，再确认能否开始办理。"""
        book_id = str(values.get("古籍编号", "")).strip()
        if not book_id:
            return {"ok": False, "message": "请指定具体的古籍编号", "available": False}
        start, end = scheduling.parse_interval(
            values,
            start_keys=scheduling.RESTORE_START_KEYS,
            end_keys=scheduling.RESTORE_END_KEYS,
            range_keys=scheduling.RESTORE_RANGE_KEYS,
            date_keys=scheduling.RESTORE_DATE_KEYS,
            duration_keys=scheduling.RESTORE_DURATION_KEYS,
            default_hours=8,
        )
        if not start or not end:
            return {
                "ok": False,
                "message": "请提供完整的工序占用期间，例如 2026-12-06 08:00~10:00",
                "available": False,
            }
        result = scheduling.check_window(
            book_id, start, end, exclude_restore_id=job_id,
        )
        result["ok"] = True
        result["工序"] = scheduling.book_schedule(book_id, window=(start, end))
        result["实际借出情况"] = self._actual_lend_state(book_id, start, end)
        return result

    def _actual_lend_state(
        self, book_id: str, start: datetime, end: datetime,
    ) -> list[dict[str, Any]]:
        facts = []
        for occupancy in scheduling.lend_occupancies(book_id):
            if not occupancy["实际"]:
                continue
            if scheduling.overlaps(start, end, occupancy["_start"], occupancy["_end"]):
                public = scheduling.public_occupancy(occupancy)
                public["说明文字"] = scheduling.conflict_description(occupancy)
                facts.append(public)
        return facts

    def start_work(self, values: dict[str, Any]) -> dict[str, Any]:
        """依据预约窗口回执确认实际开工；已实际借出的册不能显示已在库开工。"""
        with store.edit(self.MODULE):
            return self._start_work(values)

    def _start_work(self, values: dict[str, Any]) -> dict[str, Any]:
        job_id = values.get("修复单id") or values.get("id")
        job = None
        if job_id is not None:
            job = next((r for r in store.rows(self.MODULE) if r.get("id") == job_id), None)
            if job is None:
                return {"ok": False, "message": f"修复单 {job_id} 不存在或已归档"}
        book_id = str((job or {}).get("古籍编号") or values.get("古籍编号") or "").strip()
        if not job and not book_id:
            return {"ok": False, "message": "请指定要开工的修复单或古籍编号"}

        if job is not None and job.get("实际开工"):
            return {
                "ok": True,
                "duplicated": True,
                "message": (
                    f"修复单 {job['id']} 已于 {job.get('实际开工时间') or '此前'} 确认实际开工，"
                    "未重复登记"
                ),
                "entry": job,
            }

        start, end = scheduling.parse_interval(
            {**(job or {}), **values},
            start_keys=scheduling.RESTORE_START_KEYS,
            end_keys=scheduling.RESTORE_END_KEYS,
            range_keys=scheduling.RESTORE_RANGE_KEYS,
            date_keys=scheduling.RESTORE_DATE_KEYS,
            duration_keys=scheduling.RESTORE_DURATION_KEYS,
            default_hours=8,
        )
        if not start or not end:
            return {"ok": False, "message": "缺少工序占用期间，无法确认实际开工"}

        # 实际借出的书不能显示已在库开工
        borrowed = scheduling.actual_borrow_conflicts(book_id, start, end)
        if borrowed:
            details = "；".join(scheduling.conflict_description(item) for item in borrowed)
            return {
                "ok": False,
                "available": False,
                "message": (
                    f"该册 {book_id} 已实际借出，不能显示为已在库开工：{details}。"
                    "请按原回执核对后重新办理实际开工安排。"
                ),
                "actual_borrowed": [
                    scheduling.public_occupancy(item) for item in borrowed
                ],
            }
        if scheduling.currently_lent(book_id) is not None and not start:
            return {
                "ok": False,
                "available": False,
                "message": f"该册 {book_id} 当前处于实际借出状态，不能显示为已在库开工",
            }

        # 同册其他占用（含预约窗口与其他工序）
        others = scheduling.book_occupancies(
            book_id,
            exclude_restore_id=(job or {}).get("id"),
        )
        conflicts = [
            item for item in others
            if scheduling.overlaps(start, end, item["_start"], item["_end"])
        ]
        if conflicts:
            details = "；".join(scheduling.conflict_description(item) for item in conflicts)
            return {
                "ok": False,
                "available": False,
                "message": (
                    f"工序占用 {scheduling.interval_display(start, end)} 与同一册 {book_id} "
                    f"的原占用冲突：{details}。两位经办人请凭原回执核对后再办理实际开工，"
                    "不能仅删除其中原申请。"
                ),
                "conflicts": [scheduling.public_occupancy(item) for item in conflicts],
                "entry": job,
            }

        target = job
        if target is None:
            target = next(
                (
                    r for r in store.rows(self.MODULE)
                    if str(r.get("古籍编号", "")) == book_id and not r.get("实际开工")
                ),
                None,
            )
        if target is None:
            return {
                "ok": False,
                "message": "该册没有可开工的修复单，请先登记修复工序",
            }

        target["占用开始"] = scheduling.display(start)
        target["占用结束"] = scheduling.display(end)
        target["实际开工"] = True
        target["实际开工时间"] = scheduling.display(start)
        target["status"] = "已确认"
        target["pending"] = False
        receipt_id = values.get("回执编号") or target.get("关联回执") or ""
        if receipt_id:
            target["关联回执"] = receipt_id
        return {
            "ok": True,
            "message": (
                f"修复单 {target['id']} 已确认实际开工（{scheduling.display(start)} 起），"
                "与预约窗口回执核对一致"
            ),
            "entry": target,
        }

    def extend_schedule(self, values: dict[str, Any]) -> dict[str, Any]:
        """提交延长工序安排；与同册已受理的调阅预约冲突时保留双方原申请与原回执。"""
        with store.edit(self.MODULE):
            return self._extend_schedule(values)

    def _extend_schedule(self, values: dict[str, Any]) -> dict[str, Any]:
        job_id = values.get("修复单id") or values.get("id")
        job = None
        if job_id is not None:
            job = next((r for r in store.rows(self.MODULE) if r.get("id") == job_id), None)
            if job is None:
                return {"ok": False, "message": f"修复单 {job_id} 不存在或已归档"}
        book_id = str((job or {}).get("古籍编号") or values.get("古籍编号") or "").strip()

        base_start, base_end = scheduling.parse_interval(
            job or {},
            start_keys=scheduling.RESTORE_START_KEYS,
            end_keys=scheduling.RESTORE_END_KEYS,
            range_keys=scheduling.RESTORE_RANGE_KEYS,
            date_keys=scheduling.RESTORE_DATE_KEYS,
            duration_keys=scheduling.RESTORE_DURATION_KEYS,
            default_hours=8,
        )
        proposed_start, proposed_end = scheduling.parse_interval(
            {**(job or {}), **values},
            start_keys=("占用开始", "延长开始", "开始时间", "排期开始"),
            end_keys=("占用结束", "延长结束", "结束时间", "排期结束"),
            range_keys=("占用期间", "延长期间", "调整期间"),
            date_keys=scheduling.RESTORE_DATE_KEYS,
            duration_keys=scheduling.RESTORE_DURATION_KEYS,
            default_hours=8,
        )
        if not proposed_start or not proposed_end:
            return {"ok": False, "message": "缺少延长后的工序占用期间，无法核对"}

        receipt_id = values.get("回执编号") or (job or {}).get("关联回执") or ""
        conflicts = scheduling.check_window(
            book_id, proposed_start, proposed_end,
            exclude_restore_id=(job or {}).get("id"),
        )

        target = job
        if target is None:
            target = next(
                (
                    r for r in store.rows(self.MODULE)
                    if str(r.get("古籍编号", "")) == book_id and not r.get("实际开工")
                ),
                None,
            )
        if target is None:
            return {"ok": False, "message": "该册没有可调整的修复单，请先登记修复工序"}

        # 排期变化要落到工序单上；已确认的实际借出/实际开工事实不做回写。
        target["原占用"] = target.get("原占用") or {
            "开始": scheduling.display(base_start) if base_start else "",
            "结束": scheduling.display(base_end) if base_end else "",
        }
        target["占用开始"] = scheduling.display(proposed_start)
        target["占用结束"] = scheduling.display(proposed_end)
        target["pending"] = True

        if conflicts["冲突"]:
            # 保留双方原申请与原回执，只记录冲突与核对说明
            target["待核对"] = {
                "类型": "工序延期冲突",
                "原占用开始": scheduling.display(base_start) if base_start else "",
                "原占用结束": scheduling.display(base_end) if base_end else "",
                "拟占用开始": scheduling.display(proposed_start),
                "拟占用结束": scheduling.display(proposed_end),
                "回执编号": receipt_id,
                "冲突": conflicts["冲突"],
                "说明": conflicts["message"],
            }
            target["abnormal"] = True
            return {
                "ok": True,
                "accepted": True,
                "available": False,
                "conflicted": True,
                "message": (
                    f"工序安排已延长至 {scheduling.display(proposed_end)}，但与同一册 {book_id} "
                    f"已受理的调阅预约发生时间冲突：{conflicts['message']}。"
                    "两份待办均保留原申请与原回执，请两位经办人凭原回执核对自己能否执行"
                    "实际开工或实际借出及需要重新办理的事项。"
                ),
                "conflicts": conflicts["冲突"],
                "entry": target,
                "核对": conflicts,
            }

        target["abnormal"] = False
        target["待核对"] = {
            "类型": "工序延期",
            "原占用开始": scheduling.display(base_start) if base_start else "",
            "原占用结束": scheduling.display(base_end) if base_end else "",
            "拟占用开始": scheduling.display(proposed_start),
            "拟占用结束": scheduling.display(proposed_end),
            "回执编号": receipt_id,
            "冲突": [],
            "说明": "延长后的工序期间与同册占用无交叠，可继续核对办理",
        }
        return {
            "ok": True,
            "accepted": True,
            "available": True,
            "message": (
                f"修复单 {target['id']} 工序已延长至 {scheduling.display(proposed_end)}，"
                "与同册占用无交叠，可继续核对"
            ),
            "entry": target,
            "核对": conflicts,
        }

    # ------------------------------------------------------------------ 动作

    def run_action(
        self, entry_id: int, action: str, *, values: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        with store.edit(self.MODULE):
            return self._run_action(entry_id, action, values=values or {})

    def _run_action(
        self, entry_id: int, action: str, *, values: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"

        if action in ("确认实际开工", "延长工序安排"):
            # 已在 run_action 开启的事务里执行，不能再嵌套 store.edit
            payload = {"修复单id": entry_id, **(values or {})}
            if action == "确认实际开工":
                result = self._start_work(payload)
            else:
                result = self._extend_schedule(payload)
            if not result.get("ok"):
                return None, result.get("message", "无法办理")
            return result["entry"], result["message"]

        target = self.ACTION_RULES.get(action)
        if target is None:
            return None, f"动作「{action}」不属于{self.MODULE}可执行范围"
        entry["status"] = target
        entry["pending"] = target not in ("已确认", self.STATUS_ORDER[-1])
        entry["abnormal"] = action in self.NEGATIVE_ACTIONS
        if action == "撤回记录" and entry.get("实际开工"):
            return (
                entry,
                "修复单已撤回申请；该工序已实际开工的事实保留，请另行办理停工",
            )
        return entry, f"{self.ENTITY}已{action}"

    # ------------------------------------------------------------------ 快照

    def domain_snapshot(self) -> dict[str, Any]:
        rows = store.rows(self.MODULE)
        by_status = {
            status: sum(1 for row in rows if row.get("status") == status)
            for status in self.STATUS_ORDER
        }
        book_rows = store.rows("book")
        book_map = {str(b.get("馆藏编号", "")): b for b in book_rows}
        paper_rows = store.rows("paper_test")
        paper_by_book = {}
        for p in paper_rows:
            bid = str(p.get("古籍编号", ""))
            paper_by_book[bid] = paper_by_book.get(bid, 0) + 1

        related_books = set()
        for r in rows:
            bid = str(r.get("古籍编号", ""))
            if bid in book_map:
                related_books.add(bid)

        return {
            "module": self.MODULE, "entity": self.ENTITY,
            "artifact": f"{self.ENTITY}状态记录", "count": len(rows),
            "by_status": by_status, "abnormal": sum(1 for r in rows if r.get("abnormal")),
            "related_books": len(related_books),
            "related_paper_tests": sum(paper_by_book.values()),
            "started": sum(1 for r in rows if r.get("实际开工")),
            "timeline": self.job_timeline()[:10],
        }
