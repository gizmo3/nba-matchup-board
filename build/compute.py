"""Turns cached box scores + live feeds into the numbers shown on the site.
Mirrors the NBA module of the game-simulator skill (form vs norm, schedule spot,
team baseline, mismatches, DvP, injuries, baseline expected points)."""
import datetime as dt
import math
from collections import defaultdict
from zoneinfo import ZoneInfo

from sources import ALTITUDE_HOMES, american_to_decimal, norm_name

ET = ZoneInfo("America/New_York")
ZONES = ("ra", "paint", "mid", "c3", "ab3")
ZONE_LABEL = {"ra": "Restricted area", "paint": "Paint (non-RA)", "mid": "Mid-range",
              "c3": "Corner 3", "ab3": "Above-break 3"}
BOXK = ("fgm", "fga", "tpm", "tpa", "ftm", "fta", "oreb", "dreb", "reb", "ast", "stl", "blk", "tov", "pf",
        "paint", "fb", "bench", "sec", "pot")
POS5 = ("PG", "SG", "SF", "PF", "C")
LEAGUE_3P, LEAGUE_2P = 0.36, 0.535
MARGIN_SD = 13.5

# key, label, format, which direction is "good" for the team
TEAM_METRICS = [
    ("w_pct", "Win %", "pct", "high"), ("ppg", "Points / g", "f1", "high"), ("opp_ppg", "Opp points / g", "f1", "low"),
    ("mov", "Avg margin", "sf1", "high"), ("pace", "Pace", "f1", None), ("ortg", "Off rating", "f1", "high"),
    ("drtg", "Def rating", "f1", "low"), ("net", "Net rating", "sf1", "high"),
    ("efg", "eFG%", "pct", "high"), ("opp_efg", "Opp eFG%", "pct", "low"),
    ("fg_pct", "FG%", "pct", "high"), ("opp_fg_pct", "Opp FG%", "pct", "low"),
    ("tp_pct", "3P%", "pct", "high"), ("opp_tp_pct", "Opp 3P%", "pct", "low"),
    ("tpa", "3PA / g", "f1", None), ("opp_tpa", "Opp 3PA / g", "f1", "low"),
    ("tpa_rate", "3PA rate", "pct", None), ("opp_tpa_rate", "Opp 3PA rate", "pct", "low"),
    ("ft_pct", "FT%", "pct", "high"), ("ft_rate", "FT rate (FTA/FGA)", "pct", "high"),
    ("opp_ft_rate", "Opp FT rate", "pct", "low"), ("tov", "Turnovers / g", "f1", "low"),
    ("tov_pct", "TOV% (per 100 poss)", "f1", "low"), ("opp_tov_pct", "Forced TOV%", "f1", "high"),
    ("stl", "Steals / g", "f1", "high"), ("blk", "Blocks / g", "f1", "high"), ("ast", "Assists / g", "f1", "high"),
    ("oreb_pct", "OREB%", "pct", "high"), ("dreb_pct", "DREB%", "pct", "high"),
    ("opp_oreb_pct", "Opp OREB%", "pct", "low"),
    ("paint", "Paint pts / g", "f1", "high"), ("opp_paint", "Opp paint pts / g", "f1", "low"),
    ("fb", "Fast-break pts / g", "f1", "high"), ("opp_fb", "Opp fast-break pts / g", "f1", "low"),
    ("sec", "2nd-chance pts / g", "f1", "high"), ("opp_sec", "Opp 2nd-chance pts / g", "f1", "low"),
    ("pot", "Pts off TO / g", "f1", "high"), ("opp_pot", "Opp pts off TO / g", "f1", "low"),
    ("bench", "Bench pts / g", "f1", "high"), ("opp_bench", "Opp bench pts / g", "f1", "low"),
]
for _z in ZONES:
    TEAM_METRICS += [
        (f"{_z}_fga", f"{ZONE_LABEL[_z]} FGA / g", "f1", None),
        (f"{_z}_rate", f"{ZONE_LABEL[_z]} share of FGA", "pct", None),
        (f"{_z}_pct", f"{ZONE_LABEL[_z]} FG%", "pct", "high"),
        (f"opp_{_z}_fga", f"Opp {ZONE_LABEL[_z]} FGA / g", "f1", "low"),
        (f"opp_{_z}_rate", f"Opp {ZONE_LABEL[_z]} share", "pct", "low"),
        (f"opp_{_z}_pct", f"Opp {ZONE_LABEL[_z]} FG%", "pct", "low"),
    ]
METRIC_KEYS = [m[0] for m in TEAM_METRICS]

# label, offence metric, defence metric (what that defence allows), sign (+1: higher both = good for offence)
MISMATCHES = [
    ("Shooting efficiency (eFG%)", "efg", "opp_efg", 1),
    ("3PT volume", "tpa_rate", "opp_tpa_rate", 1),
    ("3PT accuracy", "tp_pct", "opp_tp_pct", 1),
    ("Corner 3s", "c3_rate", "opp_c3_rate", 1),
    ("Rim attempts", "ra_rate", "opp_ra_rate", 1),
    ("Rim finishing vs rim protection", "ra_pct", "opp_ra_pct", 1),
    ("Paint scoring", "paint", "opp_paint", 1),
    ("Mid-range", "mid_pct", "opp_mid_pct", 1),
    ("Offensive rebounding", "oreb_pct", "opp_oreb_pct", 1),
    ("Second-chance points", "sec", "opp_sec", 1),
    ("Ball security vs pressure", "tov_pct", "opp_tov_pct", -1),
    ("Transition", "fb", "opp_fb", 1),
    ("Getting to the line", "ft_rate", "opp_ft_rate", 1),
    ("Bench scoring", "bench", "opp_bench", 1),
]

OUT_STATUSES = {"out", "doubtful", "suspension", "inactive", "not with team"}
Q_STATUSES = {"day-to-day", "questionable", "probable", "game time decision", "gtd"}


def parse_dt(s):
    s = s.replace("Z", "+00:00")
    if len(s) == 22 and s[16] == "+":  # 2026-10-20T23:00+00:00
        s = s[:16] + ":00" + s[16:]
    return dt.datetime.fromisoformat(s)


def et_date(s):
    return parse_dt(s).astimezone(ET).date()


def r(x, n=1):
    return None if x is None else round(x, n)


def div(a, b):
    return a / b if b else None


def phi(x):
    return 0.5 * (1 + math.erf(x / math.sqrt(2)))


# --------------------------------------------------------------------------- team aggregation

def team_rows(boxes):
    rows = defaultdict(list)
    for g in boxes.values():
        if len(g.get("teams", {})) != 2 or g["hs"] + g["as"] == 0:
            continue
        for tid in (g["home"], g["away"]):
            oid = g["away"] if tid == g["home"] else g["home"]
            is_home = tid == g["home"]
            rows[tid].append({
                "gid": g["id"], "date": g["date"], "opp": oid,
                "site": "N" if g.get("neutral") else ("H" if is_home else "A"),
                "pts": g["hs"] if is_home else g["as"], "opts": g["as"] if is_home else g["hs"],
                "own": g["teams"][tid], "oppb": g["teams"][oid], "periods": g.get("periods", 4),
                "odds": g.get("odds"), "is_home": is_home, "clutch": g.get("clutch")})
    for tid in rows:
        rows[tid].sort(key=lambda x: x["date"])
    return rows


