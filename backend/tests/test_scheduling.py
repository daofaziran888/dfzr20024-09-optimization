"""调阅窗口 / 工序排期 / 实际借出的可靠性测试。"""
import copy
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import pytest

from app import scheduling
from app.services.lend import LendService
from app.services.restore import RestoreService
from app.seed import SEED_ROWS
from app.store import store

lend_svc = LendService()
restore_svc = RestoreService()


@pytest.fixture(autouse=True)
def clean_state():
    """每个用例把调阅、修复两个模块恢复成示例数据，避免用例间互相污染。"""
    with store.edit("lend"):
        rows = store.rows("lend")
        rows[:] = copy.deepcopy(SEED_ROWS["lend"])
    with store.edit("restore"):
        rows = store.rows("restore")
        rows[:] = copy.deepcopy(SEED_ROWS["restore"])
    yield


def _create_job(**values):
    entry, missing = restore_svc.create_entry({
        "古籍编号": "BK-0001", "损坏描述": "书口开裂", "修复方案": "补洞",
        "修复师": "张师傅", "开始日期": "2026-12-06",
        **values,
    })
    assert not missing
    return entry


def _reserve(**values):
    return lend_svc.reserve_window({
        "古籍编号": "BK-0001", "调阅人": "甲", "调阅目的": "版本校勘",
        **values,
    })


# --------------------------------------------------------------------------- 时间线查询


def test_lend_timeline_is_descending_and_filterable():
    timeline = lend_svc.lend_timeline()
    starts = [row["开始时间"] for row in timeline if row["开始时间"]]
    assert starts == sorted(starts, reverse=True)
    # 示例数据里 BK-0002 的 2026-08-20 晚于 BK-0001 的 2026-07-01
    assert timeline[0]["古籍编号"] == "BK-0002"

    only_book1 = lend_svc.lend_timeline(book_id="BK-0001")
    assert all(row["古籍编号"] == "BK-0001" for row in only_book1)
    assert not lend_svc.lend_timeline(book_id="BK-9999")


def test_lend_timeline_rows_without_window_sort_last():
    with store.edit("lend"):
        rows = store.rows("lend")
        rows.append({
            "id": 99, "古籍编号": "BK-0001", "调阅人": "无窗口", "调阅目的": "x",
            "status": "草稿", "pending": True, "abnormal": False,
        })
    timeline = lend_svc.lend_timeline()
    assert timeline[-1]["id"] == 99
    assert all(row.get("开始时间") for row in timeline[:-1])


def test_lend_timeline_period_keeps_contiguous_requests():
    """8:00-9:00 与 9:00-11:00 边界相接、无交叠，按 9:00-11:00 筛选应两者都出现。"""
    _create_job(占用开始="2026-12-06 08:00", 占用结束="2026-12-06 09:00")
    _reserve(开始时间="2026-12-06 09:00", 结束时间="2026-12-06 11:00")
    _reserve(调阅人="乙", 开始时间="2026-12-06 07:00", 结束时间="2026-12-06 08:00")

    window = lending = lend_svc.lend_timeline(book_id="BK-0001", start="2026-12-06 09:00",
                                              end="2026-12-06 10:00")
    ids = {row["id"] for row in window}
    reservation = next(
        row for row in lend_svc.lend_timeline(book_id="BK-0001")
        if row["调阅人"] == "甲"
    )
    assert reservation["id"] in ids
    # 7:00-8:00 与 9:00-10:00 不交叠，不应出现
    assert all(row["开始时间"] != "2026-12-06 07:00" for row in window)


# --------------------------------------------------------------------------- 同册占用 / 边界


def test_contiguous_boundary_is_not_a_conflict():
    _create_job(占用开始="2026-12-06 08:00", 占用结束="2026-12-06 09:00")
    result = scheduling.check_window(
        "BK-0001",
        *scheduling.parse_interval({"期间": "2026-12-06 09:00~11:00"}, range_keys=("期间",)),
    )
    assert result["available"] is True
    assert result["冲突"] == []


