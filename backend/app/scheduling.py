"""借出与修复排期核验。

这里集中放时间解析、区间重叠、同册占用和冲突判定，供调阅、修复两个领域服务复用，
避免两边各写一套判断后口径不一致。

几条硬约束：

* 占用只按**具体古籍**核对。别的书即使在同一时段空着，也不能拿来替代被选中的那一册。
* 区间采用左闭右开语义：``a < d`` 且 ``c < b`` 才算交叠。因此 8:00-9:00 与 9:00-11:00
  边界相接、没有交叠，允许继续核对。
* 已经确认的实际借出是事实，单独记在调阅单上；排期怎么改都不会回写、覆盖这个事实。
* 只有实际借出（或历史数据里明确写着「在借中」）才算已借出；尚未办理的预约不能显示成已借出。
"""
from __future__ import annotations

from datetime import date, datetime, time, timedelta
import hashlib
import re
from typing import Any

from app.store import store

# 调阅单里表示时间窗口的字段（新数据写「开始时间/结束时间」）
LEND_START_KEYS = (
    "开始时间", "预约开始", "申请开始", "调阅开始", "借出时间", "借出日期",
)
LEND_END_KEYS = (
    "结束时间", "预约结束", "申请结束", "调阅结束", "预计归还时间", "预计归还",
)
LEND_RANGE_KEYS = (
    "申请期间", "预约期间", "调阅期间", "时间段", "时间区间", "窗口", "预约窗口", "期间",
)
LEND_DATE_KEYS = ("申请日期", "日期", "借出日期")

# 修复单里表示工序占用期间的字段
RESTORE_START_KEYS = ("占用开始", "开始时间", "排期开始", "开始日期")
RESTORE_END_KEYS = ("占用结束", "结束时间", "排期结束")
RESTORE_RANGE_KEYS = ("占用期间", "工序期间", "排期", "工序占用", "期间")
RESTORE_DATE_KEYS = ("开始日期",)
RESTORE_DURATION_KEYS = ("预计工时", "工时")

# 只保留仍在排期中的记录参与占用计算（草稿默认不算，除非有回执/显式窗口）
LEND_INACTIVE_STATUSES = {"草稿", "已撤回"}

_END_OF_DAY_FORMATS = {"%Y-%m-%d", "%Y/%m/%d", "%Y%m%d"}
_DATETIME_FORMATS = (
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%d %H:%M",
    "%Y-%m-%dT%H:%M:%S",
    "%Y-%m-%dT%H:%M",
    "%Y/%m/%d %H:%M",
    "%Y/%m/%d %H:%M:%S",
    "%Y-%m-%d",
    "%Y/%m/%d",
    "%Y%m%d",
)


# --------------------------------------------------------------------------- 时间解析


def _text(value: Any) -> str:
    return str(value or "").strip().replace("：", ":").replace("～", "~").replace("—", "-")


def parse_datetime(
    value: Any,
    *,
    end_of_day: bool = False,
    anchor_date: date | None = None,
) -> datetime | None:
    """解析常见日期/时间写法；纯日期可用 ``end_of_day`` 取当天末尾。"""
    if isinstance(value, datetime):
        return value
    if isinstance(value, date):
        return datetime.combine(value, time(23, 59, 59) if end_of_day else time(0, 0))
    text = _text(value)
    if not text:
        return None
    for fmt in _DATETIME_FORMATS:
        try:
            parsed = datetime.strptime(text, fmt)
        except ValueError:
            continue
        if fmt in _END_OF_DAY_FORMATS and end_of_day:
            parsed = parsed.replace(hour=23, minute=59, second=59)
        return parsed
    # 只有「9:00」「09:30:00」时，落到锚定日期（默认今天）
    match = re.fullmatch(r"(\d{1,2}):(\d{2})(?::(\d{2}))?", text)
    if match:
        base = anchor_date or datetime.now().date()
        return datetime.combine(
            base,
            time(int(match.group(1)), int(match.group(2)), int(match.group(3) or 0)),
        )
    return None


def _first(values: dict[str, Any], keys: tuple[str, ...]) -> Any:
    for key in keys:
        value = values.get(key)
        if value not in (None, ""):
            return value
    return None