def poss_of(b):
    return b["fga"] - b["oreb"] + b["tov"] + 0.44 * b["fta"]


def agg(rows):
    n = len(rows)
    if not n:
        return None
    S = defaultdict(float)
    for x in rows:
        o, d = x["own"], x["oppb"]
        S["poss"] += (poss_of(o) + poss_of(d)) / 2
        S["min48"] += (48 + 5 * (x["periods"] - 4)) / 48
        S["pts"] += x["pts"]
        S["opts"] += x["opts"]
        S["w"] += 1 if x["pts"] > x["opts"] else 0
        for k in BOXK:
            S[k] += o.get(k, 0) or 0
            S["o_" + k] += d.get(k, 0) or 0
        for z in ZONES:
            for pre, b in (("", o), ("o_", d)):
                zz = (b.get("zones") or {}).get(z, [0, 0])
                S[f"{pre}z_{z}_m"] += zz[0]
                S[f"{pre}z_{z}_a"] += zz[1]
    m = {"gp": n, "w": int(S["w"]), "l": n - int(S["w"])}
    m["w_pct"] = S["w"] / n
    m["ppg"] = S["pts"] / n
    m["opp_ppg"] = S["opts"] / n
    m["mov"] = m["ppg"] - m["opp_ppg"]
    m["pace"] = S["poss"] / S["min48"]
    m["ortg"] = 100 * S["pts"] / S["poss"]
    m["drtg"] = 100 * S["opts"] / S["poss"]
    m["net"] = m["ortg"] - m["drtg"]
    m["efg"] = div(S["fgm"] + 0.5 * S["tpm"], S["fga"])
    m["opp_efg"] = div(S["o_fgm"] + 0.5 * S["o_tpm"], S["o_fga"])
    m["fg_pct"] = div(S["fgm"], S["fga"])
    m["opp_fg_pct"] = div(S["o_fgm"], S["o_fga"])
    m["tp_pct"] = div(S["tpm"], S["tpa"])
    m["opp_tp_pct"] = div(S["o_tpm"], S["o_tpa"])
    m["tpa"] = S["tpa"] / n
    m["opp_tpa"] = S["o_tpa"] / n
    m["tpa_rate"] = div(S["tpa"], S["fga"])
    m["opp_tpa_rate"] = div(S["o_tpa"], S["o_fga"])
    m["ft_pct"] = div(S["ftm"], S["fta"])
    m["ft_rate"] = div(S["fta"], S["fga"])
    m["opp_ft_rate"] = div(S["o_fta"], S["o_fga"])
    m["tov"] = S["tov"] / n
    m["tov_pct"] = 100 * S["tov"] / S["poss"]
    m["opp_tov_pct"] = 100 * S["o_tov"] / S["poss"]
    for k in ("stl", "blk", "ast", "fga", "fta"):
        m[k] = S[k] / n
    m["oreb_pct"] = div(S["oreb"], S["oreb"] + S["o_dreb"])
    m["dreb_pct"] = div(S["dreb"], S["dreb"] + S["o_oreb"])
    m["opp_oreb_pct"] = None if m["dreb_pct"] is None else 1 - m["dreb_pct"]
    for k in ("paint", "fb", "sec", "pot", "bench"):
        m[k] = S[k] / n
        m["opp_" + k] = S["o_" + k] / n
    for z in ZONES:
        for pre, sp in (("", ""), ("opp_", "o_")):
            a = S[f"{sp}z_{z}_a"]
            tot = sum(S[f"{sp}z_{zz}_a"] for zz in ZONES)
            m[f"{pre}{z}_fga"] = a / n
            m[f"{pre}{z}_rate"] = div(a, tot)
            m[f"{pre}{z}_pct"] = div(S[f"{sp}z_{z}_m"], a)
    m["poss"] = S["poss"] / n
    return m


def records(rows):
    """ATS, O/U, close games, clutch games, home/road W-L."""
    res = {"ats": [0, 0, 0], "ou": [0, 0, 0], "close": [0, 0], "clutch": [0, 0], "home": [0, 0], "road": [0, 0],
           "ats_margin": 0.0, "ats_n": 0}
    for x in rows:
        win = x["pts"] > x["opts"]
        if x["site"] == "H":
            res["home"][0 if win else 1] += 1
        elif x["site"] == "A":
            res["road"][0 if win else 1] += 1
        if abs(x["pts"] - x["opts"]) <= 5:
            res["close"][0 if win else 1] += 1
        if x.get("clutch"):
            res["clutch"][0 if win else 1] += 1
        o = x.get("odds") or {}
        if o.get("spread") is not None:
            sp = o["spread"] if x["is_home"] else -o["spread"]
            cover = x["pts"] - x["opts"] + sp
            res["ats"][0 if cover > 0 else (1 if cover < 0 else 2)] += 1
            res["ats_margin"] += cover
            res["ats_n"] += 1
        if o.get("total"):
            tot = x["pts"] + x["opts"] - o["total"]
            res["ou"][0 if tot > 0 else (1 if tot < 0 else 2)] += 1
    res["ats_margin"] = r(div(res["ats_margin"], res["ats_n"]), 1)
    return res


def srs(rows_by_team):
    mov = {t: sum(x["pts"] - x["opts"] for x in rs) / len(rs) for t, rs in rows_by_team.items() if rs}
    rating = dict(mov)
    for _ in range(100):
        new = {}
        for t, rs in rows_by_team.items():
            if not rs:
                continue
            sos = sum(rating.get(x["opp"], 0) for x in rs) / len(rs)
            new[t] = mov[t] + sos
        mean = sum(new.values()) / len(new)
        rating = {t: v - mean for t, v in new.items()}
    sos = {t: sum(rating.get(x["opp"], 0) for x in rs) / len(rs) for t, rs in rows_by_team.items() if rs}
    return rating, sos


def league_avgs(metrics_by_team):
    out = {}
    for k in METRIC_KEYS:
        vals = [m[k] for m in metrics_by_team.values() if m and m.get(k) is not None]
        if vals:
            mean = sum(vals) / len(vals)
            sd = math.sqrt(sum((v - mean) ** 2 for v in vals) / len(vals)) or 1e-9
            out[k] = {"avg": mean, "sd": sd}
    return out


def ranks(metrics_by_team):
    out = defaultdict(dict)
    for k, _, _, better in TEAM_METRICS:
        vals = [(t, m[k]) for t, m in metrics_by_team.items() if m and m.get(k) is not None]
        vals.sort(key=lambda x: x[1], reverse=(better != "low"))
        for i, (t, _) in enumerate(vals):
            out[t][k] = i + 1
    return out


# --------------------------------------------------------------------------- players

def player_game_rows(boxes):
    rows = defaultdict(list)
    for g in boxes.values():
        if len(g.get("teams", {})) != 2:
            continue
        tm_min = 240 + 25 * (g.get("periods", 4) - 4)
        for p in g["players"]:
            tb = g["teams"].get(p["t"])
            if not tb or not p.get("id"):
                continue
            rows[p["id"]].append({**p, "date": g["date"], "gid": g["id"], "tm_min": tm_min,
                                  "tm_fga": tb["fga"], "tm_fta": tb["fta"], "tm_tov": tb["tov"],
                                  "zones": (g.get("pzones") or {}).get(p["id"])})
    for pid in rows:
        rows[pid].sort(key=lambda x: x["date"])
    return rows


