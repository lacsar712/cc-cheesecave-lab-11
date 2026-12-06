# -*- coding: utf-8 -*-
"""甲路径：签发必须同事务落签行 + 检疫边；缺检疫边正式零增；整笔回滚。"""
from __future__ import annotations

import pytest

from db import connect
from services import crates_svc, racks_svc

FORMAL = "正式"


def _formal_count() -> int:
    with connect() as conn:
        return int(
            conn.execute("SELECT COUNT(*) AS c FROM crate_seal WHERE status=?", (FORMAL,)).fetchone()["c"]
        )


def _edge_count() -> int:
    with connect() as conn:
        return int(conn.execute("SELECT COUNT(*) AS c FROM crate_quarantine").fetchone()["c"])


def test_formal_sign_without_quarantine_is_red_zero_increment():
    """夹具：签发缺检疫 → 必挂红。正式条不涨，检疫边为空。"""
    before = _formal_count()
    with pytest.raises(ValueError):
        crates_svc.create_item(
            {"crate_no": "C-A1", "ripen_no": "R-A1", "box_code": "B-A1", "status": FORMAL},
            "dispatcher",
        )
    assert _formal_count() == before, "缺检疫边时正式签发不得增加"
    assert _edge_count() == 0, "缺检疫边时不得凭空补边"
    with connect() as conn:
        assert conn.execute("SELECT COUNT(*) AS c FROM crate_seal WHERE crate_no='C-A1'").fetchone()["c"] == 0


def test_formal_sign_with_quarantine_writes_both_atomically_and_audits_edge():
    item = crates_svc.create_item(
        {
            "crate_no": "C-A2",
            "ripen_no": "R-A2",
            "box_code": "B-A2",
            "status": FORMAL,
            "quarantine_no": "EDGE-A2",
            "quarantine_result": "合格",
        },
        "dispatcher",
    )
    assert item["status"] == FORMAL
    assert item["has_quarantine"] is True
    assert item["reject_reason"] == ""
    with connect() as conn:
        seal = conn.execute("SELECT * FROM crate_seal WHERE crate_no='C-A2'").fetchone()
        edge = conn.execute("SELECT * FROM crate_quarantine WHERE edge_no='EDGE-A2'").fetchone()
        assert edge is not None
        assert edge["crate_no"] == "C-A2"
        assert edge["status"] == "已检"
        audit_row = conn.execute(
            "SELECT * FROM audit_log WHERE table_name='crate_quarantine' AND row_id=?", (edge["id"],)
        ).fetchone()
    assert audit_row is not None, "审计必须可核对检疫边"
    assert "EDGE-A2" in (audit_row["detail"] or "")


def test_edge_write_failure_rolls_back_whole_transaction():
    """检疫边写失败 → 整笔失败，签行不得残留（真实事务回滚，而非仅在预检处短路）。

    做法：用仅测试可见的 SQLite 触发器让检疫边 INSERT 在签行已写入后触发失败，
    验证 transaction() 的 ROLLBACK 把已插入的签行、路由与审计一并撤销。
    """
    with connect() as conn:
        conn.execute(
            "CREATE TRIGGER t_rollback_edge BEFORE INSERT ON crate_quarantine "
            "WHEN NEW.edge_no = 'EDGE-ROLLBACK' "
            "BEGIN SELECT RAISE(ABORT, 'edge write boom'); END;"
        )
        conn.commit()
    before = _formal_count()
    try:
        with pytest.raises(Exception):
            crates_svc.create_item(
                {
                    "crate_no": "C-A4",
                    "ripen_no": "R-A4",
                    "box_code": "B-A4",
                    "status": FORMAL,
                    "quarantine_no": "EDGE-ROLLBACK",
                },
                "dispatcher",
            )
        assert _formal_count() == before, "整笔回滚后正式条不得增加"
        with connect() as conn:
            assert conn.execute("SELECT COUNT(*) AS c FROM crate_seal WHERE crate_no='C-A4'").fetchone()["c"] == 0
            assert conn.execute("SELECT COUNT(*) AS c FROM crate_seal_route WHERE crate_no='C-A4'").fetchone()["c"] == 0
            assert conn.execute(
                "SELECT COUNT(*) AS c FROM audit_log WHERE detail LIKE '%C-A4%'"
            ).fetchone()["c"] == 0, "同事务审计亦须回滚"
    finally:
        with connect() as conn:
            conn.execute("DROP TRIGGER IF EXISTS t_rollback_edge")
            conn.commit()


