# -*- coding: utf-8 -*-
"""争用：同架两席抢签至多一路；并发双请求签检跨表联查账实对账。"""
from __future__ import annotations

import threading

from db import connect
from services import crates_svc

FORMAL = "正式"


def _sign(n: int, ripen: str) -> tuple[str, str]:
    try:
        crates_svc.create_item(
            {
                "crate_no": f"RACE-{n}",
                "ripen_no": ripen,
                "box_code": f"B-{n}",
                "status": FORMAL,
                "quarantine_no": f"EDGE-RACE-{n}",
            },
            "dispatcher",
        )
        return "OK", ""
    except ValueError as e:
        return "REJECT", str(e)


def test_same_rack_double_sign_at_most_one_wins():
    results: list[tuple[str, str, int]] = []
    barrier = threading.Barrier(2)

    def worker(n: int):
        barrier.wait()
        status, msg = _sign(n, "R-RACE")
        results.append((status, msg, n))

    threads = [threading.Thread(target=worker, args=(i,)) for i in (1, 2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    ok = [r for r in results if r[0] == "OK"]
    assert len(ok) == 1, f"同架两席抢签必须至多一路成功，实得 {results}"

    with connect() as conn:
        formal = conn.execute(
            "SELECT COUNT(*) AS c FROM crate_seal WHERE ripen_no='R-RACE' AND status=?", (FORMAL,)
        ).fetchone()["c"]
        edges = conn.execute(
            "SELECT COUNT(*) AS c FROM crate_quarantine WHERE ripen_no='R-RACE'"
        ).fetchone()["c"]
    # 账实对账：签行、检疫边一一对应，不得撕裂
    assert formal == 1
    assert edges == 1


def test_concurrent_sign_edge_reconciliation():
    """并发双签不同架：账实对账，签行=检疫边，无孤儿。"""
    results: list[tuple[str, str, int]] = []
    barrier = threading.Barrier(4)

    def worker(n: int):
        barrier.wait()
        status, msg = _sign(n, f"R-MULTI-{n}")
        results.append((status, msg, n))

    threads = [threading.Thread(target=worker, args=(i,)) for i in (1, 2, 3, 4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert all(r[0] == "OK" for r in results), results
    with connect() as conn:
        seals = conn.execute(
            "SELECT COUNT(*) AS c FROM crate_seal WHERE crate_no LIKE 'RACE-%' AND status=?", (FORMAL,)
        ).fetchone()["c"]
        edges = conn.execute(
            "SELECT COUNT(*) AS c FROM crate_quarantine WHERE crate_no LIKE 'RACE-%'"
        ).fetchone()["c"]
        orphans = conn.execute(
            "SELECT COUNT(*) AS c FROM crate_seal s WHERE s.status=? "
            "AND NOT EXISTS (SELECT 1 FROM crate_quarantine q WHERE q.crate_no=s.crate_no)",
            (FORMAL,),
        ).fetchone()["c"]
    assert seals == 4
    assert edges == 4
    assert orphans == 0, "签检跨表联查不得有孤儿签行"


def test_reject_rolls_back_partial_edge():
    results: list[tuple[str, str, int]] = []
    barrier = threading.Barrier(2)

    # 两席同一 quarantine_no 抢写 → 边号唯一约束令至多一路成功
    def worker(n: int):
        barrier.wait()
        try:
            crates_svc.create_item(
                {
                    "crate_no": f"RACE-DUP-{n}",
                    "ripen_no": f"R-DUP-{n}",
                    "box_code": f"B-{n}",
                    "status": FORMAL,
                    "quarantine_no": "EDGE-DUP-RACE",
                },
                "dispatcher",
            )
            results.append(("OK", "", n))
        except ValueError as e:
            results.append(("REJECT", str(e), n))

    threads = [threading.Thread(target=worker, args=(i,)) for i in (1, 2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert len([r for r in results if r[0] == "OK"]) == 1, results
    with connect() as conn:
        edges = conn.execute(
            "SELECT COUNT(*) AS c FROM crate_quarantine WHERE edge_no='EDGE-DUP-RACE'"
        ).fetchone()["c"]
        seals = conn.execute(
            "SELECT COUNT(*) AS c FROM crate_seal WHERE crate_no LIKE 'RACE-DUP-%' AND status=?", (FORMAL,)
        ).fetchone()["c"]
    # 至多一路：边一条，签一条；失败一路整笔回滚不得留签
    assert edges == 1
    assert seals == 1