def pagg(rows):
    n = len(rows)
    if not n:
        return None
    S = defaultdict(float)
    for x in rows:
        for k in ("min", "pts", "fgm", "fga", "tpm", "tpa", "ftm", "fta", "oreb", "dreb", "reb", "ast", "stl",
                  "blk", "tov", "pf", "pm", "st"):
            S[k] += x.get(k, 0) or 0
        S["usg_num"] += (x["fga"] + 0.44 * x["fta"] + x["tov"]) * (x["tm_min"] / 5)
        S["usg_den"] += x["min"] * (x["tm_fga"] + 0.44 * x["tm_fta"] + x["tm_tov"])
    m = {"gp": n, "gs": int(S["st"])}
    for k in ("min", "pts", "fgm", "fga", "tpm", "tpa", "ftm", "fta", "oreb", "dreb", "reb", "ast", "stl", "blk",
              "tov", "pf", "pm"):
        m[k] = S[k] / n
    m["fg_pct"] = div(S["fgm"], S["fga"])
    m["tp_pct"] = div(S["tpm"], S["tpa"])
    m["ft_pct"] = div(S["ftm"], S["fta"])
    m["two_pct"] = div(S["fgm"] - S["tpm"], S["fga"] - S["tpa"])
    m["ts"] = div(S["pts"], 2 * (S["fga"] + 0.44 * S["fta"]))
    m["usg"] = 100 * div(S["usg_num"], S["usg_den"]) if S["usg_den"] else None
    m["pra"] = m["pts"] + m["reb"] + m["ast"]
    m["tot_tpa"] = S["tpa"]
    m["tot_2pa"] = S["fga"] - S["tpa"]
    return m


def shrink(m_made, m_att, prior, k):
    return (m_made + prior * k) / (m_att + k)


def player_profile(pid, rows, career):
    season = pagg(rows)
    l5 = pagg(rows[-5:])
    prof = {"season": round_dict(season), "l5": round_dict(l5)}
    car = (career or {}).get("car") or {}
    prev = (career or {}).get("prev") or {}
    car3 = shrink(car.get("tpm", 0), car.get("tpa", 0), LEAGUE_3P, 100)
    car2 = shrink(car.get("fgm", 0) - car.get("tpm", 0), car.get("fga", 0) - car.get("tpa", 0), LEAGUE_2P, 60)
    prof["career"] = {"tp_pct": r(div(car.get("tpm", 0), car.get("tpa", 0)), 3), "tpa": car.get("tpa", 0),
                      "fg_pct": r(div(car.get("fgm", 0), car.get("fga", 0)), 3), "gp": car.get("gp", 0),
                      "ppg": r(div(car.get("pts", 0), car.get("gp", 0)), 1)}
    prof["prev"] = {"tp_pct": r(div(prev.get("tpm", 0), prev.get("tpa", 0)), 3), "tpa": prev.get("tpa", 0),
                    "fg_pct": r(div(prev.get("fgm", 0), prev.get("fga", 0)), 3), "gp": prev.get("gp", 0),
                    "ppg": r(div(prev.get("pts", 0), prev.get("gp", 0)), 1),
                    "mpg": r(div(prev.get("min", 0), prev.get("gp", 0)), 1)}
    flags = []
    if season:
        s_tpm, s_tpa = season["tpm"] * season["gp"], season["tpa"] * season["gp"]
        s_2pm = (season["fgm"] - season["tpm"]) * season["gp"]
        s_2pa = (season["fga"] - season["tpa"]) * season["gp"]
        exp3 = shrink(s_tpm, s_tpa, car3, 150)
        exp2 = shrink(s_2pm, s_2pa, car2, 100)
        prof["exp_tp"] = r(exp3, 3)
        prof["exp_two"] = r(exp2, 3)
        if l5 and l5["gp"] >= 3:
            l5_tpa = l5["tpa"] * l5["gp"]
            if l5_tpa >= 10 and l5["tp_pct"] is not None:
                d = l5["tp_pct"] - exp3
                if d <= -0.08:
                    flags.append(["cold", f"3P% {l5['tp_pct']*100:.0f}% last 5 vs {exp3*100:.0f}% expected: due to bounce back"])
                elif d >= 0.08:
                    flags.append(["hot", f"3P% {l5['tp_pct']*100:.0f}% last 5 vs {exp3*100:.0f}% expected: expect regression"])
            if season["gp"] >= 5:
                dm = l5["min"] - season["min"]
                if dm >= 5:
                    flags.append(["info", f"Minutes up: {l5['min']:.0f} last 5 vs {season['min']:.0f} season (role change?)"])
                elif dm <= -5:
                    flags.append(["info", f"Minutes down: {l5['min']:.0f} last 5 vs {season['min']:.0f} season"])
                if l5.get("usg") and season.get("usg") and abs(l5["usg"] - season["usg"]) >= 4:
                    flags.append(["info", f"Usage {'up' if l5['usg'] > season['usg'] else 'down'}: "
                                          f"{l5['usg']:.0f}% last 5 vs {season['usg']:.0f}% season"])
        if s_tpa >= 40 and season["tp_pct"] is not None and car.get("tpa", 0) >= 150:
            cp = car["tpm"] / car["tpa"]
            d = season["tp_pct"] - cp
            if abs(d) >= 0.05:
                flags.append(["hot" if d > 0 else "cold",
                              f"Season 3P% {season['tp_pct']*100:.0f}% vs career {cp*100:.0f}%: expect drift "
                              f"{'down' if d > 0 else 'up'}"])
        z = defaultdict(lambda: [0, 0])
        for x in rows:
            for k, v in (x.get("zones") or {}).items():
                z[k][0] += v[0]
                z[k][1] += v[1]
        tot = sum(v[1] for v in z.values())
        prof["zones"] = {k: {"fga": r(v[1] / season["gp"], 1), "pct": r(div(v[0], v[1]), 3),
                             "share": r(div(v[1], tot), 3)} for k, v in z.items()}
    prof["flags"] = flags
    prof["last_games"] = [{"date": x["date"], "gid": x["gid"], "min": x["min"], "pts": x["pts"], "reb": x["reb"],
                           "ast": x["ast"], "fg": f"{x['fgm']}-{x['fga']}", "tp": f"{x['tpm']}-{x['tpa']}",
                           "st": x["st"]} for x in rows[-5:]][::-1]
    return prof


def round_dict(m, n=3):
    if not m:
        return m
    return {k: (round(v, n) if isinstance(v, float) else v) for k, v in m.items()}


# --------------------------------------------------------------------------- positions & DvP