def _anchor_date(values: dict[str, Any], date_keys: tuple[str, ...]) -> date | None:
    value = _first(values, date_keys)
    parsed = parse_datetime(value)
    return parsed.date() if parsed else None


def parse_interval(
    values: dict[str, Any],
    *,
    start_keys: tuple[str, ...] = (),
    end_keys: tuple[str, ...] = (),
    range_keys: tuple[str, ...] = (),
    date_keys: tuple[str, ...] = (),
    duration_keys: tuple[str, ...] = (),
    default_hours: float | None = None,
) -> tuple[datetime | None, datetime | None]:
    """从一组字段里解析出区间。支持「开始+结束」或「开始~结束」两种写法。"""
    anchor = _anchor_date(values, date_keys)
    start: datetime | None = None
    end: datetime | None = None

    range_value = _first(values, range_keys)
    if range_value:
        parts = [
            part for part in re.split(r"\s*(?:~|至|到)\s*", _text(range_value)) if part
        ]
        if parts:
            start = parse_datetime(parts[0], anchor_date=anchor)
        if len(parts) >= 2:
            end = parse_datetime(
                parts[1],
                end_of_day=True,
                anchor_date=start.date() if start else anchor,
            )

    if start is None:
        start = parse_datetime(
            _first(values, start_keys),
            anchor_date=anchor,
        )
    if end is None:
        end = parse_datetime(
            _first(values, end_keys),
            end_of_day=True,
            anchor_date=start.date() if start else anchor,
        )

    if start is not None and end is None:
        duration = _first(values, duration_keys)
        hours: float | None = None
        if duration is not None:
            try:
                hours = float(str(duration).strip().rstrip("hH小时"))
            except ValueError:
                hours = None
        if hours is None:
            hours = default_hours
        if hours:
            end = start + timedelta(hours=hours)

    return start, end


def iso(value: datetime | None) -> str:
    return value.strftime("%Y-%m-%d %H:%M") if value else ""


def display(value: datetime | None) -> str:
    return value.strftime("%Y-%m-%d %H:%M") if value else ""


def hhmm(value: datetime | None) -> str:
    return value.strftime("%H:%M") if value else ""


def interval_display(start: datetime | None, end: datetime | None) -> str:
    if not start or not end:
        return ""
    if start.date() == end.date():
        return f"{start.strftime('%Y-%m-%d')} {hhmm(start)}~{hhmm(end)}"
    return f"{display(start)}~{display(end)}"


def overlaps(
    a_start: datetime | None,
    a_end: datetime | None,
    b_start: datetime | None,
    b_end: datetime | None,
) -> bool:
    """左闭右开：边界相接（a_end == b_start）不算交叠。"""
    if not all((a_start, a_end, b_start, b_end)):
        return False
    return a_start < b_end and b_start < a_end


# --------------------------------------------------------------------------- 申请键 / 回执号

def reservation_key(
    values: dict[str, Any],
    *,
    book_id: str,
    applicant: str,
    purpose: str,
    start: datetime,
    end: datetime,
) -> str:
    """同一份申请重试时必须落到同一个键上，确保只占用一次。"""
    explicit = _first(
        values,
        (
            "申请编号", "申请单号", "预约申请编号", "request_id", "requestId", "回执编号",
        ),
    )
    if explicit is not None:
        return f"explicit:{_text(explicit)}"
    basis = "|".join((book_id, applicant, purpose, iso(start), iso(end)))
    return "auto:" + hashlib.sha1(basis.encode("utf-8")).hexdigest()[:16]


def next_receipt_no(rows: list[dict[str, Any]]) -> str:
    numbers = [0]
    for row in rows:
        value = row.get("_回执序号")
        if isinstance(value, int):
            numbers.append(value)
        receipt = row.get("回执")
        if isinstance(receipt, dict):
            match = re.fullmatch(r"RV-(\d+)", str(receipt.get("回执编号", "")))
            if match:
                numbers.append(int(match.group(1)))
    return f"RV-{max(numbers) + 1:04d}"


def find_receipt(rows: list[dict[str, Any]], receipt_id: str) -> dict[str, Any] | None:
    for row in rows:
        receipt = row.get("回执")
        if isinstance(receipt, dict) and str(receipt.get("回执编号")) == str(receipt_id):
            return receipt
        if str(row.get("回执编号")) == str(receipt_id) and isinstance(receipt, dict):
            return receipt
    return None


