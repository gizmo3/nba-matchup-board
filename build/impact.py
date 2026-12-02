"""Player impact ratings and lineup-adjusted team ratings.

impact (points per 48 minutes, vs an average player) blends:
  - on/off: team margin per 48 with the player on court minus with him off (from box-score +/-)
  - box:    a ridge regression, fitted on this season, that predicts on/off from per-36 box stats
The noisier on/off gets more weight as a player's minutes grow (reliability = min / (min + 1200)).
Impact is split into offence and defence using the offensive vs defensive part of the box model.

Team rating tonight = season rating + sum over players of impact x (tonight's share of the 48 minutes
minus his season share with this team). Shares always sum to 5, so this measures who is in and out."""
from collections import defaultdict

FEATS = ("pts", "fga", "fta", "tpm", "oreb", "dreb", "ast", "stl", "blk", "tov", "pf")
OFF_FEATS = {"pts", "fga", "fta", "tpm", "oreb", "ast", "tov"}
RIDGE = 6.0
ONOFF_K = 1200.0


def _solve(A, b):
    n = len(b)
    M = [row[:] + [b[i]] for i, row in enumerate(A)]
    for c in range(n):
        p = max(range(c, n), key=lambda r: abs(M[r][c]))
        M[c], M[p] = M[p], M[c]
        if abs(M[c][c]) < 1e-12:
            continue
        for r in range(n):
            if r != c:
                f = M[r][c] / M[c][c]
                for k in range(c, n + 1):
                    M[r][k] -= f * M[c][k]
    return [M[i][n] / M[i][i] if abs(M[i][i]) > 1e-12 else 0.0 for i in range(n)]


def player_seasons(boxes, before=None):
    """Per player totals (all teams) + per (player, team) minutes; on/off inputs from box +/-."""
    P = defaultdict(lambda: defaultdict(float))
    team_min = defaultdict(float)      # (pid, tid) -> minutes
    team_games = defaultdict(int)      # tid -> games
    for g in boxes.values():
        if before and g["date"] >= before:
            continue
        if len(g.get("teams", {})) != 2:
            continue
        gmin = 48 + 5 * (g.get("periods", 4) - 4)
        margin = {g["home"]: g["hs"] - g["as"], g["away"]: g["as"] - g["hs"]}
        for t in (g["home"], g["away"]):
            team_games[t] += 1
        for p in g["players"]:
            if not p.get("id") or p["min"] <= 0:
                continue
            d = P[p["id"]]
            d["min"] += p["min"]
            d["pm"] += p.get("pm", 0) or 0
            d["team_margin"] += margin[p["t"]]
            d["game_min"] += gmin
            d["gp"] += 1
            for k in FEATS:
                d[k] += p.get(k, 0) or 0
            team_min[(p["id"], p["t"])] += p["min"]
    return P, team_min, team_games


def fit_impacts(P):
    """Returns {pid: {"impact", "off", "def", "onoff", "box", "min"}} in points per 48 minutes."""
    rows = []
    for pid, d in P.items():
        if d["min"] < 150:
            continue
        on = d["pm"] / d["min"] * 48
        off_min = d["game_min"] - d["min"]
        off = (d["team_margin"] - d["pm"]) / off_min * 48 if off_min > 30 else on
        x = [d[k] / d["min"] * 36 for k in FEATS]
        rows.append((pid, x, on - off, d["min"]))
    if len(rows) < 30:
        return {}
    nf = len(FEATS)
    # centre features (minutes-weighted) so the intercept is the average player
    W = sum(r[3] for r in rows)
    mu = [sum(r[1][i] * r[3] for r in rows) / W for i in range(nf)]
    sd = [max(1e-6, (sum(((r[1][i] - mu[i]) ** 2) * r[3] for r in rows) / W) ** 0.5) for i in range(nf)]
    A = [[0.0] * nf for _ in range(nf)]
    b = [0.0] * nf
    ybar = sum(r[2] * r[3] for r in rows) / W
    for _, x, y, w in rows:
        z = [(x[i] - mu[i]) / sd[i] for i in range(nf)]
        for i in range(nf):
            b[i] += w * z[i] * (y - ybar)
            for j in range(nf):
                A[i][j] += w * z[i] * z[j]
    lam = RIDGE * W / len(rows)
    for i in range(nf):
        A[i][i] += lam
    beta = _solve(A, b)
    out = {}
    for pid, d in P.items():
        if d["min"] <= 0:
            continue
        x = [d[k] / d["min"] * 36 for k in FEATS]
        z = [(x[i] - mu[i]) / sd[i] for i in range(nf)]
        parts = [beta[i] * z[i] for i in range(nf)]
        box = sum(parts)
        box_off = sum(p for i, p in enumerate(parts) if FEATS[i] in OFF_FEATS)
        on = d["pm"] / d["min"] * 48
        off_min = d["game_min"] - d["min"]
        onoff = (on - ((d["team_margin"] - d["pm"]) / off_min * 48)) - ybar if off_min > 30 else box
        rel = d["min"] / (d["min"] + ONOFF_K)
        imp = rel * onoff + (1 - rel) * box
        imp *= d["min"] / (d["min"] + 150)  # little-used players pulled toward average
        imp = max(-10.0, min(12.0, imp))
        off_share = 0.5 if abs(box) < 0.5 else max(0.0, min(1.0, box_off / box if box else 0.5))
        out[pid] = {"impact": round(imp, 2), "off": round(imp * off_share, 2), "def": round(imp * (1 - off_share), 2),
                    "onoff": round(onoff, 2), "box": round(box, 2), "min": round(d["min"], 0)}
    return out


def lineup_adjustment(tid, tonight_min, impacts, team_min, team_games):
    """Points per 48 minutes (offence, defence) vs the team's season baseline, given tonight's minutes.
    tonight_min: {pid: projected minutes}; scaled so the team plays 240."""
    tot = sum(tonight_min.values())
    if tot <= 0:
        return 0.0, 0.0, []
    scale = 240.0 / tot
    gp = team_games.get(tid) or 1
    pids = set(tonight_min) | {pid for (pid, t) in team_min if t == tid}
    o = d = 0.0
    items = []
    for pid in pids:
        imp = impacts.get(pid)
        if not imp:
            continue
        s_now = tonight_min.get(pid, 0) * scale / 48
        s_season = team_min.get((pid, tid), 0) / gp / 48
        ds = s_now - s_season
        if abs(ds) < 0.02:
            continue
        o += imp["off"] * ds
        d += imp["def"] * ds
        items.append({"id": pid, "ds": round(ds, 3), "pts": round(imp["impact"] * ds, 2)})
    items.sort(key=lambda x: -abs(x["pts"]))
    return o, d, items