def pos_weights(name, espn_pos, bbref_pos):
    p = bbref_pos.get(norm_name(name)) if name else None
    if p:
        parts = [x for x in p.replace("/", "-").split("-") if x in POS5]
        if parts:
            return {x: 1 / len(parts) for x in parts}, parts[0]
    ep = (espn_pos or "").upper()
    if ep in POS5:
        return {ep: 1.0}, ep
    if ep == "G":
        return {"PG": 0.5, "SG": 0.5}, "G"
    if ep == "F":
        return {"SF": 0.5, "PF": 0.5}, "F"
    if ep in ("C", "FC", "C-F"):
        return {"C": 1.0}, "C"
    return {"SF": 0.5, "PF": 0.5}, "F"


DVP_STATS = ("pts", "reb", "ast", "tpm", "pra", "fgm", "fga", "tov", "stl", "blk", "min")


def dvp(boxes, bbref_pos, gp_by_team):
    acc = defaultdict(lambda: defaultdict(lambda: defaultdict(float)))
    for g in boxes.values():
        if len(g.get("teams", {})) != 2:
            continue
        for p in g["players"]:
            d_tid = g["away"] if p["t"] == g["home"] else g["home"]
            w, _ = pos_weights(p.get("name"), p.get("pos"), bbref_pos)
            vals = dict(p)
            vals["pra"] = p["pts"] + p["reb"] + p["ast"]
            for pos, wt in w.items():
                for k in DVP_STATS:
                    acc[d_tid][pos][k] += (vals.get(k) or 0) * wt
    per_game = {}
    for t, poss in acc.items():
        gp = gp_by_team.get(t) or 1
        per_game[t] = {pos: {k: v / gp for k, v in st.items()} for pos, st in poss.items()}
    lg = {}
    for pos in POS5:
        lg[pos] = {}
        for k in DVP_STATS:
            vals = [per_game[t][pos][k] for t in per_game if pos in per_game[t]]
            lg[pos][k] = sum(vals) / len(vals) if vals else 0
        lg[pos]["fg_pct"] = div(lg[pos]["fgm"], lg[pos]["fga"])
    out = {}
    for t, poss in per_game.items():
        gp = gp_by_team.get(t) or 0
        reg = 0.40 if gp <= 20 else 0.25
        out[t] = {}
        for pos in POS5:
            st = poss.get(pos, {})
            row = {}
            for k in ("pts", "reb", "ast", "tpm", "pra", "tov", "stl", "blk"):
                v = st.get(k, 0)
                L = lg[pos][k]
                raw = div(v, L) or 1
                f = max(0.75, min(1.30, 1 + (raw - 1) * (1 - reg)))
                row[k] = {"v": r(v, 2), "lg": r(L, 2), "f": r(f, 3)}
            fgp = div(st.get("fgm", 0), st.get("fga", 0))
            row["fg_pct"] = {"v": r(fgp, 3), "lg": r(lg[pos]["fg_pct"], 3)}
            out[t][pos] = row
    # ranks: 1 = allows the MOST (best matchup for the offence)
    for pos in POS5:
        for k in ("pts", "reb", "ast", "tpm", "pra"):
            order = sorted(out, key=lambda t: -(out[t][pos][k]["v"] or 0))
            for i, t in enumerate(order):
                out[t][pos][k]["rank"] = i + 1
    return out, lg


# --------------------------------------------------------------------------- schedule spot

def team_schedules(sched):
    by = defaultdict(list)
    for g in sched.values():
        for tid in (g["home"], g["away"]):
            site = "N" if g.get("neutral") else ("H" if tid == g["home"] else "A")
            by[tid].append({"gid": g["id"], "date": g["date"], "site": site,
                            "opp": g["away"] if tid == g["home"] else g["home"], "home": g["home"]})
    for t in by:
        by[t].sort(key=lambda x: x["date"])
    return by


def schedule_spot(tid, gid, gdate, tsched, teams):
    lst = tsched.get(tid, [])
    idx = next((i for i, x in enumerate(lst) if x["gid"] == gid), None)
    if idx is None:
        return None
    cur = lst[idx]
    d0 = et_date(gdate)
    prev = lst[idx - 1] if idx > 0 else None
    nxt = lst[idx + 1] if idx + 1 < len(lst) else None
    rest = (d0 - et_date(prev["date"])).days - 1 if prev else None
    spot = {"rest_days": rest, "b2b_second": rest == 0, "b2b_first": bool(nxt and (et_date(nxt["date"]) - d0).days == 1),
            "site": cur["site"], "prev": None, "next": None}
    if prev:
        spot["prev"] = {"date": prev["date"], "opp": teams[prev["opp"]]["abbr"], "site": prev["site"]}
    if nxt:
        spot["next"] = {"date": nxt["date"], "opp": teams[nxt["opp"]]["abbr"], "site": nxt["site"]}
    # road trip / homestand length up to and including this game
    run = 1
    j = idx - 1
    while j >= 0 and lst[j]["site"] == cur["site"]:
        run += 1
        j -= 1
    total = run
    j = idx + 1
    while j < len(lst) and lst[j]["site"] == cur["site"]:
        total += 1
        j += 1
    spot["trip_game"] = run
    spot["trip_len"] = total
    spot["last7"] = sum(1 for x in lst[:idx] if 0 < (d0 - et_date(x["date"])).days <= 7)
    spot["altitude"] = cur["site"] == "A" and teams[cur["home"]]["abbr"] in ALTITUDE_HOMES
    return spot


# --------------------------------------------------------------------------- form vs norm

def form_check(tid, rows, metrics_all, rank_all, teams, n=5):
    season = metrics_all[tid]
    last = rows[-n:]
    l5 = agg(last)
    if not l5:
        return None
    opps = []
    for x in last[::-1]:
        om = metrics_all.get(x["opp"]) or {}
        opps.append({"abbr": teams[x["opp"]]["abbr"], "site": x["site"], "date": x["date"],
                     "res": ("W" if x["pts"] > x["opts"] else "L") + f" {x['pts']}-{x['opts']}",
                     "rec": f"{om.get('w', 0)}-{om.get('l', 0)}", "net": r(om.get("net"), 1),
                     "net_rank": rank_all.get(x["opp"], {}).get("net"),
                     "drtg_rank": rank_all.get(x["opp"], {}).get("drtg"),
                     "ortg_rank": rank_all.get(x["opp"], {}).get("ortg")})
    opp_net = sum((metrics_all.get(x["opp"]) or {}).get("net", 0) for x in last) / len(last)
    season_opp_net = sum((metrics_all.get(x["opp"]) or {}).get("net", 0) for x in rows) / len(rows)
    dn = l5["net"] - season["net"]
    verdicts = []
    if dn >= 5:
        if opp_net <= -2:
            verdicts.append(["warn", f"Hot (net {l5['net']:+.1f} last {n} vs {season['net']:+.1f}) but vs weak "
                                     f"opponents (avg opp net {opp_net:+.1f}): mostly schedule-inflated"])
        else:
            verdicts.append(["good", f"Hot (net {l5['net']:+.1f} last {n} vs {season['net']:+.1f}) against a "
                                     f"normal-or-tough schedule (avg opp net {opp_net:+.1f}): may be real"])
    elif dn <= -5:
        if opp_net >= 2:
            verdicts.append(["info", f"Cold (net {l5['net']:+.1f} last {n} vs {season['net']:+.1f}) against "
                                     f"tough opponents (avg opp net {opp_net:+.1f}): expect a bounce back"])
        else:
            verdicts.append(["bad", f"Cold (net {l5['net']:+.1f} last {n} vs {season['net']:+.1f}) without a "
                                    f"tough schedule (avg opp net {opp_net:+.1f}): genuine slump?"])
    else:
        verdicts.append(["neutral", f"In line with season (net {l5['net']:+.1f} last {n} vs {season['net']:+.1f})"])
    if l5.get("tp_pct") and season.get("tp_pct"):
        d3 = l5["tp_pct"] - season["tp_pct"]
        if abs(d3) >= 0.04:
            verdicts.append(["hot" if d3 > 0 else "cold",
                             f"3P% {l5['tp_pct']*100:.1f}% last {n} vs {season['tp_pct']*100:.1f}% season: "
                             f"expect {'regression down' if d3 > 0 else 'a bounce back'}"])
    road = [x for x in last if x["site"] == "A"]
    if len(road) >= 4:
        verdicts.append(["info", f"{len(road)} of last {n} on the road (fatigue/travel context)"])
    return {"l5": round_dict(l5), "opps": opps, "opp_net": r(opp_net, 1), "season_opp_net": r(season_opp_net, 1),
            "verdicts": verdicts}