def test_other_book_gap_cannot_substitute_selected_book():
    """BK-0002 在 9-11 空着，但选的是 BK-0001，应仍然核对 BK-0001 的占用。"""
    _create_job(占用开始="2026-12-06 09:00", 占用结束="2026-12-06 11:00")
    bk1 = scheduling.check_window(
        "BK-0001",
        *scheduling.parse_interval({"期间": "2026-12-06 09:00~11:00"}, range_keys=("期间",)),
    )
    bk2 = scheduling.check_window(
        "BK-0002",
        *scheduling.parse_interval({"期间": "2026-12-06 09:00~11:00"}, range_keys=("期间",)),
    )
    assert bk1["available"] is False
    assert bk2["available"] is True
    assert bk1["古籍编号"] == "BK-0001"


# --------------------------------------------------------------------------- 预约回执


def test_reserve_window_creates_receipt_without_actual_borrow():
    result = _reserve(开始时间="2026-12-06 09:00", 结束时间="2026-12-06 11:00")
    assert result["ok"] is True
    receipt = result["receipt"]
    assert receipt["回执编号"].startswith("RV-")
    assert receipt["受理状态"] == "已受理待办理"
    assert receipt["实际借出"] is False
    entry = result["entry"]
    assert entry["实际借出"] is False
    assert any(row.get("回执") for row in store.rows("lend"))
    # 未实际借出的预约不能显示为已借出
    timeline = lend_svc.lend_timeline(book_id="BK-0001")
    reservation = next(row for row in timeline if row["调阅人"] == "甲")
    assert reservation["实际借出"] is False
    assert reservation["已借出"] is False


def test_reserve_retry_is_idempotent_even_after_refresh():
    first = _reserve(开始时间="2026-12-06 09:00", 结束时间="2026-12-06 11:00")
    count_before = len(store.rows("lend"))
    # 模拟刷新后重试：不带申请编号，仅凭相同古籍 + 人 + 目的 + 区间
    second = _reserve(开始时间="2026-12-06 09:00", 结束时间="2026-12-06 11:00")
    third = _reserve(
        开始时间="2026-12-06 09:00", 结束时间="2026-12-06 11:00", 申请编号="REQ-RETRY",
    )
    assert first["receipt"]["回执编号"] == second["receipt"]["回执编号"]
    assert second["duplicated"] is True
    assert third["duplicated"] is True
    assert len(store.rows("lend")) == count_before
    assert len({row.get("回执", {}).get("回执编号")
                for row in store.rows("lend") if row.get("回执")}) == 1


def test_reserve_rejects_unknown_book():
    result = lend_svc.reserve_window({
        "古籍编号": "BK-9999", "调阅人": "甲", "调阅目的": "x",
        "开始时间": "2026-12-06 09:00", "结束时间": "2026-12-06 11:00",
    })
    assert result["ok"] is False
    assert "未找到" in result["message"]


# --------------------------------------------------------------------------- 延期 / 冲突


def test_extend_to_10_conflicts_with_9_received_reservation():
    job = _create_job(占用开始="2026-12-06 08:00", 占用结束="2026-12-06 09:00")
    reservation = _reserve(开始时间="2026-12-06 09:00", 结束时间="2026-12-06 11:00")

    result = restore_svc.extend_schedule({"修复单id": job["id"], "占用结束": "2026-12-06 10:00"})

    assert result["ok"] is True
    assert result["conflicted"] is True
    conflict = result["conflicts"][0]
    assert conflict["类型"] == "调阅"
    assert conflict["回执编号"] == reservation["receipt"]["回执编号"]
    # 两份待办都保留，没有删除任何原申请
    assert store.find("restore", job["id"]) is not None
    assert store.find("lend", reservation["entry"]["id"]) is not None
    assert store.find("restore", job["id"])["占用结束"] == "2026-12-06 10:00"


def test_actual_borrow_is_blocked_while_job_occupies():
    job = _create_job(占用开始="2026-12-06 08:00", 占用结束="2026-12-06 10:00")
    reservation = _reserve(开始时间="2026-12-06 09:00", 结束时间="2026-12-06 11:00")

    entry, message = lend_svc.run_action(reservation["entry"]["id"], "确认实际借出")
    assert entry is None
    assert "冲突" in message
    stored = store.find("lend", reservation["entry"]["id"])
    assert stored["实际借出"] is False


