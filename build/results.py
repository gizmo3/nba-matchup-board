"""Results log: every edge we flag (team bets and player props, Strong and Lean) is locked at tip-off
using the last pre-game numbers, then graded from the final box score.

- cache/pending.json   latest pre-game snapshot of each upcoming game's edges (overwritten every run)
- results/picks.json   the permanent log (committed to the repo by the workflow)"""
import datetime as dt
from zoneinfo import ZoneInfo

import learn as L
import json
import os

from sources import american_to_decimal

DEFAULT_PRICE = 1.91  # -110, used when a spread/total price is missing


def _load(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def _save(path, obj, pretty=False):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, indent=1 if pretty else None, separators=None if pretty else (",", ":"),
                  ensure_ascii=False)
    os.replace(tmp, path)


def _dec(a):
    return american_to_decimal(a) if a not in (None, "") else None


def bet_price(b, close, h):
    """(line, decimal price) for a team bet, from the closing odds block. None if not priced."""
    if b["key"] == "spread":
        sp = close.get("spread")
        if sp is None:
            return None
        home_side = b["side"] == h
        return (sp if home_side else -sp,
                _dec(close.get("spread_odds") if home_side else close.get("away_spread_odds")) or DEFAULT_PRICE)
    if b["key"] == "total":
        if not close.get("total"):
            return None
        return close["total"], _dec(close.get("over_odds") if b["side"] == "Over" else close.get("under_odds")) or DEFAULT_PRICE
    price = _dec(close.get("hml") if b["side"] == h else close.get("aml"))
    return (None, price) if price else None


def snapshot(g, teams, edge, props, proj=None):
    """Structured, gradeable picks for one upcoming game."""
    h, a = teams[g["home"]]["abbr"], teams[g["away"]]["abbr"]
    close = ((g.get("odds") or {}).get("close")) or {}
    picks = []
    for b in (edge or {}).get("bets", []):
        if b.get("strength") not in ("Strong", "Lean"):
            continue
        lp = bet_price(b, close, h)
        if not lp:
            continue
        line, price = lp
        picks.append({"uid": f"{g['id']}:{b['key']}:{b['side']}", "kind": "team", "market": b["market"],
                      "key": b["key"], "side": b["side"], "line": line, "price": round(price, 3),
                      "our_p": b["prob"], "strength": b["strength"], "units": b.get("units", 0),
                      "pick": f"{b['side']} {line:+g}" if b["key"] == "spread" else
                              f"{b['side']} {line:g}" if b["key"] == "total" else f"{b['side']} to win"})
    for x in props or []:
        if x["strength"] not in ("Strong", "Lean"):
            continue
        picks.append({"uid": f"{g['id']}:prop:{x['id']}:{x['stat']}:{x['side']}", "kind": "player",
                      "market": f"Player {x['label']}", "key": x["stat"], "side": x["side"], "line": x["line"],
                      "price": x["price"], "our_p": x["p_side"], "strength": x["strength"], "units": x.get("units", 0),
                      "player_id": x["id"], "player": x["name"], "team": x["team"], "proj": x["proj"],
                      "pick": f"{x['name']} {x['side']} {x['line']:g} {x['label']}"})
    preds = None
    if proj:
        rm = proj.get("raw_main") or proj["main"]
        m = proj["main"]
        preds = {"team": {"home": h, "away": a, "home_id": g["home"], "away_id": g["away"],
                          "raw_total": rm["total"], "raw_margin": -rm["home_spread"],
                          "total": m["total"], "margin": -m["home_spread"], "proj_pace": proj.get("pace"),
                          "mkt_spread": close.get("spread"), "mkt_total": close.get("total")},
                 "props": [{"id": x["id"], "name": x["name"], "team": x["team"], "stat": x["stat"],
                            "line": x["line"], "raw": x["raw_unc"], "proj": x["proj"], "min": x["min"],
                            "p_over_raw": x["p_over_raw"], "mk_over": x["mk_over"], "strength": x["strength"]}
                           for x in (props or [])]}
    return {"gid": g["id"], "date": g["date"], "home": h, "away": a, "home_id": g["home"],
            "away_id": g["away"], "picks": picks, "preds": preds}


def _grade(p, box, home_id, away_id, h_abbr):
    hs, as_ = box["hs"], box["as"]
    if p["kind"] == "team":
        if p["key"] == "spread":
            margin = (hs - as_) if p["side"] == h_abbr else (as_ - hs)
            v = margin + p["line"]
            actual = f"{p['side']} by {margin}" if margin >= 0 else f"{p['side']} lost by {-margin}"
        elif p["key"] == "total":
            tot = hs + as_
            v = (tot - p["line"]) * (1 if p["side"] == "Over" else -1)
            actual = f"{tot} pts"
        else:
            won = (hs > as_) == (p["side"] == h_abbr)
            v = 1 if won else -1
            actual = f"final {as_}-{hs} (away-home)"
    else:
        row = next((x for x in box["players"] if x.get("id") == p["player_id"]), None)
        if not row:
            return "void", 0.0, "did not play"
        val = row["pts"] + row["reb"] + row["ast"] if p["key"] == "pra" else row.get(p["key"], 0)
        v = (val - p["line"]) * (1 if p["side"] == "Over" else -1)
        actual = f"{val:g}"
    if v > 0:
        return "win", round(p["price"] - 1, 3), actual
    if v < 0:
        return "loss", -1.0, actual
    return "push", 0.0, actual