# --------------------------------------------------------------------------- 占用计算


def lend_actual_borrowed(row: dict[str, Any]) -> bool:
    """实际借出是事实字段；历史「在借中」同样视为已实际借出。"""
    if bool(row.get("实际借出")):
        return True
    if row.get("实际借出时间"):
        return True
    return str(row.get("状态") or "") == "在借中"


def lend_interval(row: dict[str, Any]) -> tuple[datetime | None, datetime | None]:
    start = parse_datetime(row.get("开始时间"))
    end = parse_datetime(row.get("结束时间"))
    if start is None:
        start = parse_datetime(row.get("借出日期"))
    if end is None:
        end = parse_datetime(row.get("预计归还"), end_of_day=True)

    if lend_actual_borrowed(row):
        actual_start = parse_datetime(row.get("实际借出时间"))
        if actual_start is not None:
            start = actual_start
        elif start is None:
            start = parse_datetime(row.get("借出日期"))
        actual_end = parse_datetime(row.get("实际归还时间"))
        return_end = parse_datetime(row.get("预计归还"), end_of_day=True)
        end = actual_end or return_end or end
        if start is not None and end is None:
            # 有借出事实却没有归还日期：视为持续占用，避免被误判为空档
            end = start + timedelta(days=3650)
    return start, end


def restore_interval(row: dict[str, Any]) -> tuple[datetime | None, datetime | None]:
    return parse_interval(
        row,
        start_keys=RESTORE_START_KEYS,
        end_keys=RESTORE_END_KEYS,
        range_keys=RESTORE_RANGE_KEYS,
        date_keys=RESTORE_DATE_KEYS,
        duration_keys=RESTORE_DURATION_KEYS,
        default_hours=8,
    )


def _occupancy(
    *,
    kind: str,
    row: dict[str, Any],
    start: datetime,
    end: datetime,
    actual: bool,
    source: str,
) -> dict[str, Any]:
    book_id = str(row.get("古籍编号", ""))
    if kind == "调阅":
        who = row.get("调阅人") or ""
        description = row.get("调阅目的") or ""
        status = row.get("状态") or row.get("status") or ""
    else:
        who = row.get("修复师") or ""
        description = row.get("损坏描述") or ""
        status = row.get("当前状态") or row.get("status") or ""
    return {
        "类型": kind,
        "id": row.get("id"),
        "记录编号": row.get("id"),
        "古籍编号": book_id,
        "占用开始": display(start),
        "占用结束": display(end),
        "开始": display(start),
        "结束": display(end),
        "实际": actual,
        "状态": status,
        "经办人": who,
        "说明": description,
        "来源": source,
        "申请键": row.get("_申请键") or "",
        "预约编号": row.get("预约编号") or row.get("回执编号") or "",
        "回执编号": (
            (row.get("回执") or {}).get("回执编号")
            if isinstance(row.get("回执"), dict)
            else row.get("回执编号") or ""
        ),
        "受理状态": (row.get("回执") or {}).get("受理状态")
        if isinstance(row.get("回执"), dict)
        else "",
        "_start": start,
        "_end": end,
    }


def public_occupancy(occupancy: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in occupancy.items() if not key.startswith("_")}


def _has_schedule(row: dict[str, Any]) -> bool:
    return any(
        row.get(key) not in (None, "")
        for key in (
            "开始时间", "结束时间", "占用开始", "占用结束", "占用期间", "预约编号",
            "回执编号", "期间", "申请期间", "排期",
        )
    )


def lend_occupancies(
    book_id: str,
    *,
    exclude_id: int | None = None,
) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for row in store.rows("lend"):
        if str(row.get("古籍编号", "")) != str(book_id):
            continue
        if exclude_id is not None and row.get("id") == exclude_id:
            continue
        if str(row.get("status")) in LEND_INACTIVE_STATUSES:
            # 已撤回的预约不再占用；但已实际借出的事实不因撤回而消失
            if str(row.get("status")) == "已撤回" and not lend_actual_borrowed(row):
                continue
            if not lend_actual_borrowed(row) and not (
                row.get("预约编号") or row.get("回执编号") or row.get("回执")
            ):
                continue
        start, end = lend_interval(row)
        if not start or not end:
            continue
        actual = lend_actual_borrowed(row)
        if actual:
            source = "实际借出"
        elif row.get("预约编号") or row.get("开始时间") or row.get("回执"):
            source = "预约窗口"
        else:
            source = "借出登记"
        result.append(
            _occupancy(
                kind="调阅", row=row, start=start, end=end, actual=actual, source=source,
            )
        )
    return result