def luck(m):
    pts, opp = m["ppg"], m["opp_ppg"]
    pyth = pts ** 14 / (pts ** 14 + opp ** 14) if pts and opp else 0.5
    exp_w = pyth * m["gp"]
    return {"pyth_pct": r(pyth, 3), "exp_w": r(exp_w, 1), "exp_l": r(m["gp"] - exp_w, 1), "luck": r(m["w"] - exp_w, 1)}


# --------------------------------------------------------------------------- injuries / projection

def inj_class(status):
    s = (status or "").lower()
    if s in OUT_STATUSES:
        return "out"
    if s in Q_STATUSES or "question" in s or "day" in s:
        return "q"
    return "other"


def injury_points(pseason, team_gp):
    """Skill B3: star out -2 to -4, rotation player out -0.2 to -0.8.  ~0.15 x (PPG - 5), scaled by the
    share of team games he has played (if he has missed most games, the ratings already reflect it)."""
    if not pseason or (pseason.get("min") or 0) < 10:
        return 0.0, 0.0
    raw = -min(4.0, max(0.2, 0.15 * (pseason["pts"] - 5)))
    share = min(1.0, pseason["gp"] / team_gp) if team_gp else 1.0
    return raw, raw * share


def devig(h_ml, a_ml):
    dh, da = american_to_decimal(h_ml), american_to_decimal(a_ml)
    if not dh or not da:
        return None
    ih, ia = 1 / dh, 1 / da
    return {"home": ih / (ih + ia), "away": ia / (ih + ia), "overround": ih + ia - 1, "dec_home": dh, "dec_away": da}


LINEUP_WEIGHT = 0.5   # backtested: full player-impact swings overreact; half strength fits best
HOME_COURT = 1.0      # per side (2.0 total), backtested on this season
LINEUP_CAP = 8.0


def projection(home, away, M, lg, spots, lineup, neutral, teams):
    """Expected points. lineup = {team: {"main": (off, def, items), "q": (off, def, items)}} from
    impact.lineup_adjustment: how tonight's players differ from the team's usual rotation, in points
    per 48 minutes (offence added to its own score, defence taken off the opponent's)."""
    def reg(t, k):
        m = M[t]
        w = 0.45 if m["gp"] <= 20 else 0.225
        return m[k] * (1 - w) + lg[k]["avg"] * w
    ph, pa = reg(home, "pace"), reg(away, "pace")
    pace = ph * pa / lg["pace"]["avg"]
    lg_ortg = lg["ortg"]["avg"]
    oh, dh, oa, da = reg(home, "ortg"), reg(home, "drtg"), reg(away, "ortg"), reg(away, "drtg")
    base = {home: pace * (oh * da / lg_ortg) / 100, away: pace * (oa * dh / lg_ortg) / 100}
    adj = {home: [], away: []}
    if not neutral:
        adj[home].append({"label": "Home court", "pts": HOME_COURT, "why": "+1.0 home (backtested)"})
        adj[away].append({"label": "Road", "pts": -HOME_COURT, "why": "-1.0 away (backtested)"})
    for t in (home, away):
        sp = spots.get(t) or {}
        if sp.get("b2b_second"):
            adj[t].append({"label": "2nd night of back-to-back", "pts": -1.25, "why": "Skill B3: -1 to -1.5"})
        if sp.get("site") == "A" and (sp.get("trip_game") or 0) >= 4:
            adj[t].append({"label": f"Game {sp['trip_game']} of road trip", "pts": -0.5,
                           "why": "Skill B3: end of long road trip -0.5"})
        if sp.get("altitude"):
            adj[t].append({"label": "Altitude (visiting DEN/UTA)", "pts": -0.3, "why": "Small altitude tax"})
    other = {home: away, away: home}

    def lineup_pts(t, scen):
        lu = (lineup or {}).get(t) or {}
        lo = lu.get(scen) or lu.get("main")
        lopp = ((lineup or {}).get(other[t]) or {}).get(scen) or ((lineup or {}).get(other[t]) or {}).get("main")
        o = lo[0] if lo else 0.0
        d_opp = lopp[1] if lopp else 0.0
        return max(-LINEUP_CAP, min(LINEUP_CAP, LINEUP_WEIGHT * (o - d_opp)))
    players = {t: ((lineup or {}).get(t) or {}).get("main", (0, 0, []))[2] for t in (home, away)}
    q_items = {t: ((lineup or {}).get(t) or {}).get("q_items", []) for t in (home, away)}
    res = {}
    for scen in ("main", "q"):
        pts = {}
        for t in (home, away):
            pts[t] = base[t] + max(-7, min(7, sum(a["pts"] for a in adj[t]))) + lineup_pts(t, scen)
        margin = pts[home] - pts[away]
        p_home = phi(margin / MARGIN_SD)
        res["main" if scen == "main" else "q_out"] = {
            "home_pts": r(pts[home], 1), "away_pts": r(pts[away], 1), "total": r(pts[home] + pts[away], 1),
            "home_spread": r(-margin, 1), "p_home": r(p_home, 3),
            "fair_home": r(1 / p_home, 2) if p_home > 0.01 else None,
            "fair_away": r(1 / (1 - p_home), 2) if p_home < 0.99 else None}
    return {"pace": r(pace, 1), "pace_inputs": {home: r(ph, 1), away: r(pa, 1), "lg": r(lg["pace"]["avg"], 1)},
            "ratings": {home: {"ortg": r(oh, 1), "drtg": r(dh, 1)}, away: {"ortg": r(oa, 1), "drtg": r(da, 1)},
                        "lg_ortg": r(lg_ortg, 1)},
            "base": {home: r(base[home], 1), away: r(base[away], 1)},
            "adj": adj, "lineup": {t: {"pts": r(lineup_pts(t, "main"), 2), "players": players[t][:8]} for t in (home, away)},
            "q_adj": q_items, "has_q": bool(q_items[home] or q_items[away]), **res}