def test_actual_borrow_fact_survives_schedule_change():
    _reserve(开始时间="2026-12-06 09:00", 结束时间="2026-12-06 11:00")
    entry, message = lend_svc.run_action(3, "确认实际借出")
    assert entry is not None
    assert entry["实际借出"] is True
    assert entry["实际借出时间"] == "2026-12-06 09:00"

    # 之后修改工序排期，借出事实不应丢
    job = _create_job(占用开始="2026-12-06 08:00", 占用结束="2026-12-06 09:00")
    restore_svc.extend_schedule({"修复单id": job["id"], "占用结束": "2026-12-06 10:00"})

    stored = store.find("lend", 3)
    assert stored["实际借出"] is True
    assert stored["状态"] == "在借中"
    # 排期冲突应回报，但不能把实际借出抹掉
    assert store.find("restore", job["id"])["待核对"]["类型"] == "工序延期冲突"
    assert stored["实际借出时间"] == "2026-12-06 09:00"


def test_lent_book_cannot_be_shown_started_in_library():
    # 先为 BK-0001 新建一个窗口并确认实际借出（此时无同册工序冲突）
    reservation = _reserve(开始时间="2026-12-06 09:00", 结束时间="2026-12-06 11:00",
                          申请编号="REQ-BORROW")
    borrowed, _ = lend_svc.run_action(reservation["entry"]["id"], "确认实际借出")
    assert borrowed is not None and borrowed["实际借出"] is True

    # 在该借出期间登记工序并尝试开工：应被拒绝，不能显示已在库开工
    in_window_job = _create_job(
        占用开始="2026-12-06 09:00", 占用结束="2026-12-06 11:00", 修复师="刘师傅",
    )
    result = restore_svc.start_work({"修复单id": in_window_job["id"]})
    assert result["ok"] is False
    assert "实际借出" in result["message"]
    assert store.find("restore", in_window_job["id"])["实际开工"] is False


# --------------------------------------------------------------------------- 实际开工


def test_start_work_blocked_by_received_reservation_conflict():
    reservation = _reserve(开始时间="2026-12-06 09:00", 结束时间="2026-12-06 11:00")
    job = _create_job(占用开始="2026-12-06 08:00", 占用结束="2026-12-06 10:00")
    result = restore_svc.start_work({"修复单id": job["id"]})
    assert result["ok"] is False
    assert result["conflicts"][0]["回执编号"] == reservation["receipt"]["回执编号"]
    assert "不能仅删除" in result["message"]


def test_start_work_succeeds_when_no_overlap():
    reservation = _reserve(开始时间="2026-12-06 09:00", 结束时间="2026-12-06 11:00")
    job = _create_job(占用开始="2026-12-06 07:00", 占用结束="2026-12-06 09:00")
    result = restore_svc.start_work({"修复单id": job["id"]})
    assert result["ok"] is True
    assert store.find("restore", job["id"])["实际开工"] is True
    assert store.find("lend", reservation["entry"]["id"])["实际借出"] is False


def test_conflict_board_lists_both_sides():
    reservation = _reserve(开始时间="2026-12-06 09:00", 结束时间="2026-12-06 11:00")
    job = _create_job(占用开始="2026-12-06 08:00", 占用结束="2026-12-06 10:00")
    board = scheduling.conflict_board()
    assert any(
        item["调阅单"]["id"] == reservation["entry"]["id"]
        and item["修复单"]["id"] == job["id"]
        for item in board
    )


def test_withdraw_keeps_actual_borrow_fact():
    reservation = _reserve(开始时间="2026-12-06 09:00", 结束时间="2026-12-06 11:00")
    entry, _ = lend_svc.run_action(reservation["entry"]["id"], "确认实际借出")
    assert entry["实际借出"] is True

    entry, message = lend_svc.run_action(reservation["entry"]["id"], "撤回记录")
    assert entry["实际借出"] is True
    assert entry["实际借出时间"] == "2026-12-06 09:00"
    assert entry["状态"] == "已撤回"
    assert "事实保留" in message

    # 撤回后该册仍被视为实际借出，工序不能显示在库开工
    job = _create_job(占用开始="2026-12-06 09:00", 占用结束="2026-12-06 11:00")
    assert restore_svc.start_work({"修复单id": job["id"]})["ok"] is False
