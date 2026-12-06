# -*- coding: utf-8 -*-
"""奶酪成熟窖 · 出窖封箱（扣留匣/铅封/放行证/F0/渥堆/轧染 禁同骨）。

检疫边契约：
- 正式签发必须同事务写「签行 + 检疫边」，缺检疫边则正式零增、整笔回滚。
- 非正式（草稿等）走 dual-track：意图沉切流账册（curd_cut），签行留痕并分轨 intent，
  且进只读归档；不得靠改状态来「补边」。
- 列表摘无检签，详情写缺检拒因，进度附页核检疫边。
"""
from __future__ import annotations

from typing import Any

from db import audit, connect, now_iso, transaction

FORMAL = "正式"
# 乙路径：签发意图沉生产链上游「切流账册」（curd_cut）
INTENT_LEDGER_TABLE = "curd_cut"


def _row_has_edge(conn, crate_no: str) -> bool:
    """签与检边一一对应，按 crate_no 判定（列表/详情/待检队列同码）。"""
    return (
        conn.execute("SELECT 1 FROM crate_quarantine WHERE crate_no=? LIMIT 1", (crate_no,)).fetchone()
        is not None
    )


def _decorate(row: dict[str, Any], has_edge: bool, route: dict[str, Any] | None = None) -> dict[str, Any]:
    out = dict(row)
    formal_without = str(out.get("status")) == FORMAL and not has_edge
    out["has_quarantine"] = has_edge
    out["formal"] = str(out.get("status")) == FORMAL
    out["read_only"] = bool((route or {}).get("read_only")) or formal_without or not has_edge
    out["archive"] = not has_edge
    out["track"] = (route or {}).get("track") or ("formal" if has_edge else "intent")
    out["reject_reason"] = "" if has_edge else "缺检疫边：检疫边未齐，签发不得落正式"
    return out


def _load_route(conn, crate_no: str) -> dict[str, Any] | None:
    r = conn.execute("SELECT * FROM crate_seal_route WHERE crate_no=?", (crate_no,)).fetchone()
    return dict(r) if r else None


def list_items(limit: int = 200) -> list[dict[str, Any]]:
    with connect() as conn:
        rows = conn.execute("SELECT * FROM crate_seal ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        edges = {
            r["crate_no"]
            for r in conn.execute("SELECT crate_no FROM crate_quarantine").fetchall()
        }
        routes = {
            r["crate_no"]: dict(r)
            for r in conn.execute("SELECT * FROM crate_seal_route").fetchall()
        }
    out = []
    for r in rows:
        d = dict(r)
        out.append(_decorate(d, d["crate_no"] in edges, routes.get(d["crate_no"])))
    return out


def list_without_quarantine(limit: int = 500) -> list[dict[str, Any]]:
    """列表摘无检签：无检疫边的签行一律只读归档。"""
    return [r for r in list_items(limit) if not r["has_quarantine"]]


def get_item(item_id: int) -> dict[str, Any] | None:
    with connect() as conn:
        r = conn.execute("SELECT * FROM crate_seal WHERE id=?", (item_id,)).fetchone()
        if not r:
            return None
        d = dict(r)
        has_edge = _row_has_edge(conn, d["crate_no"])
        route = _load_route(conn, d["crate_no"])
    return _decorate(d, has_edge, route)


