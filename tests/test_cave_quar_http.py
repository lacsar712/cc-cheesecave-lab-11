# -*- coding: utf-8 -*-
"""HTTP 层：检疫边并发双请求 + 五页主链（木箱签发→窖位上架→成熟判定→翻面巡检→收奶台）。"""
from __future__ import annotations

import json
import threading

from auth import login
from db import connect
from http_core import boot, handle

FORMAL = "正式"


def _headers(token: str) -> dict:
    return {"X-Cheesecave-Token": token}


def _post(token: str, path: str, body: dict):
    st, b, ct, *_ = handle("POST", path, body, {}, _headers(token), {})
    return st, json.loads(b.decode("utf-8"))


def _get(token: str, path: str):
    st, b, ct, *_ = handle("GET", path, None, {}, _headers(token), {})
    return st, json.loads(b.decode("utf-8"))


def test_http_concurrent_double_sign_one_wins_and_reconciles():
    boot()
    token = login("dispatcher", "cheesecave")
    assert token

    results: list[tuple[int, dict]] = []
    barrier = threading.Barrier(2)

    def worker(n: int):
        barrier.wait()
        st, data = _post(
            token,
            "/api/crates",
            {
                "crate_no": f"HTTP-RACE-{n}",
                "ripen_no": "HTTP-R",
                "box_code": f"HB-{n}",
                "status": FORMAL,
                "quarantine_no": f"HTTP-EDGE-{n}",
            },
        )
        results.append((st, data))

    threads = [threading.Thread(target=worker, args=(i,)) for i in (1, 2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    oks = [r for r in results if r[0] == 200]
    rejects = [r for r in results if r[0] == 400]
    assert len(oks) == 1, f"同架两席抢签至多一路：{results}"
    assert len(rejects) == 1, results

    with connect() as conn:
        seals = conn.execute(
            "SELECT COUNT(*) AS c FROM crate_seal WHERE ripen_no='HTTP-R' AND status=?", (FORMAL,)
        ).fetchone()["c"]
        edges = conn.execute(
            "SELECT COUNT(*) AS c FROM crate_quarantine WHERE ripen_no='HTTP-R'"
        ).fetchone()["c"]
    assert seals == 1
    assert edges == 1

    st, snap = _get(token, "/api/gate/snapshot")
    assert st == 200
    assert snap["recon"]["ok"] is True, snap["recon"]


def test_http_five_page_chain_and_formal_guard():
    """五页主链：木箱签发→窖位上架→成熟判定→翻面巡检→收奶台，及签发缺检拒。"""
    boot()
    token = login("dispatcher", "cheesecave")

    # 缺检疫的正式签发 → 400，正式零增
    st, data = _post(
        token,
        "/api/crates",
        {"crate_no": "HTTP-C0", "ripen_no": "HTTP-R0", "box_code": "HB0", "status": FORMAL},
    )
    assert st == 400 and "检疫边" in data["error"]

    # 带检疫的正式签发 → 200
    st, data = _post(
        token,
        "/api/crates",
        {
            "crate_no": "HTTP-C1",
            "ripen_no": "HTTP-R1",
            "box_code": "HB1",
            "status": FORMAL,
            "quarantine_no": "HTTP-E1",
        },
    )
    assert st == 200 and data["item"]["has_quarantine"] is True

    # 窖位上架（racks）
    st, data = _post(
        token,
        "/api/racks",
        {"rack_no": "HTTP-RACK1", "brine_no": "HTTP-BR1", "shelf": "S1", "status": "待上架"},
    )
    assert st == 200

    # 成熟判定（ripenings）
    st, data = _post(
        token,
        "/api/ripenings",
        {"ripen_no": "HTTP-R1", "rack_no": "HTTP-RACK1", "days": 30, "status": "已完成"},
    )
    assert st == 200

    # 翻面巡检（flips）
    st, data = _post(
        token,
        "/api/flips",
        {"flip_no": "HTTP-F1", "rack_no": "HTTP-RACK1", "flip_n": 3, "status": "已完成"},
    )
    assert st == 200

    # 收奶台（milks）
    st, data = _post(
        token,
        "/api/milks",
        {"tank_no": "HTTP-T1", "farm": "F1", "liters": 10, "status": "已完成"},
    )
    assert st == 200

    # 五页均在仓数据可见
    for slug in ("crates", "racks", "ripenings", "flips", "milks"):
        st, data = _get(token, f"/api/{slug}")
        assert st == 200 and data["items"], slug