def test_edge_write_duplicate_before_seal_rolls_back():
    """重复边号在事务内预检即拒，签行零残留。"""
    crates_svc.create_item(
        {"crate_no": "C-A3", "ripen_no": "R-A3", "box_code": "B-A3", "status": FORMAL, "quarantine_no": "EDGE-DUP"},
        "dispatcher",
    )
    before = _formal_count()
    with pytest.raises(ValueError):
        crates_svc.create_item(
            {"crate_no": "C-A4b", "ripen_no": "R-A4b", "box_code": "B-A4b",
             "status": FORMAL, "quarantine_no": "EDGE-DUP"},
            "dispatcher",
        )
    assert _formal_count() == before
    with connect() as conn:
        assert conn.execute("SELECT COUNT(*) AS c FROM crate_seal WHERE crate_no='C-A4b'").fetchone()["c"] == 0


def test_update_status_cannot_promote_without_edge():
    orphan = crates_svc.create_item(
        {"crate_no": "C-A5", "ripen_no": "R-A5", "box_code": "B-A5", "status": "草稿"}, "dispatcher"
    )
    with pytest.raises(ValueError):
        crates_svc.update_status(orphan["id"], FORMAL, "dispatcher")
    assert crates_svc.get_item(orphan["id"])["status"] == "草稿"
    assert _edge_count() == 0, "禁止只改签发状态（不得顺手补边）"


def test_cave_gate_progress_exposes_quarantine_recon():
    """进度附页核检疫边：cave_gate 必须带签检对账，并摘缺检签到只读队列。

    夹具（历史/半修数据）：一条正式签无检疫边，直接落库以复现挂红。
    """
    from db import now_iso
    from services import cave_gate

    with connect() as conn:
        conn.execute(
            "INSERT INTO crate_seal(crate_no,ripen_no,box_code,status,note,actor,created_at,updated_at)"
            " VALUES (?,?,?,?,?,?,?,?)",
            ("C-LEGACY", "R-LEGACY", "B-LEGACY", FORMAL, "legacy-no-edge", "fixture", now_iso(), now_iso()),
        )
        conn.commit()

    snap = cave_gate.snapshot()
    assert "quarantine" in snap["pages"], "联读须含检疫边页"
    assert snap["recon"]["ok"] is False, "历史正式签缺检疫边必须红"
    orphans = {s["crate_no"] for s in snap["recon"]["orphan_formal"]}
    assert "C-LEGACY" in orphans, "无检签须进入对账缺检集合"
    checks = [c for c in snap["readiness"]["checks"] if c["title"] == "检疫边对账"]
    assert checks and checks[0]["ok"] is False

    tri = cave_gate.triage()
    kinds = {i["kind"] for i in tri["items"]}
    assert "缺检签" in kinds

    # 补一条正常正式签（带边）后，悬空/缺检集合仍按实际账目组织
    crates_svc.create_item(
        {
            "crate_no": "C-A9",
            "ripen_no": "R-A9",
            "box_code": "B-A9",
            "status": FORMAL,
            "quarantine_no": "EDGE-A9",
        },
        "dispatcher",
    )
    recon = cave_gate.quarantine_recon()
    assert recon["formal_seals"] >= 2
    assert not [e for e in recon["dangling_edge"] if e["edge_no"] == "EDGE-A9"], "已配对检疫边不得列为悬空"


    orphan = crates_svc.create_item(
        {"crate_no": "C-A6", "ripen_no": "R-A6", "box_code": "B-A6", "status": "草稿"}, "dispatcher"
    )
    without = crates_svc.list_without_quarantine()
    assert any(r["crate_no"] == "C-A6" for r in without), "列表必须摘出无检签"
    assert all(r.get("archive") and r.get("read_only") for r in without), "无检签须进只读归档"

    detail = crates_svc.get_item(orphan["id"])
    assert detail["has_quarantine"] is False
    assert detail["reject_reason"], "详情必须写缺检拒因"

    summary = crates_svc.summarize()
    assert summary["quarantine_edges"] >= 0
    assert summary["uninspected"] >= 1
    assert summary["progress"]["ok"] is False
    assert "检疫边" in summary["progress"]["title"]

    # 有检边的正式签：详情无拒因、列表不归档
    okay = crates_svc.create_item(
        {
            "crate_no": "C-A7",
            "ripen_no": "R-A7",
            "box_code": "B-A7",
            "status": FORMAL,
            "quarantine_no": "EDGE-A7",
        },
        "dispatcher",
    )
    assert crates_svc.get_item(okay["id"])["has_quarantine"] is True
    assert not any(r["crate_no"] == "C-A7" for r in crates_svc.list_without_quarantine())