def restore_occupancies(
    book_id: str,
    *,
    exclude_id: int | None = None,
) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for row in store.rows("restore"):
        if str(row.get("古籍编号", "")) != str(book_id):
            continue
        if exclude_id is not None and row.get("id") == exclude_id:
            continue
        status = str(row.get("status"))
        if status == "已撤回":
            continue
        if status == "草稿" and not _has_schedule(row) and not row.get("实际开工"):
            continue
        start, end = restore_interval(row)
        if not start or not end:
            continue
        actual = bool(row.get("实际开工")) or bool(row.get("实际开工时间"))
        result.append(
            _occupancy(
                kind="工序", row=row, start=start, end=end, actual=actual,
                source="实际开工" if actual else "工序占用",
            )
        )
    return result


def book_occupancies(
    book_id: str,
    *,
    exclude_lend_id: int | None = None,
    exclude_restore_id: int | None = None,
    exclude_receipt_key: str | None = None,
) -> list[dict[str, Any]]:
    """按具体古籍汇总占用；不同册的数据在这里就被过滤掉。"""
    combined = lend_occupancies(book_id, exclude_id=exclude_lend_id)
    if exclude_receipt_key:
        combined = [
            item for item in combined
            if str(item.get("申请键")) != exclude_receipt_key
        ]
    combined.extend(restore_occupancies(book_id, exclude_id=exclude_restore_id))
    combined.sort(key=lambda item: (item["_start"], 0 if item["类型"] == "调阅" else 1))
    return combined


def conflict_description(occupancy: dict[str, Any]) -> str:
    kind = occupancy["类型"]
    if kind == "调阅":
        if occupancy["实际"]:
            return (
                f"调阅单 {occupancy['id']}（{occupancy['经办人']}）实际借出占用"
                f" {occupancy['占用开始']}~{occupancy['占用结束']}"
            )
        receipt = occupancy.get("回执编号") or occupancy.get("预约编号")
        extra = f"，回执 {receipt}" if receipt else ""
        return (
            f"调阅单 {occupancy['id']}（{occupancy['经办人']}）预约窗口占用"
            f" {occupancy['占用开始']}~{occupancy['占用结束']}{extra}"
        )
    receipt = occupancy.get("回执编号")
    extra = f"，关联回执 {receipt}" if receipt else ""
    return (
        f"修复单 {occupancy['id']}（{occupancy['经办人']}）工序占用"
        f" {occupancy['占用开始']}~{occupancy['占用结束']}{extra}"
    )


def check_window(
    book_id: str,
    start: datetime | None,
    end: datetime | None,
    *,
    exclude_lend_id: int | None = None,
    exclude_restore_id: int | None = None,
    exclude_receipt_key: str | None = None,
) -> dict[str, Any]:
    """核对某个具体古籍在给定窗口内的占用；返回可直接序列化的结果。"""
    occupancies = book_occupancies(
        book_id,
        exclude_lend_id=exclude_lend_id,
        exclude_restore_id=exclude_restore_id,
        exclude_receipt_key=exclude_receipt_key,
    )
    conflicts: list[dict[str, Any]] = []
    for occupancy in occupancies:
        if overlaps(start, end, occupancy["_start"], occupancy["_end"]):
            public = public_occupancy(occupancy)
            public["说明文字"] = conflict_description(occupancy)
            conflicts.append(public)
    return {
        "古籍编号": str(book_id),
        "预约窗口": {
            "开始": display(start),
            "结束": display(end),
            "日期": start.strftime("%Y-%m-%d") if start else "",
            "时段": f"{hhmm(start)}~{hhmm(end)}" if start and end else "",
            "显示": interval_display(start, end),
        },
        "available": not conflicts,
        "可办理": not conflicts,
        "冲突": conflicts,
        "占用": [public_occupancy(item) for item in occupancies],
        "conflicts": conflicts,
        "occupancies": [public_occupancy(item) for item in occupancies],
        "free_windows": free_windows(occupancies, start, end),
        "message": (
            "窗口可用，可继续核对"
            if not conflicts
            else "窗口与同一册的占用冲突：" + "；".join(
                item["说明文字"] for item in conflicts
            )
        ),
    }


