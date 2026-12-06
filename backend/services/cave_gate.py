# -*- coding: utf-8 -*-
"""联读门闩 · 奶酪成熟窖。"""
from __future__ import annotations
from typing import Any
from db import connect


def quarantine_recon() -> dict[str, Any]:
    """签检跨表联查账实对账：正式签行与检疫边一一对应，无孤儿。"""
    with connect() as conn:
        seals = [
            dict(r)
            for r in conn.execute(
                "SELECT id, crate_no, ripen_no, status FROM crate_seal WHERE status='正式'"
            ).fetchall()
        ]
        edges = {
            r["crate_no"]: r["ripen_no"]
            for r in conn.execute(
                "SELECT crate_no, ripen_no FROM crate_quarantine WHERE status='已检'"
            ).fetchall()
        }
        edge_rows = [dict(r) for r in conn.execute("SELECT * FROM crate_quarantine ORDER BY id DESC").fetchall()]
    orphans = [s for s in seals if s["crate_no"] not in edges]
    # 反向：有检疫边但无正式签也记为不对账
    seal_crates = {s["crate_no"] for s in seals}
    dangling = [e for e in edge_rows if e["crate_no"] not in seal_crates]
    ok = not orphans and not dangling
    return {
        "ok": ok,
        "formal_seals": len(seals),
        "edges": len(edge_rows),
        "orphan_formal": orphans,
        "dangling_edge": dangling,
        "detail": (
            "签检一一对应，账实相符"
            if ok
            else f"孤儿正式签 {len(orphans)} 条 / 悬空检疫边 {len(dangling)} 条"
        ),
    }


def snapshot(ref: str = "") -> dict[str, Any]:
    with connect() as conn:
        packs = {
        "milks": conn.execute("SELECT * FROM milk_tank ORDER BY id DESC LIMIT 8").fetchall(),
        "curds": conn.execute("SELECT * FROM curd_cut ORDER BY id DESC LIMIT 8").fetchall(),
        "presses": conn.execute("SELECT * FROM press_form ORDER BY id DESC LIMIT 8").fetchall(),
        "brines": conn.execute("SELECT * FROM brine_bath ORDER BY id DESC LIMIT 8").fetchall(),
        "racks": conn.execute("SELECT * FROM cave_rack ORDER BY id DESC LIMIT 8").fetchall(),
        "flips": conn.execute("SELECT * FROM flip_patrol ORDER BY id DESC LIMIT 8").fetchall(),
        "ripenings": conn.execute("SELECT * FROM ripen_judge ORDER BY id DESC LIMIT 8").fetchall(),
        "crates": conn.execute("SELECT * FROM crate_seal ORDER BY id DESC LIMIT 8").fetchall(),
        "quarantine": conn.execute("SELECT * FROM crate_quarantine ORDER BY id DESC LIMIT 8").fetchall(),
        }
    out = {k: [dict(r) for r in rows] for k, rows in packs.items()}
    checks = []
    for k, rows in out.items():
        ok = bool(rows)
        checks.append({
            "title": k,
            "ok": ok,
            "detail": ("已有记录" if ok else "尚无记录") + (f" · 引用={ref}" if ref else ""),
        })
    # 进度附页核检疫边：签检对账未齐则该项红
    recon = quarantine_recon()
    checks.append({
        "title": "检疫边对账",
        "ok": recon["ok"],
        "detail": recon["detail"] + (f" · 引用={ref}" if ref else ""),
    })
    from services.rules import rules_bundle
    return {
        "ref": ref,
        "pages": out,
        "recon": recon,
        "rules": rules_bundle(),
        "readiness": {
            "summary_zh": "联读齐套概览 + 签检跨表联查账实对账",
            "checks": checks,
        },
    }


def triage() -> dict[str, Any]:
    items = []
    snap = snapshot()
    for c in snap["readiness"]["checks"]:
        if not c["ok"]:
            items.append({"kind": "缺册", "ref": c["title"], "text": c["detail"]})
    recon = snap.get("recon") or {}
    for s in recon.get("orphan_formal", []):
        items.append({
            "kind": "缺检签",
            "ref": s.get("crate_no"),
            "text": f"正式签 {s.get('crate_no')}/{s.get('ripen_no')} 无检疫边（只读归档，待复核）",
        })
    for e in recon.get("dangling_edge", []):
        items.append({
            "kind": "悬空检边",
            "ref": e.get("edge_no"),
            "text": f"检疫边 {e.get('edge_no')} 无对应正式签（只读）",
        })
    from services.rules import all_rule_entries
    for e in all_rule_entries():
        if e.get("status") in {"草稿", "试焙", "试煮", "试凝", "试拆", "试配", "失败"}:
            items.append({"kind": "规则提示", "ref": e["slug"], "text": e["hint"]})
    return {"count": len(items), "items": items}


def board() -> dict[str, Any]:
    t = triage()
    from services.rules import rules_bundle
    return {"title": '奶酪成熟窖', "triage": t, "chain": '鲜奶收罐 → 凝乳切割 → 压榨成型 → 盐渍 → 上架入窖 → 翻转巡检 → 成熟终点 → 出窖封箱', "rules": rules_bundle()}