def apply_team_cal(proj, odds, cal):
    """Apply what the model has learned from its own results: total/margin bias, and how far to
    trust our line vs the bookies' line (1 = ours as is, 0 = the bookies')."""
    if not proj or not cal:
        return proj
    c = (odds or {}).get("close") or {}
    proj["raw_main"] = dict(proj["main"])
    for sc in ("main", "q_out"):
        m = proj[sc]
        total = m["total"] + cal.get("total_bias", 0)
        margin = -m["home_spread"] + cal.get("margin_bias", 0)
        if c.get("total"):
            total = c["total"] + cal.get("total_trust", 1) * (total - c["total"])
        if c.get("spread") is not None:
            mm = -c["spread"]
            margin = mm + cal.get("spread_trust", 1) * (margin - mm)
        p = phi(margin / MARGIN_SD)
        m.update({"home_pts": r((total + margin) / 2, 1), "away_pts": r((total - margin) / 2, 1),
                  "total": r(total, 1), "home_spread": r(-margin, 1), "p_home": r(p, 3),
                  "fair_home": r(1 / p, 2) if p > 0.01 else None,
                  "fair_away": r(1 / (1 - p), 2) if p < 0.99 else None})
    proj["cal"] = {k: cal.get(k) for k in ("total_bias", "margin_bias", "spread_trust", "total_trust", "n_games")}
    return proj


def market_compare(proj, odds):
    if not odds or not proj:
        return None
    c = odds.get("close") or {}
    out = {"spread": c.get("spread"), "total": c.get("total"), "hml": c.get("hml"), "aml": c.get("aml"),
           "open": odds.get("open"), "book": odds.get("book"), "flags": []}
    dv = devig(c.get("hml"), c.get("aml"))
    out["devig"] = {k: r(v, 3) for k, v in dv.items()} if dv else None
    m = proj["main"]
    if c.get("spread") is not None:
        d = m["home_spread"] - c["spread"]
        out["spread_diff"] = r(d, 1)
        out["p_home_cover"] = r(1 - phi((-c["spread"] - (-m["home_spread"])) / MARGIN_SD), 3)
        if abs(d) >= 2:
            out["flags"].append(f"Spread: baseline {m['home_spread']:+.1f} vs market {c['spread']:+.1f} (home)")
    if c.get("total"):
        d = m["total"] - c["total"]
        out["total_diff"] = r(d, 1)
        out["p_over"] = r(1 - phi((c["total"] - m["total"]) / 18.0), 3)
        if abs(d) >= 4:
            out["flags"].append(f"Total: baseline {m['total']:.1f} vs market {c['total']:.1f}")
    if dv:
        d = m["p_home"] - dv["home"]
        out["p_diff"] = r(d, 3)
        if abs(d) >= 0.04:
            out["flags"].append(f"Win prob: baseline {m['p_home']*100:.0f}% vs market (no-vig) {dv['home']*100:.0f}% (home)")
    return out


def mismatches(off, deff, M, lg, rk):
    out = []
    for label, ok, dk, sign in MISMATCHES:
        mo, md = M[off].get(ok), M[deff].get(dk)
        if mo is None or md is None or ok not in lg or dk not in lg:
            continue
        zo = (mo - lg[ok]["avg"]) / lg[ok]["sd"]
        zd = (md - lg[dk]["avg"]) / lg[dk]["sd"]
        score = sign * (zo + zd)
        tag = "big" if score >= 2 else "edge" if score >= 1 else "def_big" if score <= -2 else "def" if score <= -1 else "neutral"
        out.append({"label": label, "ok": ok, "dk": dk, "off_val": mo, "def_val": md,
                    "off_rank": rk[off].get(ok), "def_rank": rk[deff].get(dk),
                    "lg_off": lg[ok]["avg"], "lg_def": lg[dk]["avg"], "score": r(score, 2), "tag": tag})
    out.sort(key=lambda x: -abs(x["score"]))
    return out


# --------------------------------------------------------------------------- plain-English edge verdict

def _scenario_bets(sc, mkt, home, away):
    """Bets where our line beats the market by the skill's thresholds (2 pts spread, 4 pts total, 4% win)."""
    bets = []
    if not mkt or not sc:
        return bets
    sp = mkt.get("spread")
    if sp is not None:
        d = sc["home_spread"] - sp  # negative = we rate the home team higher than the market
        if abs(d) >= 2:
            p_home = 1 - phi((-sp - (-sc["home_spread"])) / MARGIN_SD)
            if d < 0:
                pick, p = f"{home} {sp:+g}", p_home
            else:
                pick, p = f"{away} {-sp:+g}", 1 - p_home
            ours = f"{home} {sc['home_spread']:+.1f}" if sc["home_spread"] <= 0 else f"{away} {-sc['home_spread']:+.1f}"
            bets.append({"market": "Line", "pick": pick, "ours": ours, "gap": round(abs(d), 1),
                         "gap_txt": f"{abs(d):.1f} pts", "prob": round(p, 3),
                         "strength": "Check news" if abs(d) >= 6 else "Strong" if abs(d) >= 4 else "Lean", "key": "spread",
                         "side": home if d < 0 else away})
    tot = mkt.get("total")
    if tot:
        d = sc["total"] - tot
        if abs(d) >= 4:
            p_over = 1 - phi((tot - sc["total"]) / 18.0)
            bets.append({"market": "Total", "pick": f"{'Over' if d > 0 else 'Under'} {tot:g}",
                         "ours": f"{sc['total']:.1f}", "gap": round(abs(d), 1), "gap_txt": f"{abs(d):.1f} pts",
                         "prob": round(p_over if d > 0 else 1 - p_over, 3),
                         "strength": "Check news" if abs(d) >= 12 else "Strong" if abs(d) >= 7 else "Lean", "key": "total",
                         "side": "Over" if d > 0 else "Under"})
    dv = devig(mkt.get("hml"), mkt.get("aml"))
    big_gap = sp is not None and abs(sc["home_spread"] - sp) >= 6
    if dv:
        d = sc["p_home"] - dv["home"]
        if abs(d) >= 0.04:
            home_side = d > 0
            p = sc["p_home"] if home_side else 1 - sc["p_home"]
            price = american_to_decimal(mkt.get("hml") if home_side else mkt.get("aml"))
            bets.append({"market": "Head to head", "pick": f"{home if home_side else away} @ ${price:.2f}",
                         "ours": f"{p * 100:.0f}% (fair ${1 / p:.2f})",
                         "gap": round(abs(d) * 100, 1), "gap_txt": f"{abs(d) * 100:.0f}% more likely than the price says",
                         "prob": round(p, 3), "strength": "Check news" if big_gap else "Strong" if abs(d) >= 0.08 else "Lean", "key": "ml",
                         "side": home if home_side else away})
    return bets


