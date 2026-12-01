"""Self-learning loop.

1. Every prediction (all player lines, every game's projected score) is logged at tip-off in
   results/preds/<date>.json and graded once the game is final.
2. From ALL graded predictions so far, we learn a few corrections, each shrunk toward "no change"
   until there is enough data (one bad night is mostly luck, not a lesson):
     - prop_bias[stat]   our projection is X% too high/low for points, rebounds, ...
     - prop_trust        how far to trust our probability vs the bookies' (1 = as is, 0.5 = halfway)
     - total_bias        our game totals run X points high/low
     - margin_bias       our home margins run X points high/low
     - spread_trust / total_trust   how far to trust our line vs the bookies' line
3. A daily review explains the latest day: did we beat the bookies' numbers, the biggest misses and
   whether each was a minutes problem or normal shooting variance."""
import datetime as dt
import glob
import json
import math
import os

# prior weight = how many graded predictions it takes before a lesson counts half
N0_PROP_BIAS = 300
N0_PROP_TRUST = 600
N0_GAMES = 60
STATS = ("pts", "reb", "ast", "tpm", "pra")
IDENTITY = {"prop_bias": {k: 1.0 for k in STATS}, "prop_trust": 1.0, "total_bias": 0.0, "margin_bias": 0.0,
            "spread_trust": 1.0, "total_trust": 1.0, "n_props": 0, "n_games": 0}


