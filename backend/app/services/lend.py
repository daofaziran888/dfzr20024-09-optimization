"""调阅记录领域服务：实物时间线、预约窗口回执、实际借出事实核验。"""
from __future__ import annotations
from datetime import datetime
from typing import Any

from app.services.base import BaseModuleService
from app.store import store
from app import scheduling


class LendService(BaseModuleService):
    MODULE = "lend"
    ENTITY = "调阅单"
    OPERATION_TERM = "提交确认"
    ACTION_HOLD = None
    LIST_FIELDS = ["古籍编号", "调阅人", "调阅目的", "借出日期", "预计归还", "审批人", "状态"]
    REQUIRED_FIELDS = ["古籍编号", "调阅人", "调阅目的"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {
        "提交确认": "待确认",
        "提交调阅单": "已确认",
        "预约受理": "待确认",
        "确认实际借出": "已确认",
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
        book_id = str(values.get("古籍编号", "")).strip()
        if book_id:
            book_rows = [r for r in store.rows("book") if str(r.get("馆藏编号", "")) == book_id]
            if not book_rows:
                return None, [f"古籍编号 {book_id} 在古籍登记中未找到，请先登记古籍"]
        # 验证预计归还不早于借出日期
        lend_date = str(values.get("借出日期", "")).strip()
        return_date = str(values.get("预计归还", "")).strip()
        if lend_date and return_date:
            try:
                ld = datetime.strptime(lend_date, "%Y-%m-%d")
                rd = datetime.strptime(return_date, "%Y-%m-%d")
                if rd < ld:
                    return None, [f"预计归还 {return_date} 早于借出日期 {lend_date}"]
            except ValueError:
                pass

        rows = store.rows(self.MODULE)
        entry = {"id": max((int(row.get("id", 0)) for row in rows), default=0) + 1}
        entry.update({field: values.get(field) for field in self.LIST_FIELDS})
        # 允许实物时间线带入窗口字段
        for key in ("开始时间", "结束时间", "预约编号", "提交编号", "回执编号"):
            if values.get(key) not in (None, ""):
                entry[key] = values.get(key)
        entry["status"] = self.STATUS_ORDER[0]
        entry["pending"] = True
        entry["abnormal"] = False
        entry["实际借出"] = False
        rows.append(entry)
        return entry, []

    # ------------------------------------------------------------------ 时间线

    def lend_timeline(
        self,
        *,
        book_id: str | None = None,
        period: str | None = None,
        start: str | None = None,
        end: str | None = None,
        include_inactive: bool = False,
    ) -> list[dict[str, Any]]:
        """返回调阅时间线。

        保持按借出/申请时间**降序**返回（近的在前）；没有时间的记录排在最后
        （原实现把空日期当 "9999" 会顶到最前，属排序缺陷，这里修正）。
        支持按古籍、申请期间筛选，期间语义为左闭右开，边界相接、没有交叠的
        申请会同时出现。
        """
        rows = list(store.rows(self.MODULE))
        if book_id and str(book_id).strip():
            wanted = str(book_id).strip()
            rows = [r for r in rows if str(r.get("古籍编号", "")) == wanted]
        if not include_inactive:
            rows = [r for r in rows if r.get("status") != "已撤回"]

        period_start, period_end = self._parse_period(period, start, end)
        if period_start or period_end:
            kept = []
            for row in rows:
                row_start, row_end = self._timeline_interval(row)
                if scheduling.overlaps(period_start, period_end, row_start, row_end):
                    kept.append(row)
            rows = kept

        timeline = []
        for r in rows:
            timeline.append(self._timeline_row(r))
        # 按窗口开始时间降序；没有时间的记录固定排在最后（原实现会误顶到最前）
        timeline.sort(key=lambda x: (x["_sort"] != "", x["_sort"]), reverse=True)
        for item in timeline:
            item.pop("_sort", None)
        return timeline

    def _timeline_interval(self, row: dict[str, Any]) -> tuple[datetime | None, datetime | None]:
        return scheduling.lend_interval(row)

    def _timeline_row(self, row: dict[str, Any]) -> dict[str, Any]:
        start, end = self._timeline_interval(row)
        actual = scheduling.lend_actual_borrowed(row)
        receipt = row.get("回执")
        return {
            "id": row["id"],
            "古籍编号": row.get("古籍编号"),
            "调阅人": row.get("调阅人"),
            "借出日期": row.get("借出日期"),
            "预计归还": row.get("预计归还"),
            "开始时间": start.strftime("%Y-%m-%d %H:%M") if start else "",
            "结束时间": end.strftime("%Y-%m-%d %H:%M") if end else "",
            "窗口": scheduling.interval_display(start, end),
            "状态": row.get("状态"),
            "记录状态": row.get("status"),
            "调阅目的": row.get("调阅目的"),
            "预约编号": row.get("预约编号") or row.get("回执编号") or "",
            "回执编号": (
                receipt.get("回执编号") if isinstance(receipt, dict) else row.get("回执编号")
            ) or "",
            "回执": receipt if isinstance(receipt, dict) else None,
            # 只有实际借出才显示为已借出；待办理的预约不能冒充借出
            "实际借出": actual,
            "实际借出时间": row.get("实际借出时间") or "",
            "已借出": actual,
            "在库": not actual,
            "_sort": start.strftime("%Y-%m-%d %H:%M") if start else "",
        }

    def _parse_period(
        self, period: str | None, start: str | None, end: str | None,
    ) -> tuple[datetime | None, datetime | None]:
        if period:
            return scheduling.parse_interval(
                {"期间": period},
                range_keys=("期间",),
                date_keys=(),
            )
        return (
            scheduling.parse_datetime(start),
            scheduling.parse_datetime(end, end_of_day=True),
        )

    def book_windows(self, book_id: str) -> dict[str, Any]:
        """馆员按古籍定位所有可约窗口的占用视图。"""
        book_id = str(book_id or "").strip()
        lend_occupancies = scheduling.lend_occupancies(book_id)
        jobs = scheduling.restore_occupancies(book_id)
        return {
            "古籍编号": book_id,
            "借出": [scheduling.public_occupancy(item) for item in lend_occupancies],
            "工序": [scheduling.public_occupancy(item) for item in jobs],
            "占用": [
                scheduling.public_occupancy(item)
                for item in scheduling.book_occupancies(book_id)
            ],
        }

    def available_windows(
        self, book_id: str, *, period: str | None = None,
        start: str | None = None, end: str | None = None,
    ) -> dict[str, Any]:
        """馆员按古籍 + 申请期间定位可约窗口：只看该册占用切出的空档。"""
        book_id = str(book_id or "").strip()
        if not book_id:
            return {"ok": False, "message": "请指定要定位的具體古籍编号", "available": False}
        window_start, window_end = self._parse_period(period, start, end)
        if not window_start or not window_end:
            return {
                "ok": False,
                "message": "请提供要定位的申请期间，例如 2026-12-06 09:00~11:00",
                "available": False,
            }
        check = scheduling.check_window(book_id, window_start, window_end)
        check["ok"] = True
        check["book_windows"] = self.book_windows(book_id)
        return check

    # ------------------------------------------------------------------ 预约窗口回执

    def reserve_window(self, values: dict[str, Any]) -> dict[str, Any]:
        """申请人在时间线选定区间后生成预约窗口回执。

        幂等：同一份申请（相同申请编号，或相同古籍+调阅人+目的+区间）重复提交、重试、
        或查询刷新后再次提交，都只会占用一次、只返回同一张回执。
        """
        with store.edit(self.MODULE):
            return self._reserve_window(values)

    def _reserve_window(self, values: dict[str, Any]) -> dict[str, Any]:
        book_id = str(values.get("古籍编号", "")).strip()
        applicant = str(values.get("调阅人", "")).strip()
        purpose = str(values.get("调阅目的", "")).strip()
        missing = [
            label
            for label, value in (("古籍编号", book_id), ("调阅人", applicant), ("调阅目的", purpose))
            if not value
        ]
        if missing:
            return {"ok": False, "message": f"缺少必填字段：{'、'.join(missing)}"}

        book_rows = [r for r in store.rows("book") if str(r.get("馆藏编号", "")) == book_id]
        if not book_rows:
            return {
                "ok": False,
                "message": f"古籍编号 {book_id} 在古籍登记中未找到，不能为该册预约窗口",
            }

        start, end = scheduling.parse_interval(
            values,
            start_keys=scheduling.LEND_START_KEYS,
            end_keys=scheduling.LEND_END_KEYS,
            range_keys=scheduling.LEND_RANGE_KEYS,
            date_keys=scheduling.LEND_DATE_KEYS,
            duration_keys=("预计时长",),
            default_hours=2,
        )
        if not start or not end:
            return {
                "ok": False,
                "message": "请提供完整的申请期间，例如 2026-12-06 09:00~11:00",
            }
        if end <= start:
            return {"ok": False, "message": "申请期间的结束时间必须晚于开始时间"}

        key = scheduling.reservation_key(
            values,
            book_id=book_id,
            applicant=applicant,
            purpose=purpose,
            start=start,
            end=end,
        )

        # 幂等重放：先找同一申请键，命中就原样返回旧回执，不新增占用。
        rows = store.rows(self.MODULE)
        for row in rows:
            if row.get("_申请键") == key:
                receipt = row.get("回执")
                if isinstance(receipt, dict) and receipt.get("回执编号"):
                    return {
                        "ok": True,
                        "message": "该申请已有预约受理回执，未重复占用窗口",
                        "duplicated": True,
                        "entry": row,
                        "receipt": receipt,
                        "回执": receipt,
                        "occupancies": self._window_occupancies(
                            book_id, exclude_key=key,
                        ),
                    }
        # 兼容「首次用自动键、重试时补了申请编号」等键不同但实质同一份申请的情况：
        # 同册 + 同调阅人 + 同目的 + 同窗口，已受理的不再建第二张回执。
        for row in rows:
            receipt = row.get("回执")
            if not isinstance(receipt, dict) or not receipt.get("回执编号"):
                continue
            if (
                str(row.get("古籍编号")) == book_id
                and str(row.get("调阅人")) == applicant
                and str(row.get("调阅目的")) == purpose
                and receipt.get("窗口开始") == scheduling.display(start)
                and receipt.get("窗口结束") == scheduling.display(end)
            ):
                return {
                    "ok": True,
                    "message": "该申请已有预约受理回执，未重复占用窗口",
                    "duplicated": True,
                    "entry": row,
                    "receipt": receipt,
                    "回执": receipt,
                    "occupancies": self._window_occupancies(
                        book_id, exclude_key=row.get("_申请键") or "",
                    ),
                }

        # 回执带入的调阅单优先复用同一册已有草稿，避免重复建单
        carried_raw = values.get("调阅单id") or values.get("来源调阅单")
        carried_id: int | None = None
        if carried_raw not in (None, ""):
            try:
                carried_id = int(carried_raw)
            except (TypeError, ValueError):
                return {
                    "ok": False,
                    "message": f"调阅单编号 {carried_raw!r} 不是有效的整数编号",
                }
        # 核对时排除同一申请键自己的占用（重试场景下也不与自己冲突）
        window_check = scheduling.check_window(
            book_id, start, end, exclude_receipt_key=key,
        )

        receipt_no = scheduling.next_receipt_no(rows)
        receipt = {
            "回执编号": receipt_no,
            "申请键": key,
            "古籍编号": book_id,
            "调阅人": applicant,
            "调阅目的": purpose,
            "窗口开始": scheduling.display(start),
            "窗口结束": scheduling.display(end),
            "申请期间": scheduling.interval_display(start, end),
            "受理状态": "已受理待办理",
            "实际借出": False,
            "确认实际借出": False,
            "工序安排": scheduling.book_schedule(book_id, window=(start, end)),
            "原占用": window_check["占用"],
            "冲突": window_check["冲突"],
            "可办理": window_check["available"],
            "核对": window_check,
        }

        target = None
        if carried_id is not None:
            target = next((r for r in rows if r.get("id") == carried_id), None)
            if target is None:
                return {
                    "ok": False,
                    "message": f"调阅单 {carried_id} 不存在，不能带入预约窗口回执",
                }
            if str(target.get("古籍编号", "")) == book_id and target.get("_申请键"):
                existing = target.get("回执")
                if isinstance(existing, dict) and existing.get("回执编号"):
                    return {
                        "ok": True,
                        "message": "调阅单已带入该申请的回执，未重复占用窗口",
                        "duplicated": True,
                        "entry": target,
                        "receipt": existing,
                        "回执": existing,
                        "occupancies": self._window_occupancies(
                            book_id, exclude_key=target.get("_申请键") or "",
                        ),
                    }

        if target is None:
            # 从窗口回执带入调阅单
            entry = {
                "id": max((int(row.get("id", 0)) for row in rows), default=0) + 1,
                "古籍编号": book_id,
                "调阅人": applicant,
                "调阅目的": purpose,
                "借出日期": start.strftime("%Y-%m-%d"),
                "预计归还": end.strftime("%Y-%m-%d"),
                "审批人": values.get("审批人") or "",
                "状态": "已受理待办理",
                "开始时间": scheduling.display(start),
                "结束时间": scheduling.display(end),
                "预约编号": receipt_no,
                "回执编号": receipt_no,
                "status": "待确认",
                "pending": True,
                "abnormal": False,
                "实际借出": False,
            }
            rows.append(entry)
            target = entry
        else:
            target["开始时间"] = scheduling.display(start)
            target["结束时间"] = scheduling.display(end)
            target["借出日期"] = start.strftime("%Y-%m-%d")
            target["预计归还"] = end.strftime("%Y-%m-%d")
            target["预约编号"] = receipt_no
            target["回执编号"] = receipt_no
            target["状态"] = "已受理待办理"
            target["status"] = "待确认"
            target["pending"] = True
            target["实际借出"] = bool(target.get("实际借出"))

        target["_申请键"] = key
        target["_回执序号"] = int(receipt_no.split("-")[-1])
        target["回执"] = receipt
        target["预约窗口"] = receipt
        target["工序安排"] = receipt["工序安排"]

        conflict_note = ""
        if receipt["冲突"]:
            conflict_note = "；注意：" + receipt["核对"]["message"]
        return {
            "ok": True,
            "message": (
                f"预约窗口 {receipt_no} 已受理（{receipt['申请期间']}），"
                "尚未实际借出，请凭回执办理" + conflict_note
            ),
            "entry": target,
            "receipt": receipt,
            "回执": receipt,
            "occupancies": self._window_occupancies(book_id, exclude_key=key),
        }

    def _window_occupancies(
        self, book_id: str, *, exclude_key: str | None = None,
    ) -> list[dict[str, Any]]:
        return [
            scheduling.public_occupancy(item)
            for item in scheduling.book_occupancies(
                book_id, exclude_receipt_key=exclude_key,
            )
        ]

    def check_window(
        self,
        values: dict[str, Any],
        *,
        receipt_id: str | None = None,
    ) -> dict[str, Any]:
        """按具体古籍核对窗口：借出、预计归还、工序占用期间。"""
        book_id = str(values.get("古籍编号", "")).strip()
        if not book_id and receipt_id:
            receipt = scheduling.find_receipt(store.rows(self.MODULE), receipt_id)
            if receipt:
                book_id = str(receipt.get("古籍编号", ""))
                values = {**receipt, **values}
        if not book_id:
            return {"ok": False, "message": "请指定要核对的具体古籍编号", "available": False}

        start, end = scheduling.parse_interval(
            values,
            start_keys=scheduling.LEND_START_KEYS + ("窗口开始",),
            end_keys=scheduling.LEND_END_KEYS + ("窗口结束",),
            range_keys=scheduling.LEND_RANGE_KEYS + ("申请期间", "窗口"),
            date_keys=scheduling.LEND_DATE_KEYS,
            duration_keys=("预计时长",),
            default_hours=2,
        )
        if not start or not end:
            return {
                "ok": False,
                "message": "请提供完整的窗口，例如 2026-12-06 09:00~11:00",
                "available": False,
            }
        receipt = None
        if receipt_id:
            receipt = scheduling.find_receipt(store.rows(self.MODULE), receipt_id)
        result = scheduling.check_window(
            book_id,
            start,
            end,
            exclude_receipt_key=(receipt or {}).get("申请键"),
        )
        result["ok"] = True
        result["回执"] = receipt
        result["工序"] = scheduling.book_schedule(book_id, window=(start, end))
        return result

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

        if action == "确认实际借出":
            return self._confirm_actual_borrow(entry, values=values or {})

        if action == "撤回记录":
            if entry.get("实际借出"):
                # 实际借出是事实，撤回申请也不能抹掉；改为保留事实并提示走归还流程
                entry["状态"] = "已撤回"
                entry["status"] = "已撤回"
                entry["pending"] = False
                entry["abnormal"] = True
                return (
                    entry,
                    "调阅申请已撤回；该册已实际借出的事实保留，请按归还流程办理",
                )
            entry["状态"] = "已撤回"
            entry["status"] = "已撤回"
            entry["pending"] = False
            entry["abnormal"] = True
            return entry, f"{self.ENTITY}已撤回记录"

        target = self.ACTION_RULES.get(action)
        if target is not None:
            if entry.get("实际借出") and action in ("提交确认", "提交调阅单"):
                entry["status"] = "已确认"
                entry["pending"] = False
                return (
                    entry,
                    "该册已实际借出，申请状态保持已确认，实际借出事实未被改写",
                )
            entry["status"] = target
            entry["pending"] = target not in ("已确认", self.STATUS_ORDER[-1])
            entry["abnormal"] = False
            if action == "提交调阅单":
                entry["状态"] = "已确认"
            return entry, f"{self.ENTITY}已{action}"

        return None, f"动作「{action}」不属于{self.MODULE}可执行范围"

    def _confirm_actual_borrow(
        self, entry: dict[str, Any], *, values: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        book_id = str(entry.get("古籍编号", ""))
        start, end = scheduling.lend_interval({**entry, **(values or {})})
        # 已有事实：不重复确认
        if entry.get("实际借出"):
            return (
                entry,
                f"该册已于 {entry.get('实际借出时间') or '此前'} 确认实际借出，未重复登记",
            )
        if not start or not end:
            return None, "缺少预约窗口时间，无法核对实际借出"
        # 核对同册其他预约/工序，排除自己
        others = scheduling.book_occupancies(
            book_id,
            exclude_lend_id=entry.get("id"),
            exclude_receipt_key=entry.get("_申请键"),
        )
        conflicts = [
            item for item in others
            if scheduling.overlaps(start, end, item["_start"], item["_end"])
        ]
        if conflicts:
            details = "；".join(scheduling.conflict_description(item) for item in conflicts)
            return (
                None,
                f"窗口与同一册 {book_id} 的其他占用冲突，暂不能确认实际借出：{details}。"
                "请凭原回执核对后重新办理。",
            )
        entry["实际借出"] = True
        entry["实际借出时间"] = scheduling.display(start)
        entry["状态"] = "在借中"
        entry["status"] = "已确认"
        entry["pending"] = False
        receipt = entry.get("回执")
        if isinstance(receipt, dict):
            receipt["实际借出"] = True
            receipt["确认实际借出"] = True
            receipt["受理状态"] = "已实际借出"
        return entry, f"{self.ENTITY}已确认实际借出（{scheduling.display(start)} 起）"

    # ------------------------------------------------------------------ 快照

    def domain_snapshot(self) -> dict[str, Any]:
        rows = store.rows(self.MODULE)
        by_status = {
            status: sum(1 for row in rows if row.get("status") == status)
            for status in self.STATUS_ORDER
        }
        book_ids = set(str(r.get("古籍编号", "")) for r in rows)
        storage_rows = store.rows("storage")
        return {
            "module": self.MODULE, "entity": self.ENTITY,
            "artifact": f"{self.ENTITY}状态记录", "count": len(rows),
            "by_status": by_status, "abnormal": sum(1 for r in rows if r.get("abnormal")),
            "unique_books_lent": len(book_ids),
            "storage_locations": len(storage_rows),
            "actual_borrowed": sum(1 for r in rows if scheduling.lend_actual_borrowed(r)),
            "pending_reservations": sum(
                1 for r in rows
                if not scheduling.lend_actual_borrowed(r) and r.get("回执")
            ),
            "timeline": self.lend_timeline()[:10],
        }