def update(root, cache_dir, slate, snapshots, boxes):
    """snapshots: {gid: snapshot()} for games still before tip-off this run."""
    pend_path = os.path.join(cache_dir, "pending.json")
    log_path = os.path.join(root, "results", "picks.json")
    pending = _load(pend_path, {})
    log = _load(log_path, [])
    have = {e["uid"] for e in log}
    now = dt.datetime.now(dt.timezone.utc).isoformat()

    for gid, snap in snapshots.items():
        pending[gid] = snap
    # lock picks for games that have started (or dropped out of the slate after their start time)
    for gid in list(pending):
        st = (slate.get(gid) or {}).get("state")
        started = st in ("in", "post") or (st is None and pending[gid]["date"] < now)
        if not started:
            continue
        snap = pending.pop(gid)
        if snap.get("preds"):
            day = dt.datetime.fromisoformat(snap["date"].replace("Z", "+00:00")).astimezone(
                ZoneInfo("America/New_York")).strftime("%Y-%m-%d")
            L.lock(root, day, gid, snap["preds"])
        for p in snap["picks"]:
            if p["uid"] in have:
                continue
            log.append({**p, "gid": gid, "date": snap["date"], "home": snap["home"], "away": snap["away"],
                        "home_id": snap["home_id"], "away_id": snap["away_id"], "status": "open",
                        "locked": now})
            have.add(p["uid"])
    # grade finished games
    for e in log:
        if e["status"] != "open":
            continue
        box = boxes.get(e["gid"])
        if not box:
            continue
        res, profit, actual = _grade(e, box, e["home_id"], e["away_id"], e["home"])
        e.update({"status": res, "profit": profit, "actual": actual, "graded": now,
                  "profit_u": round(profit * (e.get("units") or 0), 3)})
    _save(pend_path, pending)
    log.sort(key=lambda x: (x["date"], x["uid"]))
    _save(log_path, log, pretty=True)
    return log



def load_log(root):
    return _load(os.path.join(root, "results", "picks.json"), [])


def edge_from_log(gid, log, h_abbr):
    """Rebuild a started game's edge box from the picks locked at tip-off (used when no frozen copy)."""
    rows = [e for e in log if e["gid"] == gid]
    if not rows:
        return None
    bets, players = [], []
    for e in rows:
        if e["kind"] == "team":
            bets.append({"market": e["market"], "pick": e["pick"], "ours": "", "gap": 0, "gap_txt": "",
                         "prob": e["our_p"], "strength": e["strength"], "key": e["key"], "side": e["side"],
                         "price": e["price"], "units": e.get("units")})
        elif e["strength"] == "Strong":
            players.append({"id": e["player_id"], "name": e["player"], "team": e["team"], "stat": e["key"],
                            "label": e["market"].replace("Player ", ""), "side": e["side"], "line": e["line"],
                            "price": e["price"], "p_side": e["our_p"], "strength": e["strength"],
                            "units": e.get("units"), "pick": e["pick"]})
    return {"bets": bets, "players": players[:3], "has_edge": bool(bets),
            "headline": "Edges locked at tip-off" if bets else "No edge: our numbers agreed with the bookies."}


def attach_results(gid, edge, props, log):
    """Add the graded result (win/loss/push/void/open) to each pick shown on the site."""
    by = {e["uid"]: e for e in log if e["gid"] == gid}
    for b in (edge or {}).get("bets", []):
        e = by.get(f"{gid}:{b['key']}:{b['side']}")
        if e:
            b["result"], b["profit"], b["actual"] = e["status"], e.get("profit"), e.get("actual")
    for x in list(props or []) + list((edge or {}).get("players", [])):
        e = by.get(f"{gid}:prop:{x['id']}:{x['stat']}:{x['side']}")
        if e:
            x["result"], x["profit"], x["actual"] = e["status"], e.get("profit"), e.get("actual")


def props_from_log(gid, log):
    """Player-edge rows for a started game, rebuilt from the picks locked at tip-off."""
    out = []
    for e in log:
        if e["gid"] != gid or e["kind"] != "player":
            continue
        out.append({"id": e["player_id"], "name": e["player"], "team": e["team"], "pos": "", "stat": e["key"],
                    "label": e["market"].replace("Player ", ""), "line": e["line"], "open_line": None,
                    "proj": e.get("proj"), "min": None, "dvp": 1.0, "side": e["side"], "price": e["price"],
                    "p_side": e["our_p"], "mk_over": None, "ev": round(e["our_p"] * e["price"] - 1, 3),
                    "hit10": "–", "strength": e["strength"], "units": e.get("units"), "pick": e["pick"]})
    return out