def edge_verdict(proj, mkt, home, away, q_names):
    if not proj:
        return {"headline": "Not enough games played to rate this one.", "bets": [], "has_edge": False}
    if not mkt or (mkt.get("spread") is None and not mkt.get("total")):
        return {"headline": "No bookie prices yet, so no edge can be measured.", "bets": [], "has_edge": False}
    allb = _scenario_bets(proj["main"], mkt, home, away)
    bets = [b for b in allb if b["strength"] in ("Strong", "Lean")]
    out = {"bets": bets, "has_edge": bool(bets), "news": [b for b in allb if b["strength"] == "Check news"]}
    if bets:
        best = max(bets, key=lambda b: (b["strength"] == "Strong", b["gap"] / (4 if b["key"] == "total" else 2 if b["key"] == "spread" else 4)))
        out["headline"] = f"{best['strength']}: {best['pick']}" + (f" (+{len(bets) - 1} more)" if len(bets) > 1 else "")
    elif out["news"]:
        out["headline"] = "No bet: our line is far from the bookies', which usually means news we don't have."
    else:
        out["headline"] = "No edge: our numbers agree with the bookies."
    if proj.get("has_q") and q_names:
        alt = [b for b in _scenario_bets(proj["q_out"], mkt, home, away) if b["strength"] in ("Strong", "Lean")]
        a = {(b["key"], b["side"]) for b in bets}
        b2 = {(b["key"], b["side"]) for b in alt}
        if a != b2:
            names = ", ".join(q_names[:3])
            if not alt:
                out["note"] = f"If {names} sit out, the edge disappears. Check the final injury news."
            elif not bets:
                out["note"] = f"If {names} sit out: " + "; ".join(f"{x['pick']} becomes an edge" for x in alt) + "."
            else:
                out["note"] = f"Depends on {names}. If they sit: " + ("; ".join(x["pick"] for x in alt) or "no edge") + "."
    return out


# --------------------------------------------------------------------------- player prop projections

PROP_VAR = {"pts": 2.4, "reb": 1.4, "ast": 1.5, "tpm": 1.3, "pra": 3.0}
PROP_LABEL = {"pts": "points", "reb": "rebounds", "ast": "assists", "tpm": "threes", "pra": "pts+reb+ast"}


def _stat(row, k):
    return row["pts"] + row["reb"] + row["ast"] if k == "pra" else row.get(k, 0) or 0


def _group(pos):
    return "G" if pos in ("PG", "SG", "G") else "C" if pos == "C" else "F"


def usage_boost(blk, team_l5_gids, prow):
    """Skill B4: players absorbing an absent teammate's shots get a usage boost. For each stat, the
    production of OUT players who were still playing in the last 5 games is partly handed to the rest
    (40% here, on top of the minutes they inherit), capped at +15%."""
    freed, avail = defaultdict(float), defaultdict(float)
    for p in blk["players"]:
        s = p.get("season")
        if not s or s["gp"] < 1:
            continue
        rows = prow.get(p["id"], [])
        share = sum(1 for x in rows if x["gid"] in team_l5_gids) / max(1, len(team_l5_gids))
        for k in ("pts", "reb", "ast", "tpm"):
            if p.get("inj") and inj_class(p["inj"]["status"]) == "out":
                freed[k] += s[k] * share
            elif s["min"] >= 10:
                avail[k] += s[k]
    out = {k: min(1.15, 1 + 0.4 * freed[k] / avail[k]) if avail[k] else 1.0 for k in ("pts", "reb", "ast", "tpm")}
    out["pra"] = (out["pts"] * 2 + out["reb"] + out["ast"]) / 4
    return out


def project_minutes(blk, team_l5_gids, prow):
    """Minutes for tonight: 60% last 5 / 40% season, then
    - expected/confirmed starter -> at least his average in games he started;
      posted lineup without him -> no more than his average off the bench;
    - minutes of teammates who are OUT but played recently are handed to the rest (2x weight same position group)."""
    starters = {s["id"] for s in ((blk.get("lineup") or {}).get("starters") or []) if s.get("id")}
    mins, avail = {}, []
    base_sum = [0.0]
    out_pool = defaultdict(float)
    for p in blk["players"]:
        s, l5 = p.get("season"), p.get("l5")
        if not s or s["gp"] < 1:
            continue
        rows = prow.get(p["id"], [])
        played_share = sum(1 for x in rows if x["gid"] in team_l5_gids) / max(1, len(team_l5_gids))
        if p.get("inj") and inj_class(p["inj"]["status"]) == "out":
            out_pool[_group(p["pos"])] += (l5 or s)["min"] * played_share
            continue
        m = 0.6 * (l5 or s)["min"] + 0.4 * s["min"]
        st_rows = [x["min"] for x in rows if x["st"]]
        bn_rows = [x["min"] for x in rows if not x["st"]]
        if starters:
            if p["id"] in starters:
                base = sum(st_rows) / len(st_rows) if len(st_rows) >= 3 else max(m, min(32.0, s["min"] * 1.3))
                m = max(m, base)
            elif bn_rows and len(bn_rows) >= 3:
                m = min(m, sum(bn_rows) / len(bn_rows) * 1.1)
        mins[p["id"]] = m
        base_sum[0] += 0.6 * (l5 or s)["min"] + 0.4 * s["min"]
        avail.append(p)
    for grp, pool in out_pool.items():
        w = {p["id"]: mins[p["id"]] * (2 if _group(p["pos"]) == grp else 1) for p in avail if mins[p["id"]] >= 8}
        tot = sum(w.values())
        for pid, wt in w.items():
            mins[pid] = min(max(mins[pid], 36.0), mins[pid] + min(6.0, pool * wt / tot))
    # conserve minutes: starter bumps come out of everyone else, never out of thin air
    target = base_sum[0] + sum(out_pool.values())
    total = sum(mins.values())
    if total > target > 0:
        mins = {k: v * target / total for k, v in mins.items()}
    return mins


def _gammainc_lower(a, x):
    """Regularized lower incomplete gamma P(a, x)."""
    if x <= 0:
        return 0.0
    if x < a + 1:
        term = total = 1.0 / a
        n = a
        for _ in range(500):
            n += 1
            term *= x / n
            total += term
            if term < total * 1e-12:
                break
        return total * math.exp(-x + a * math.log(x) - math.lgamma(a))
    # continued fraction for the upper tail
    b = x + 1 - a
    c = 1 / 1e-300
    d = 1 / b
    h = d
    for i in range(1, 500):
        an = -i * (i - a)
        b += 2
        d = an * d + b
        d = 1e-300 if abs(d) < 1e-300 else d
        c = b + an / c
        c = 1e-300 if abs(c) < 1e-300 else c
        d = 1 / d
        h *= d * c
        if abs(d * c - 1) < 1e-12:
            break
    return 1 - math.exp(-x + a * math.log(x) - math.lgamma(a)) * h


def p_over_count(mean, var, line):
    """P(X > line) for rebounds/assists/threes: negative binomial (Poisson if not over-dispersed)."""
    mean = max(mean, 0.05)
    n = int(math.floor(line))
    if var <= mean * 1.02:
        pmf = math.exp(-mean)
        cdf = pmf
        for i in range(1, n + 1):
            pmf *= mean / i
            cdf += pmf
        return max(0.0, 1 - cdf)
    r_ = mean * mean / (var - mean)
    q = r_ / (r_ + mean)
    pmf = q ** r_
    cdf = pmf
    for i in range(1, n + 1):
        pmf *= (i - 1 + r_) / i * (1 - q)
        cdf += pmf
    return max(0.0, 1 - cdf)


def p_over_gamma(mean, var, line):
    """P(stat > line) for a right-skewed count stat, gamma approximation (line is x.5)."""
    mean = max(mean, 0.05)
    k = mean * mean / var
    theta = var / mean
    return 1 - _gammainc_lower(k, line / theta)