def _load(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def _save(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, indent=1, ensure_ascii=False)
    os.replace(tmp, path)


def preds_dir(root):
    return os.path.join(root, "results", "preds")


def load_calibration(root):
    c = _load(os.path.join(root, "results", "calibration.json"), {})
    out = json.loads(json.dumps(IDENTITY))
    out.update({k: v for k, v in c.items() if k in out})
    return out


# --------------------------------------------------------------------------- logging

def lock(root, day, gid, preds):
    """Store a game's pre-game predictions (called once, at tip-off)."""
    path = os.path.join(preds_dir(root), f"{day}.json")
    d = _load(path, {})
    if gid in d:
        return
    d[gid] = {**preds, "graded": False}
    _save(path, d)


def grade(root, boxes, poss_of):
    """Fill in actual results for locked games whose box score is in."""
    changed = 0
    for path in glob.glob(os.path.join(preds_dir(root), "*.json")):
        d = _load(path, {})
        dirty = False
        for gid, g in d.items():
            if g.get("graded") or gid not in boxes:
                continue
            b = boxes[gid]
            t = g["team"]
            hb, ab = b["teams"].get(t["home_id"]), b["teams"].get(t["away_id"])
            mins48 = (48 + 5 * (b.get("periods", 4) - 4)) / 48
            pace = ((poss_of(hb) + poss_of(ab)) / 2 / mins48) if hb and ab else None
            t.update({"act_home": b["hs"], "act_away": b["as"], "act_pace": round(pace, 1) if pace else None})
            by_id = {p["id"]: p for p in b["players"]}
            for p in g["props"]:
                row = by_id.get(p["id"])
                if not row:
                    p["act"] = None
                    p["act_min"] = 0
                    continue
                p["act"] = row["pts"] + row["reb"] + row["ast"] if p["stat"] == "pra" else row.get(p["stat"], 0)
                p["act_min"] = row["min"]
            g["graded"] = True
            dirty = True
            changed += 1
        if dirty:
            _save(path, d)
    return changed


def _all_graded(root):
    out = []
    for path in sorted(glob.glob(os.path.join(preds_dir(root), "*.json"))):
        day = os.path.basename(path)[:-5]
        for gid, g in _load(path, {}).items():
            if g.get("graded"):
                out.append((day, gid, g))
    return out


# --------------------------------------------------------------------------- learning

def _shrink(obs, n, n0, prior):
    return (obs * n + prior * n0) / (n + n0)


def _fit_trust(rows):
    """rows: (p_ours, p_market, outcome 0/1). Best k for p = mkt + k (ours - mkt), by log-likelihood."""
    if not rows:
        return 1.0
    best, best_ll = 1.0, -1e18
    for i in range(0, 31):
        k = i * 0.05
        ll = 0.0
        for po, pm, y in rows:
            p = min(0.98, max(0.02, pm + k * (po - pm)))
            ll += math.log(p if y else 1 - p)
        if ll > best_ll:
            best, best_ll = k, ll
    return best


def learn(root):
    graded = _all_graded(root)
    cal = json.loads(json.dumps(IDENTITY))
    # player props
    by_stat = {k: [0.0, 0.0, 0] for k in STATS}
    trust_rows = []
    for _, _, g in graded:
        for p in g["props"]:
            if p.get("act") is None or (p.get("act_min") or 0) < 1:
                continue
            s = by_stat[p["stat"]]
            s[0] += p["act"]
            s[1] += p["raw"]
            s[2] += 1
            if p["act"] != p["line"]:
                trust_rows.append((p["p_over_raw"], p["mk_over"], 1 if p["act"] > p["line"] else 0))
    n_props = 0
    for k, (act, raw, n) in by_stat.items():
        n_props += n
        if n and raw:
            obs = max(0.8, min(1.2, act / raw))
            cal["prop_bias"][k] = round(max(0.85, min(1.15, _shrink(obs, n, N0_PROP_BIAS, 1.0))), 4)
    cal["prop_trust"] = round(_shrink(_fit_trust(trust_rows), len(trust_rows), N0_PROP_TRUST, 1.0), 3)
    cal["n_props"] = n_props
    # games
    tot_err, mar_err, s_rows, t_rows = [], [], [], []
    for _, _, g in graded:
        t = g["team"]
        if t.get("act_home") is None:
            continue
        act_tot, act_mar = t["act_home"] + t["act_away"], t["act_home"] - t["act_away"]
        tot_err.append(act_tot - t["raw_total"])
        mar_err.append(act_mar - t["raw_margin"])
        if t.get("mkt_spread") is not None:
            s_rows.append((t["raw_margin"], -t["mkt_spread"], act_mar))
        if t.get("mkt_total"):
            t_rows.append((t["raw_total"], t["mkt_total"], act_tot))
    n = len(tot_err)
    cal["n_games"] = n
    if n:
        cal["total_bias"] = round(max(-6, min(6, _shrink(sum(tot_err) / n, n, N0_GAMES, 0.0))), 2)
        cal["margin_bias"] = round(max(-3, min(3, _shrink(sum(mar_err) / n, n, N0_GAMES, 0.0))), 2)

    def fit_line(rows):
        # least-squares k in: actual - mkt = k (ours - mkt)
        num = sum((o - m) * (a - m) for o, m, a in rows)
        den = sum((o - m) ** 2 for o, m, a in rows)
        return max(0.0, min(1.5, num / den)) if den else 1.0
    if s_rows:
        cal["spread_trust"] = round(_shrink(fit_line(s_rows), len(s_rows), N0_GAMES, 1.0), 3)
    if t_rows:
        cal["total_trust"] = round(_shrink(fit_line(t_rows), len(t_rows), N0_GAMES, 1.0), 3)
    cal["updated"] = dt.datetime.now(dt.timezone.utc).isoformat()
    _save(os.path.join(root, "results", "calibration.json"), cal)
    hist_path = os.path.join(root, "results", "calibration_history.json")
    hist = _load(hist_path, [])
    day = graded[-1][0] if graded else None
    if day and (not hist or hist[-1].get("day") != day):
        hist.append({"day": day, **{k: v for k, v in cal.items() if k != "updated"}})
        _save(hist_path, hist)
    return cal


# --------------------------------------------------------------------------- daily review

def review(root, teams_abbr):
    graded = _all_graded(root)
    if not graded:
        return None
    day = graded[-1][0]
    games = [(gid, g) for d, gid, g in graded if d == day]
    props = [p for _, g in games for p in g["props"] if p.get("act") is not None and (p.get("act_min") or 0) >= 1]
    dnp = [p for _, g in games for p in g["props"] if p.get("act") is None or (p.get("act_min") or 0) < 1]
    out = {"day": day, "games": len(games), "props": len(props), "dnp": len(dnp)}
    if props:
        closer = sum(1 for p in props if abs(p["act"] - p["proj"]) < abs(p["act"] - p["line"]))
        tie = sum(1 for p in props if abs(p["act"] - p["proj"]) == abs(p["act"] - p["line"]))
        out["prop_beat_line"] = round(closer / max(1, len(props) - tie), 3)
        out["prop_bias"] = {}
        for k in STATS:
            L = [p for p in props if p["stat"] == k]
            if L:
                out["prop_bias"][k] = {"n": len(L), "proj": round(sum(p["raw"] for p in L) / len(L), 2),
                                       "act": round(sum(p["act"] for p in L) / len(L), 2),
                                       "line": round(sum(p["line"] for p in L) / len(L), 2)}
        misses = []
        for p in props:
            err = p["act"] - p["proj"]
            dm = (p["act_min"] or 0) - p["min"]
            if abs(dm) >= 6:
                why = (f"minutes: played {p['act_min']:.0f} vs {p['min']:.0f} projected"
                       + (" (blowout, foul trouble or injury?)" if dm < 0 else " (bigger role than expected)"))
            else:
                why = f"output per minute (minutes were right: {p['act_min']:.0f} vs {p['min']:.0f}); mostly shooting variance"
            misses.append({"name": p["name"], "team": p["team"], "stat": p["stat"], "line": p["line"],
                           "proj": p["proj"], "act": p["act"], "err": round(err, 1),
                           "rel": abs(err) / max(p["line"], 1), "why": why,
                           "kind": "minutes" if abs(dm) >= 6 else "variance"})
        misses.sort(key=lambda x: -x["rel"])
        out["misses"] = misses[:12]
        out["minutes_share"] = round(sum(1 for m in misses if m["kind"] == "minutes") / len(misses), 3)
        out["min_mae"] = round(sum(abs((p["act_min"] or 0) - p["min"]) for p in props) / len(props), 1)
    tg = []
    for gid, g in games:
        t = g["team"]
        if t.get("act_home") is None:
            continue
        act_tot = t["act_home"] + t["act_away"]
        pace_err = (t["act_pace"] - t["proj_pace"]) if t.get("act_pace") and t.get("proj_pace") else None
        tg.append({"gid": gid, "home": t["home"], "away": t["away"], "act": f"{t['act_away']}-{t['act_home']}",
                   "our_total": t["total"], "mkt_total": t.get("mkt_total"), "act_total": act_tot,
                   "our_margin": round(t["margin"], 1), "mkt_margin": None if t.get("mkt_spread") is None else -t["mkt_spread"],
                   "act_margin": t["act_home"] - t["act_away"],
                   "pace_err": round(pace_err, 1) if pace_err is not None else None,
                   "why": ("pace: game was " + (f"{abs(pace_err):.0f} possessions {'faster' if pace_err > 0 else 'slower'}"
                           " than projected") if pace_err is not None and abs(pace_err) >= 4 else "shooting/efficiency, not pace")})
    out["team_games"] = tg
    if tg:
        tl = [x for x in tg if x["mkt_total"]]
        out["total_beat_line"] = round(sum(1 for x in tl if abs(x["act_total"] - x["our_total"]) < abs(x["act_total"] - x["mkt_total"])) / len(tl), 3) if tl else None
        sl = [x for x in tg if x["mkt_margin"] is not None]
        out["margin_beat_line"] = round(sum(1 for x in sl if abs(x["act_margin"] - x["our_margin"]) < abs(x["act_margin"] - x["mkt_margin"])) / len(sl), 3) if sl else None
    hist = _load(os.path.join(root, "results", "calibration_history.json"), [])
    out["history"] = hist[-30:]
    return out