def free_windows(
    occupancies: list[dict[str, Any]],
    start: datetime | None,
    end: datetime | None,
) -> list[dict[str, str]]:
    """在给定窗口内按该册占用切出可约空档；另一册的空档不会出现在这里。"""
    if not start or not end:
        return []
    ordered = sorted(
        [
            item for item in occupancies
            if item["_start"] < end and start < item["_end"]
        ],
        key=lambda item: item["_start"],
    )
    windows: list[dict[str, str]] = []
    cursor = start
    for item in ordered:
        if item["_start"] > cursor:
            windows.append({"开始": display(cursor), "结束": display(item["_start"])})
        cursor = max(cursor, item["_end"])
    if cursor < end:
        windows.append({"开始": display(cursor), "结束": display(end)})
    return windows


def book_schedule(book_id: str, *, window: tuple[datetime, datetime] | None = None) -> list[dict[str, Any]]:
    """列出影响该册办理的工序安排，并标出与给定窗口是否冲突。"""
    start, end = window if window else (None, None)
    result = []
    for occupancy in restore_occupancies(book_id):
        public = public_occupancy(occupancy)
        public["冲突"] = bool(overlaps(start, end, occupancy["_start"], occupancy["_end"]))
        if public["冲突"]:
            public["核对说明"] = (
                f"工序 {public['占用开始']}~{public['占用结束']} 与本次窗口重叠，"
                "需要与修复师核对实际开工安排"
            )
        result.append(public)
    return result


def currently_lent(book_id: str, *, at: datetime | None = None) -> dict[str, Any] | None:
    """返回当前仍在借出中的占用（用于阻止「在库开工」）。"""
    moment = at or datetime.now()
    for occupancy in lend_occupancies(book_id):
        if not occupancy["实际"]:
            continue
        if occupancy["_start"] <= moment <= occupancy["_end"]:
            return public_occupancy(occupancy)
    return None


def actual_borrow_conflicts(
    book_id: str, start: datetime | None, end: datetime | None,
) -> list[dict[str, Any]]:
    """与给定窗口重叠的实际借出事实（预约未办理的不算实际借出）。"""
    result = []
    for occupancy in lend_occupancies(book_id):
        if not occupancy["实际"]:
            continue
        if overlaps(start, end, occupancy["_start"], occupancy["_end"]):
            result.append(occupancy)
    return result


def conflict_board() -> list[dict[str, Any]]:
    """汇总同一册上两份待办之间的时间冲突，供两端经办人核对原回执。"""
    books = {str(row.get("古籍编号", "")) for row in store.rows("lend")}
    books.update(str(row.get("古籍编号", "")) for row in store.rows("restore"))
    rows: list[dict[str, Any]] = []
    for book_id in sorted(filter(None, books)):
        lends = lend_occupancies(book_id)
        jobs = restore_occupancies(book_id)
        for lend in lends:
            for job in jobs:
                if not overlaps(lend["_start"], lend["_end"], job["_start"], job["_end"]):
                    continue
                rows.append(
                    {
                        "古籍编号": book_id,
                        "调阅单": {
                            "id": lend["id"],
                            "调阅人": lend["经办人"],
                            "占用开始": lend["占用开始"],
                            "占用结束": lend["占用结束"],
                            "实际借出": lend["实际"],
                            "状态": lend["状态"],
                            "回执编号": lend.get("回执编号") or lend.get("预约编号"),
                            "说明文字": conflict_description(lend),
                        },
                        "修复单": {
                            "id": job["id"],
                            "修复师": job["经办人"],
                            "占用开始": job["占用开始"],
                            "占用结束": job["占用结束"],
                            "实际开工": job["实际"],
                            "状态": job["状态"],
                            "说明文字": conflict_description(job),
                        },
                        "冲突说明": f"{conflict_description(lend)}；{conflict_description(job)}",
                        "处理建议": (
                            "保留两份原申请及原回执，两位经办人按原回执核对后重新办理"
                            "实际借出或实际开工；不能仅删除其中原申请。"
                        ),
                    }
                )
    return rows