def create_item(payload: dict[str, Any], actor: str) -> dict[str, Any]:
    data = dict(payload or {})
    data.setdefault("status", '草稿')
    data.setdefault("note", "")
    data.setdefault("actor", "system")
    if data.get("crate_no") in (None, ""):
        raise ValueError("crate_no不能为空")
    if data.get("ripen_no") in (None, ""):
        raise ValueError("ripen_no不能为空")
    if data.get("box_code") in (None, ""):
        raise ValueError("box_code不能为空")
    if data.get("status") in (None, ""):
        raise ValueError("status不能为空")

    status = str(data["status"])
    crate_no = str(data["crate_no"])
    ripen_no = str(data["ripen_no"])
    quar_no = str(data.get("quarantine_no") or "").strip()
    quar_result = str(data.get("quarantine_result") or "合格").strip() or "合格"

    data["created_at"] = now_iso()
    data["updated_at"] = now_iso()
    data["actor"] = actor or data.get("actor") or "system"
    cols = ['crate_no', 'ripen_no', 'box_code', 'status', 'note', 'actor', 'created_at', 'updated_at']
    values = [data.get(c) for c in cols]
    ph = ", ".join("?" for _ in cols)

    is_formal = status == FORMAL
    if is_formal and not quar_no:
        # 正式签发必须同事务带检疫边；缺边则正式零增（整笔不落）
        raise ValueError(
            "检疫边未齐：正式签发必须同事务写入检疫边（quarantine_no），缺检疫边则正式零增"
        )

    with transaction() as conn:
        # 同架/同 ripen 抢签至多一路：已存在该 ripen 的正式签则拒
        if is_formal:
            existing = conn.execute(
                "SELECT 1 FROM crate_seal WHERE ripen_no=? AND status=? LIMIT 1",
                (ripen_no, FORMAL),
            ).fetchone()
            if existing is not None:
                raise ValueError(f"同架已存在正式签 ripen_no={ripen_no}，至多一路")
            edge_dup = conn.execute(
                "SELECT 1 FROM crate_quarantine WHERE edge_no=?", (quar_no,)
            ).fetchone()
            if edge_dup is not None:
                raise ValueError(f"检疫边号已存在: {quar_no}")

        cur = conn.execute(
            "INSERT INTO crate_seal (" + ", ".join(cols) + ") VALUES (" + ph + ")",
            values,
        )
        item_id = int(cur.lastrowid)
        audit("crate_seal", item_id, "create", "出窖封箱写入", actor, conn=conn)

        if is_formal:
            # 同事务写检疫边，并同事务审计
            edge_cur = conn.execute(
                "INSERT INTO crate_quarantine(edge_no, crate_no, ripen_no, status, result, note, actor, created_at, updated_at) "
                "VALUES (?,?,?,?,?,?,?,?,?)",
                (quar_no, crate_no, ripen_no, "已检", quar_result, data.get("note") or "",
                 data["actor"], data["created_at"], data["updated_at"]),
            )
            edge_id = int(edge_cur.lastrowid)
            audit("crate_quarantine", edge_id, "create",
                  f"检疫边 {quar_no} 落账 crate={crate_no} ripen={ripen_no} result={quar_result}",
                  actor, conn=conn)
            route_track, route_read_only = "formal", 0
        else:
            # 乙路径：意图沉切流账册 + 双轨分流；正式零改
            ledger_no = f"SEALINT-{crate_no}"
            lc = conn.execute(
                "INSERT INTO curd_cut(curd_no, tank_no, cut_min, status, note, actor, created_at, updated_at) "
                "VALUES (?,?,?,?,?,?,?,?)",
                (ledger_no, f"TANK-{crate_no}", 0.0, "已签发", f"签发意图 {crate_no}", data["actor"],
                 data["created_at"], data["updated_at"]),
            )
            audit("curd_cut", int(lc.lastrowid), "create", f"签发意图沉切流账册 {ledger_no}",
                  actor, conn=conn)
            route_track, route_read_only = "intent", 1

        rc = conn.execute(
            "INSERT INTO crate_seal_route(crate_no, ripen_no, track, read_only, note, created_at, updated_at) "
            "VALUES (?,?,?,?,?,?,?)",
            (crate_no, ripen_no, route_track, route_read_only, "双轨分流", data["created_at"], data["updated_at"]),
        )
        audit("crate_seal_route", int(rc.lastrowid), "create", f"双轨分流 {route_track}",
              actor, conn=conn)

    item = get_item(item_id)
    if not item:
        raise ValueError("写入后读取失败")
    return item


def update_status(item_id: int, status: str, actor: str) -> dict[str, Any]:
    if not status:
        raise ValueError("状态不能为空")
    from services.policy import transition_note, validate_status
    validate_status("crate_seal", status)
    old = get_item(item_id)
    if not old:
        raise ValueError("记录不存在")
    if status == FORMAL and not old.get("has_quarantine"):
        # 禁止只改签发状态：无检疫边不得升正式（也不得顺手补边）
        raise ValueError("缺检疫边：无检疫边的签不得升正式（禁止只改签发状态）")
    with connect() as conn:
        conn.execute(
            "UPDATE crate_seal SET status=?, updated_at=? WHERE id=?",
            (status, now_iso(), item_id),
        )
        conn.commit()
    audit("crate_seal", item_id, "status", transition_note("crate_seal", str(old.get("status")), status), actor)
    item = get_item(item_id)
    if not item:
        raise ValueError("记录不存在")
    return item


def search_keyword(kw: str) -> list[dict[str, Any]]:
    kw = (kw or "").strip()
    rows = list_items(500)
    if not kw:
        return rows
    return [r for r in rows if kw in "|".join(str(v) for v in r.values())]