def player_props(props, players_by_id, opp_of, dvp, team_pace, game_pace, prow, minutes, boosts, cal=None):
    """Our projection for each player prop vs the bookies' line.
    mean = per-minute rate (70% season / 30% last 5) x projected minutes x opponent DvP factor for
    his position x (game pace / his team's pace). Spread = blend of his own game-to-game spread and a
    count-stat model, inflated 30% for model uncertainty."""
    out = []
    for pr in props:
        p = players_by_id.get(pr["aid"])
        if not p or not p.get("season") or p["id"] not in minutes:
            continue
        rows = prow.get(p["id"], [])
        s, l5 = p["season"], p.get("l5") or p["season"]
        if s["gp"] < 5 or s["min"] < 8:
            continue
        k = pr["stat"]
        mins = minutes[p["id"]]
        rate_s = (s["pts"] + s["reb"] + s["ast"] if k == "pra" else s[k]) / s["min"]
        rate_l = (l5["pts"] + l5["reb"] + l5["ast"] if k == "pra" else l5[k]) / l5["min"] if l5["min"] else rate_s
        dv = dvp.get(opp_of[p["id"]]) or {}
        fac = sum(w * ((dv.get(pos) or {}).get(k, {}).get("f") or 1) for pos, w in p["pos_w"].items())
        pace_f = game_pace / team_pace[p["team"]] if team_pace.get(p["team"]) else 1
        boost = (boosts.get(p["team"]) or {}).get(k, 1.0)
        raw = (0.7 * rate_s + 0.3 * rate_l) * mins * fac * pace_f * boost
        raw_unc = raw
        raw *= ((cal or {}).get("prop_bias") or {}).get(k, 1.0)  # learned bias for this stat
        mean = 0.7 * raw + 0.3 * pr["line"]  # anchor 30% to the line: books see late role news we can't
        vals = [_stat(x, k) for x in rows if x["min"] >= 10]
        model_var = PROP_VAR[k] * max(mean, 0.5)
        if len(vals) >= 8:
            m0 = sum(vals) / len(vals)
            emp = sum((v - m0) ** 2 for v in vals) / (len(vals) - 1)
            var = 0.5 * emp + 0.5 * model_var
        else:
            var = model_var
        sd = math.sqrt(var * 1.3)
        p_over_raw = p_over_gamma(mean, sd * sd, pr["line"]) if k in ("pts", "pra") else p_over_count(mean, sd * sd, pr["line"])
        io, iu = 1 / pr["over"], 1 / pr["under"]
        mk_over = io / (io + iu)
        trust = (cal or {}).get("prop_trust", 1.0)  # learned: how far to trust us vs the bookies
        p_over = min(0.99, max(0.01, mk_over + trust * (p_over_raw - mk_over)))
        diff = p_over - mk_over
        side = "Over" if diff > 0 else "Under"
        p_side = p_over if diff > 0 else 1 - p_over
        price = pr["over"] if diff > 0 else pr["under"]
        ev = p_side * price - 1
        hits = sum(1 for v in vals[-10:] if v > pr["line"])
        n10 = min(10, len(vals))
        rel = abs(mean - pr["line"]) / max(pr["line"], 1)
        strength = None
        news = abs(raw - pr["line"]) / max(pr["line"], 1) > 0.35 and pr["line"] >= 3
        op = pr.get("open_line")
        moved = op is not None and abs(pr["line"] - op) >= max(2.0, 0.2 * op)
        against_move = moved and ((pr["line"] > op and diff < 0) or (pr["line"] < op and diff > 0))
        if news or against_move:
            strength = "Check news"
        elif mins >= 18 and price <= 3.0:
            if abs(diff) >= 0.15 and ev >= 0.15 and rel >= 0.10:
                strength = "Strong"
            elif abs(diff) >= 0.08 and ev >= 0.08:
                strength = "Lean"
        out.append({"id": p["id"], "name": p["name"], "team": p["abbr"], "pos": p["pos"], "stat": k,
                    "label": PROP_LABEL[k], "line": pr["line"], "open_line": pr.get("open_line"),
                    "over": pr["over"], "under": pr["under"], "proj": round(mean, 1), "raw": round(raw, 1), "min": round(mins, 1),
                    "dvp": round(fac, 2), "p_over": round(p_over, 3), "mk_over": round(mk_over, 3),
                    "side": side, "price": price, "p_side": round(p_side, 3), "ev": round(ev, 3),
                    "gap": round(abs(diff), 3), "strength": strength, "news": news, "boost": round(boost, 3),
                    "raw_unc": round(raw_unc, 2), "p_over_raw": round(p_over_raw, 4),
                    "hit10": f"{hits if side == 'Over' else n10 - hits}/{n10}",
                    "pick": f"{p['name']} {side} {pr['line']:g} {PROP_LABEL[k]} @ ${price:.2f}"})
    flagged = {x["id"] for x in out if x.get("news")}
    for x in out:
        if x["id"] in flagged:
            x["strength"] = "Check news"
    out.sort(key=lambda x: (-(x["strength"] == "Strong"), -(x["strength"] == "Lean"), -x["ev"]))
    return out



# --------------------------------------------------------------------------- unit sizing

MAX_UNITS_PROVEN = 5.0
MAX_UNITS_UNPROVEN = 2.5


def kelly_units(p, p_mkt, price, strength, max_units=MAX_UNITS_UNPROVEN):
    """Suggested stake in units (1 unit = 1% of your betting bankroll), on a 0.25-5u scale.
    Our probability is first pulled halfway back toward the bookies' (no-vig) probability, since a
    simple model overstates its edges; then 1/4 Kelly, rounded to 0.25u.
    Lean max 0.5u. Strong max 2.5u until the model has proven itself on the results log, then 5u."""
    if not p or not price or price <= 1 or strength not in ("Strong", "Lean"):
        return 0.0
    if p_mkt:
        p = p_mkt + 0.5 * (p - p_mkt)
    b = price - 1
    f = (p * b - (1 - p)) / b
    if f <= 0:
        return 0.0
    u = f * 100 / 4
    cap = max_units if strength == "Strong" else 0.5
    return max(0.25, min(cap, round(u * 4) / 4))


def proven_status(log, need=300):
    """Has the model earned bigger stakes? Needs `need` graded staked bets, positive units ROI and
    actual wins >= 95% of the wins our own probabilities expected."""
    g = [e for e in log if e.get("units") and e.get("status") in ("win", "loss", "push")]
    n = len(g)
    staked = sum(e["units"] for e in g)
    pl = sum(e.get("profit_u") or 0 for e in g)
    wins = sum(1 for e in g if e["status"] == "win")
    exp_w = sum(e.get("our_p") or 0 for e in g)
    roi = pl / staked if staked else 0.0
    ok = n >= need and roi > 0 and (exp_w == 0 or wins >= 0.95 * exp_w)
    return {"proven": ok, "n": n, "need": need, "roi": round(roi, 4), "wins": wins, "exp_wins": round(exp_w, 1),
            "max_units": MAX_UNITS_PROVEN if ok else MAX_UNITS_UNPROVEN}
