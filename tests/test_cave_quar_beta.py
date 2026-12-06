# -*- coding: utf-8 -*-
"""乙路径：签发意图沉切流账册并双轨分流；正式零改；升正后架改读已检集合；无检签进只读归档。"""
from __future__ import annotations

from db import connect
from services import crates_svc, racks_svc

FORMAL = "正式"


def test_intent_uses_cut_flow_ledger_and_dual_track():
    item = crates_svc.create_item(
        {"crate_no": "C-B1", "ripen_no": "R-B1", "box_code": "B-B1", "status": "草稿"}, "dispatcher"
    )
    with connect() as conn:
        # 意图沉切流账册（curd_cut），不混进正式签行
        ledger = conn.execute(
            "SELECT * FROM curd_cut WHERE curd_no=?", ("SEALINT-C-B1",)
        ).fetchone()
        assert ledger is not None, "签发意图必须沉切流账册"
        assert ledger["status"] == "已签发"  # allowed status on curd_cut
        # 双轨分流：crate_seal 只做留痕（未正式），正式零改
        seal = conn.execute("SELECT * FROM crate_seal WHERE crate_no='C-B1'").fetchone()
        assert seal is not None and seal["status"] == "草稿"
        route = conn.execute(
            "SELECT * FROM crate_seal_route WHERE crate_no='C-B1'"
        ).fetchone()
        assert route is not None and route["track"] == "intent"
    assert item["status"] == "草稿"
    assert item["has_quarantine"] is False
    with connect() as conn:
        n = conn.execute(
            "SELECT COUNT(*) AS c FROM crate_seal WHERE status=? AND crate_no='C-B1'", (FORMAL,)
        ).fetchone()["c"]
    assert n == 0, "乙路径正式零改"


def test_racks_reads_checked_set_after_promotion():
    """升正后架改读已检集合：同 ripen 已有正式签则架面不可再放行绿。"""
    # 甲：正式签带检疫边
    crates_svc.create_item(
        {
            "crate_no": "C-B2",
            "ripen_no": "R-B2",
            "box_code": "B-B2",
            "status": FORMAL,
            "quarantine_no": "EDGE-B2",
        },
        "dispatcher",
    )
    # 架行指向同 ripen（ripen_judge 把 rack_no 与 ripen_no 联起来），初始非绿
    rack = racks_svc.create_item(
        {"rack_no": "RACK-B2", "brine_no": "BR-B2", "shelf": "S-B2", "status": "待上架"}, "dispatcher"
    )
    from db import now_iso

    with connect() as conn:
        conn.execute(
            "INSERT INTO ripen_judge(ripen_no,rack_no,days,status,note,actor,created_at,updated_at)"
            " VALUES (?,?,?,?,?,?,?,?)",
            ("R-B2", "RACK-B2", 30.0, "已完成", "link", "seeder", now_iso(), now_iso()),
        )
        conn.commit()
    # 架侧无检签不能误标可放行
    with connect() as conn:
        checked = racks_svc.checked_set()
    assert "R-B2" in checked, "已检集合必须含已检边对应的 ripen"
    assert "R-B3" not in checked

    detail = racks_svc.get_item(rack["id"])
    assert detail["release_green"] is False
    assert detail["quarantine_checked"] is True


def test_racks_cannot_mark_uninspected_seal_as_release_green():
    """失败测乙：racks 把无检签误标成可放行绿 → 必须红。"""
    crates_svc.create_item(
        {"crate_no": "C-B4", "ripen_no": "R-B4", "box_code": "B-B4", "status": "草稿"}, "dispatcher"
    )
    racks_svc.create_item(
        {"rack_no": "RACK-B4", "brine_no": "BR-B4", "shelf": "S-B4", "status": "待上架"}, "dispatcher"
    )
    summary = racks_svc.summarize()
    # 无检边时不得有任何可放行绿标记
    assert summary["release_green"] == 0
    assert summary["quarantine_checked"] == 0
    checks = [c for c in racks_svc.release_checks() if c["rack_no"] == "RACK-B4"]
    assert checks and checks[0]["ok"] is False
    assert "检疫" in checks[0]["detail"]


def test_uninspected_seals_go_to_readonly_archive():
    crates_svc.create_item(
        {"crate_no": "C-B5", "ripen_no": "R-B5", "box_code": "B-B5", "status": "草稿"}, "dispatcher"
    )
    archive = crates_svc.list_without_quarantine()
    assert any(r["crate_no"] == "C-B5" for r in archive)
    assert all(r["read_only"] and r["archive"] for r in archive)


def test_intent_route_does_not_create_quarantine_edge():
    """乙路径不得靠补边救齐；意图行仍无检疫边。"""
    crates_svc.create_item(
        {"crate_no": "C-B6", "ripen_no": "R-B6", "box_code": "B-B6", "status": "草稿"}, "dispatcher"
    )
    with connect() as conn:
        n = conn.execute("SELECT COUNT(*) AS c FROM crate_quarantine").fetchone()["c"]
    assert n == 0