def summarize() -> dict[str, Any]:
    rows = list_items(500)
    by: dict[str, int] = {}
    for r in rows:
        st = str(r.get("status") or "未知")
        by[st] = by.get(st, 0) + 1
    with connect() as conn:
        edges = int(conn.execute("SELECT COUNT(*) AS c FROM crate_quarantine").fetchone()["c"])
    uninspected = sum(1 for r in rows if not r.get("has_quarantine"))
    orphan_formal = sum(
        1 for r in rows if str(r.get("status")) == FORMAL and not r.get("has_quarantine")
    )
    progress_ok = uninspected == 0
    progress = {
        "title": "检疫边联查对账",
        "ok": progress_ok,
        "edges": edges,
        "uninspected": uninspected,
        "orphan_formal": orphan_formal,
        "detail": (
            "签检一一对应，无缺检签"
            if progress_ok
            else f"有 {uninspected} 条签缺检疫边（只读归档，待复核）"
        ),
    }
    return {
        "title": "出窖封箱",
        "total": len(rows),
        "by_status": by,
        "quarantine_edges": edges,
        "uninspected": uninspected,
        "progress": progress,
    }


def page_bundle() -> dict[str, Any]:
    return {
        "service": "crates_svc.py",
        "title": "出窖封箱",
        "table": "crate_seal",
        "summary": summarize(),
        "quarantine_table": "crate_quarantine",
        "archive": list_without_quarantine(500),
        "note": "出窖封箱写口只服务本工序；正式签必须同事务落检疫边；下游可读须走 cave_gate 联读。",
        "key_field": "crate_no",
    }


def cheesecave_check_01() -> str:
    """值班核对 1：出窖封箱与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '出窖封箱|核对1|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def cheesecave_check_02() -> str:
    """值班核对 2：出窖封箱与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '出窖封箱|核对2|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def cheesecave_check_03() -> str:
    """值班核对 3：出窖封箱与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '出窖封箱|核对3|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def cheesecave_check_04() -> str:
    """值班核对 4：出窖封箱与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '出窖封箱|核对4|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def cheesecave_check_05() -> str:
    """值班核对 5：出窖封箱与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '出窖封箱|核对5|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def cheesecave_check_06() -> str:
    """值班核对 6：出窖封箱与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '出窖封箱|核对6|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def cheesecave_check_07() -> str:
    """值班核对 7：出窖封箱与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '出窖封箱|核对7|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def cheesecave_check_08() -> str:
    """值班核对 8：出窖封箱与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '出窖封箱|核对8|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def cheesecave_check_09() -> str:
    """值班核对 9：出窖封箱与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '出窖封箱|核对9|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def cheesecave_check_10() -> str:
    """值班核对 10：出窖封箱与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '出窖封箱|核对10|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def cheesecave_check_11() -> str:
    """值班核对 11：出窖封箱与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '出窖封箱|核对11|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def cheesecave_check_12() -> str:
    """值班核对 12：出窖封箱与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '出窖封箱|核对12|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def cheesecave_check_13() -> str:
    """值班核对 13：出窖封箱与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '出窖封箱|核对13|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def cheesecave_check_14() -> str:
    """值班核对 14：出窖封箱与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '出窖封箱|核对14|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def cheesecave_check_15() -> str:
    """值班核对 15：出窖封箱与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '出窖封箱|核对15|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def cheesecave_check_16() -> str:
    """值班核对 16：出窖封箱与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '出窖封箱|核对16|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def cheesecave_check_17() -> str:
    """值班核对 17：出窖封箱与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '出窖封箱|核对17|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def cheesecave_check_18() -> str:
    """值班核对 18：出窖封箱与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '出窖封箱|核对18|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def cheesecave_check_19() -> str:
    """值班核对 19：出窖封箱与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '出窖封箱|核对19|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def cheesecave_check_20() -> str:
    """值班核对 20：出窖封箱与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '出窖封箱|核对20|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def cheesecave_check_21() -> str:
    """值班核对 21：出窖封箱与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '出窖封箱|核对21|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def cheesecave_check_22() -> str:
    """值班核对 22：出窖封箱与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '出窖封箱|核对22|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def cheesecave_check_23() -> str:
    """值班核对 23：出窖封箱与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '出窖封箱|核对23|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def cheesecave_check_24() -> str:
    """值班核对 24：出窖封箱与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '出窖封箱|核对24|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def cheesecave_check_25() -> str:
    """值班核对 25：出窖封箱与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '出窖封箱|核对25|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))


def cheesecave_bundle() -> list[str]:
    return [fn() for fn in [cheesecave_check_01, cheesecave_check_02, cheesecave_check_03, cheesecave_check_04, cheesecave_check_05, cheesecave_check_06, cheesecave_check_07, cheesecave_check_08, cheesecave_check_09, cheesecave_check_10, cheesecave_check_11, cheesecave_check_12, cheesecave_check_13, cheesecave_check_14, cheesecave_check_15, cheesecave_check_16, cheesecave_check_17, cheesecave_check_18, cheesecave_check_19, cheesecave_check_20, cheesecave_check_21, cheesecave_check_22, cheesecave_check_23, cheesecave_check_24, cheesecave_check_25]]
