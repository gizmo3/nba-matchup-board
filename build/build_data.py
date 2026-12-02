#!/usr/bin/env python3
"""Builds site/data/*.json for the NBA matchup site.

Run:  python build/build_data.py
Caches finished box scores in ./cache so each run only fetches new games."""
import datetime as dt
import json
import os
import sys
import time
import traceback
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import compute as C  # noqa: E402
import results as R  # noqa: E402
import learn as LRN  # noqa: E402
import impact as IMP  # noqa: E402
import sources as S  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CACHE = os.path.join(ROOT, "cache")
OUT = os.path.join(ROOT, "site", "data")
WORKERS = 8
WARN = []


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


def pmap(fn, items, workers=WORKERS):
    def safe(x):
        try:
            return fn(x)
        except Exception as e:  # noqa: BLE001
            WARN.append(f"{getattr(fn, '__name__', 'task')}({x}): {e}")
            return None
    with ThreadPoolExecutor(workers) as ex:
        return list(ex.map(safe, items))


def jload(path, default=None):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def jdump(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, separators=(",", ":"), ensure_ascii=False)
    os.replace(tmp, path)


def last_name(n):
    parts = [x for x in (n or "").split() if x.strip(".").lower() not in ("jr", "sr", "ii", "iii", "iv")]
    return parts[-1] if parts else n


def short_flags(mkt):
    out = []
    if not mkt:
        return out
    if mkt.get("spread_diff") is not None and abs(mkt["spread_diff"]) >= 2:
        out.append(f"Spread gap {abs(mkt['spread_diff']):.1f} pts")
    if mkt.get("total_diff") is not None and abs(mkt["total_diff"]) >= 4:
        out.append(f"Total gap {mkt['total_diff']:+.1f}")
    if mkt.get("p_diff") is not None and abs(mkt["p_diff"]) >= 0.04:
        out.append(f"Win% gap {abs(mkt['p_diff']) * 100:.0f} pts")
    return out


def rd(m, n=3):
    return C.round_dict(m, n)


# --------------------------------------------------------------------------- fetch stage

def load_boxes(sched):
    gdir = os.path.join(CACHE, "games")
    os.makedirs(gdir, exist_ok=True)
    done = [g for g in sched.values() if g["completed"]]
    missing = [g["id"] for g in done if not os.path.exists(os.path.join(gdir, f"{g['id']}.json"))]
    log(f"completed games: {len(done)}, new box scores to fetch: {len(missing)}")

    def get(gid):
        g = S.fetch_game(gid)
        if len(g.get("teams", {})) == 2 and g["players"]:
            jdump(os.path.join(gdir, f"{gid}.json"), g)
        return gid
    pmap(get, missing)
    boxes = {}
    for g in done:
        b = jload(os.path.join(gdir, f"{g['id']}.json"))
        if b:
            boxes[g["id"]] = b
    return boxes


def load_positions(season):
    path = os.path.join(CACHE, "positions.json")
    c = jload(path, {})
    if c.get("season") == season and time.time() - c.get("t", 0) < 20 * 3600 and c.get("data"):
        return c["data"]
    try:
        data = S.fetch_bbref_positions(season)
        if len(data) > 100:
            jdump(path, {"t": time.time(), "season": season, "data": data})
            return data
    except Exception as e:  # noqa: BLE001
        WARN.append(f"positions: {e}")
    return c.get("data") or {}


def load_careers(ids, season):
    path = os.path.join(CACHE, "careers.json")
    c = jload(path, {})
    if c.get("_season") != season:
        c = {"_season": season}
    now = time.time()
    need = [i for i in ids if i not in c or now - c[i].get("t", 0) > 4 * 86400]
    log(f"career lookups: {len(need)} of {len(ids)}")

    def get(aid):
        try:
            return aid, S.fetch_career(aid, season)
        except RuntimeError:
            return aid, None  # no career page (e.g. two-way call-up): cache the miss
    for res in pmap(get, need):
        if res:
            c[res[0]] = {"t": now, "d": res[1]}
    jdump(path, c)
    return {k: v["d"] for k, v in c.items() if not k.startswith("_") and v.get("d")}


# --------------------------------------------------------------------------- build

def stamp_assets():
    """Add ?v=<file hash> to app.js / styles.css so browsers pick up new versions immediately."""
    import hashlib
    import re
    site = os.path.join(ROOT, "site")
    path = os.path.join(site, "index.html")
    with open(path, encoding="utf-8") as f:
        html = f.read()
    for name in ("app.js", "styles.css"):
        with open(os.path.join(site, name), "rb") as f:
            v = hashlib.sha1(f.read()).hexdigest()[:10]
        html = re.sub(rf'{re.escape(name)}(\?v=[0-9a-f]+)?"', f'{name}?v={v}"', html)
    with open(path, "w", encoding="utf-8") as f:
        f.write(html)


def main():
    t0 = time.time()
    season, _ = S.current_season()
    log("season", season)
    teams = S.fetch_teams()
    tids = list(teams)
    sched = S.fetch_schedule(tids, season, pmap)
    log("schedule games:", len(sched))
    boxes = load_boxes(sched)
    log("box scores loaded:", len(boxes))
    try:
        graded_now = LRN.grade(ROOT, boxes, C.poss_of)
        CAL = LRN.learn(ROOT)
        log(f"learning: graded {graded_now} games now; calibration from {CAL['n_props']} props / {CAL['n_games']} games")
    except Exception:  # noqa: BLE001
        WARN.append("learn: " + traceback.format_exc(limit=3))
        CAL = LRN.load_calibration(ROOT)

    rosters = dict(zip(tids, pmap(S.fetch_roster, tids)))
    rosters = {k: v for k, v in rosters.items() if v}
    try:
        injuries = S.fetch_injuries()
    except Exception as e:  # noqa: BLE001
        WARN.append(f"injuries: {e}")
        injuries = {}
    bbpos = load_positions(season)
    roster_ids = sorted({p["id"] for r in rosters.values() for p in r["players"]})
    careers = load_careers(roster_ids, season)

    now_et = dt.datetime.now(C.ET)
    slate_dates = [(now_et + dt.timedelta(days=d)).strftime("%Y%m%d") for d in range(-1, 4)]
    slate = S.fetch_slate(slate_dates)
    log("slate games:", len(slate))
    lineups = {}
    for d in slate_dates[:3]:
        for L in S.fetch_lineups(d):
            lineups[(d, L["abbr"])] = L

    # ---------------- player props for upcoming games (DraftKings via ESPN)
    soon = [gid for gid, g in slate.items() if g["state"] == "pre"
            and (C.parse_dt(g["date"]) - dt.datetime.now(dt.timezone.utc)).total_seconds() < 48 * 3600]
    props = dict(zip(soon, pmap(S.fetch_props, soon)))
    log("props fetched for", sum(1 for v in props.values() if v), "games")

    # ---------------- team metrics
    rows = C.team_rows(boxes)
    M = {t: C.agg(rows.get(t, [])) for t in tids}
    M = {t: m for t, m in M.items() if m}
    if len(M) < 30:
        WARN.append(f"only {len(M)} teams have completed games")
    lg = C.league_avgs(M)
    RK = C.ranks(M)
    SRS, SOS = C.srs({t: rows[t] for t in M})
    REC = {t: C.records(rows[t]) for t in M}
    gp_by_team = {t: M[t]["gp"] for t in M}
    DVP, DVP_LG = C.dvp(boxes, bbpos, gp_by_team)
    tsched = C.team_schedules({**sched, **{k: v for k, v in slate.items() if k not in sched}})

    # ---------------- players
    prow = C.player_game_rows(boxes)
    profiles = {}
    for r in rosters.values():
        for p in r["players"]:
            profiles[p["id"]] = C.player_profile(p["id"], prow.get(p["id"], []), careers.get(p["id"]))

    def team_players(tid):
        out = []
        for p in rosters.get(tid, {}).get("players", []):
            prof = profiles.get(p["id"]) or {}
            w, prim = C.pos_weights(p["name"], p["pos"], bbpos)
            inj = injuries.get(p["id"])
            out.append({"id": p["id"], "name": p["name"], "pos": prim, "pos_w": w, "espn_pos": p["pos"],
                        "jersey": p.get("jersey"), "age": p.get("age"), "headshot": p.get("headshot"),
                        "inj": inj, **prof})
        out.sort(key=lambda x: -((x.get("season") or {}).get("min") or 0) * min(1, ((x.get("season") or {}).get("gp") or 0) / 3))
        return out

    def team_injuries(tid, players):
        out = []
        gp = M.get(tid, {}).get("gp", 0)
        for p in players:
            inj = p.get("inj")
            if not inj:
                continue
            s = p.get("season") or {}
            raw, impact = C.injury_points(s, gp) if s else (0, 0)
            out.append({"id": p["id"], "name": p["name"], "pos": p["pos"], "status": inj["status"],
                        "cls": C.inj_class(inj["status"]), "type": inj.get("type"), "short": inj.get("short"),
                        "long": inj.get("long"), "ret": inj.get("ret"), "date": inj.get("date"),
                        "ppg": s.get("pts", 0) or 0, "mpg": s.get("min", 0) or 0, "gp": s.get("gp", 0) or 0,
                        "impact_raw": round(raw, 2), "impact": round(impact, 2)})
        out.sort(key=lambda x: (x["cls"] != "out", -x["ppg"]))
        return out

    def rotation(tid):
        last = rows.get(tid, [])[-5:]
        if not last:
            return None
        mins = defaultdict(float)
        names = {}
        for x in last:
            for p in boxes[x["gid"]]["players"]:
                if p["t"] == tid:
                    mins[p["id"]] += p["min"]
                    names[p["id"]] = p["name"]
        n = len(last)
        avg = sorted(((v / n, k) for k, v in mins.items()), reverse=True)
        total = sum(v for v, _ in avg) or 1
        return {"n15": sum(1 for v, _ in avg if v >= 15), "top8_share": round(sum(v for v, _ in avg[:8]) / total, 3),
                "players": [{"id": k, "name": names[k], "min": round(v, 1)} for v, k in avg[:12]]}

    def lineup_for(tid, gdate, players):
        d = C.et_date(gdate).strftime("%Y%m%d")
        abbr = S.ESPN_TO_NBA.get(teams[tid]["abbr"], teams[tid]["abbr"])
        L = lineups.get((d, abbr))
        if not L or not L["players"]:
            return None
        by_name = {S.norm_name(p["name"]): p for p in players}
        starters = []
        for lp in L["players"]:
            m = by_name.get(S.norm_name(lp["name"]))
            starters.append({"name": lp["name"], "pos": lp["pos"], "status": lp["status"], "roster": lp["roster"],
                             "id": m["id"] if m else None,
                             "ppg": ((m or {}).get("season") or {}).get("pts")})
        stat = "Confirmed" if all(s["status"] == "Confirmed" for s in starters) else (
            "Partly confirmed" if any(s["status"] == "Confirmed" for s in starters) else "Expected")
        return {"status": stat, "starters": starters, "ts": max((p.get("ts") or "") for p in L["players"])}

    def split(tid, site):
        return rd(C.agg([x for x in rows.get(tid, []) if x["site"] == site]))

    def team_block(tid, gid, gdate):
        t = teams[tid]
        m = M.get(tid)
        players = team_players(tid)
        blk = {**t, "coach": rosters.get(tid, {}).get("coach"), "players": players,
               "injuries": team_injuries(tid, players), "lineup": lineup_for(tid, gdate, players),
               "spot": C.schedule_spot(tid, gid, gdate, tsched, teams)}
        if m:
            blk.update({"season": rd(m), "ranks": RK[tid], "l10": rd(C.agg(rows[tid][-10:])),
                        "home_split": split(tid, "H"), "road_split": split(tid, "A"), "recs": REC[tid],
                        "srs": round(SRS.get(tid, 0), 2), "sos": round(SOS.get(tid, 0), 2), "luck": C.luck(m),
                        "form": C.form_check(tid, rows[tid], M, RK, teams), "rotation": rotation(tid)})
        return blk

    def player_matchups(off_block, def_tid):
        out = []
        d = DVP.get(def_tid, {})
        for p in off_block["players"]:
            s = p.get("season") or {}
            if not s or (s.get("min") or 0) < 12 or (p.get("inj") and C.inj_class(p["inj"]["status"]) == "out"):
                continue
            facs = {}
            for k in ("pts", "reb", "ast", "tpm", "pra"):
                f = sum(w * ((d.get(pos) or {}).get(k, {}).get("f") or 1) for pos, w in p["pos_w"].items())
                facs[k] = round(f, 3)
            out.append({"id": p["id"], "name": p["name"], "pos": p["pos"], "min": s.get("min"), "pts": s.get("pts"),
                        "reb": s.get("reb"), "ast": s.get("ast"), "tpm": s.get("tpm"), "pra": s.get("pra"), "f": facs})
            if len(out) >= 10:
                break
        return out

    def meetings(a, b):
        out = []
        for g in sorted(boxes.values(), key=lambda x: x["date"]):
            if {g["home"], g["away"]} == {a, b}:
                out.append({"gid": g["id"], "date": g["date"], "home": teams[g["home"]]["abbr"],
                            "away": teams[g["away"]]["abbr"], "hs": g["hs"], "as": g["as"]})
        return out

    # ---------------- player impact ratings (on/off + box model)
    P_IMP, TEAM_MIN, TEAM_GAMES = IMP.player_seasons(boxes)
    IMPACTS = IMP.fit_impacts(P_IMP)
    log("player impact ratings:", len(IMPACTS))

    def lineup_for_proj(tid, blk, l5ids):
        names = {p["id"]: p["name"] for p in blk["players"]}
        mins = C.project_minutes(blk, l5ids, prow)
        o, d, items = IMP.lineup_adjustment(tid, mins, IMPACTS, TEAM_MIN, TEAM_GAMES)
        # scenario where every questionable player sits
        qids = [p["id"] for p in blk["players"] if p.get("inj") and C.inj_class(p["inj"]["status"]) == "q"]
        q_items = []
        if qids:
            blk_q = {**blk, "players": [({**p, "inj": {**p["inj"], "status": "Out"}} if p["id"] in qids else p)
                                        for p in blk["players"]]}
            mq = C.project_minutes(blk_q, l5ids, prow)
            oq, dq, _ = IMP.lineup_adjustment(tid, mq, IMPACTS, TEAM_MIN, TEAM_GAMES)
            q_items = [{"label": f"{names.get(i, i)} sits", "pts": round(C.LINEUP_WEIGHT * ((oq - o)), 2),
                        "why": f"impact {IMPACTS.get(i, {}).get('impact', 0):+.1f} per 48"} for i in qids if i in IMPACTS]
        else:
            oq, dq = o, d
        pl = [{"name": names.get(x["id"], x["id"]), "ds": x["ds"], "pts": round(C.LINEUP_WEIGHT * x["pts"], 2),
               "impact": IMPACTS.get(x["id"], {}).get("impact")} for x in items if abs(x["pts"]) >= 0.2]
        return {"main": (o, d, pl), "q": (oq, dq, pl), "q_items": q_items}

    # ---------------- per-game payloads
    RESULTS_LOG = R.load_log(ROOT)
    PROVEN = C.proven_status(RESULTS_LOG)
    MAXU = PROVEN["max_units"]
    os.makedirs(os.path.join(OUT, "games"), exist_ok=True)
    index = []
    snapshots = {}
    for gid, g in sorted(slate.items(), key=lambda kv: kv[1]["date"]):
        h, a = g["home"], g["away"]
        if h not in teams or a not in teams:
            continue
        try:
            hb, ab = team_block(h, gid, g["date"]), team_block(a, gid, g["date"])
            proj = mkt = None
            mm = {}
            if h in M and a in M:
                l5ids = lambda t: {x["gid"] for x in rows.get(t, [])[-5:]}
                lineup = {h: lineup_for_proj(h, hb, l5ids(h)), a: lineup_for_proj(a, ab, l5ids(a))}
                proj = C.projection(h, a, M, lg, {h: hb["spot"], a: ab["spot"]}, lineup, g["neutral"], teams)
                proj = C.apply_team_cal(proj, g.get("odds"), CAL)
                mkt = C.market_compare(proj, g.get("odds"))
                mm = {h: C.mismatches(h, a, M, lg, RK), a: C.mismatches(a, h, M, lg, RK)}
            pprops = []
            if props.get(gid) and proj:
                pby, opp_of = {}, {}
                for t_id, blk, o_id in ((h, hb, a), (a, ab, h)):
                    for pl in blk["players"]:
                        pby[pl["id"]] = {**pl, "team": t_id, "abbr": teams[t_id]["abbr"]}
                        opp_of[pl["id"]] = o_id
                l5g = lambda t: {x["gid"] for x in rows.get(t, [])[-5:]}
                minutes = {**C.project_minutes(hb, l5g(h), prow), **C.project_minutes(ab, l5g(a), prow)}
                boosts = {h: C.usage_boost(hb, l5g(h), prow), a: C.usage_boost(ab, l5g(a), prow)}
                pprops = C.player_props(props[gid], pby, opp_of, DVP, {t: M[t]["pace"] for t in M},
                                        proj["pace"], prow, minutes, boosts, CAL)
            qn = [i["name"] for t in (hb, ab) for i in t["injuries"] if i["cls"] == "q" and i.get("impact")]
            edge = C.edge_verdict(proj, mkt, teams[h]["abbr"], teams[a]["abbr"], qn)
            close = ((g.get("odds") or {}).get("close")) or {}
            for b in edge.get("bets", []):
                lp = R.bet_price(b, close, teams[h]["abbr"])
                b["price"] = round(lp[1], 3) if lp else None
                dv = C.devig(close.get("hml"), close.get("aml"))
                p_mkt = (dv["home"] if b["side"] == teams[h]["abbr"] else dv["away"]) if (b["key"] == "ml" and dv) else 0.5
                b["units"] = C.kelly_units(b["prob"], p_mkt, b["price"], b["strength"], MAXU) if lp else 0.0
            for x in pprops:
                x["units"] = C.kelly_units(x["p_side"], x["mk_over"] if x["side"] == "Over" else 1 - x["mk_over"],
                                           x["price"], x["strength"], MAXU)
            edge["players"] = [x for x in pprops if x["strength"] == "Strong"][:3]
            frozen_path = os.path.join(CACHE, "frozen", f"{gid}.json")
            if g["state"] == "pre":
                snapshots[gid] = R.snapshot(g, teams, edge, pprops, proj)
                jdump(frozen_path, {"edge": edge, "props": pprops, "projection": proj, "market": mkt,
                                    "odds": g.get("odds"), "at": dt.datetime.now(dt.timezone.utc).isoformat()})
            else:
                # game has started: bookies' pre-game lines are gone, so show what we had at tip-off
                fz = jload(frozen_path)
                if fz:
                    edge, pprops, proj, mkt = fz["edge"], fz["props"], fz["projection"], fz["market"]
                    g["odds"] = fz.get("odds")
                else:
                    edge = R.edge_from_log(gid, RESULTS_LOG, teams[h]["abbr"]) or edge
                    pprops = R.props_from_log(gid, RESULTS_LOG) or pprops
                edge["locked"] = True
            R.attach_results(gid, edge, pprops, RESULTS_LOG)
            payload = {**g, "teams": {h: hb, a: ab}, "projection": proj, "market": mkt, "mismatches": mm, "edge": edge, "props": pprops,
                       "dvp": {h: DVP.get(h), a: DVP.get(a)}, "dvp_lg": DVP_LG,
                       "pmatch": {h: player_matchups(hb, a), a: player_matchups(ab, h)},
                       "meetings": meetings(h, a), "updated": dt.datetime.now(dt.timezone.utc).isoformat()}
            jdump(os.path.join(OUT, "games", f"{gid}.json"), payload)

            def chips(b, opp_b):
                c = []
                sp = b.get("spot") or {}
                if sp.get("b2b_second"):
                    c.append(["bad", "B2B 2nd night"])
                elif sp.get("b2b_first"):
                    c.append(["info", "B2B 1st night"])
                if sp.get("site") == "A" and (sp.get("trip_game") or 0) >= 4:
                    c.append(["warn", f"Road trip G{sp['trip_game']}"])
                if sp.get("altitude"):
                    c.append(["warn", "Altitude"])
                outs = [i for i in b["injuries"] if i["cls"] == "out" and i["mpg"] >= 15]
                qs = [i for i in b["injuries"] if i["cls"] == "q" and i["mpg"] >= 15]
                for i in outs[:3]:
                    c.append(["bad", f"OUT {last_name(i['name'])}"])
                for i in qs[:2]:
                    c.append(["warn", f"GTD {last_name(i['name'])}"])
                f = (b.get("form") or {}).get("verdicts") or []
                if f and f[0][0] in ("warn", "good", "bad", "info") and f[0][0] != "neutral":
                    c.append([f[0][0], {"warn": "Schedule-inflated form", "good": "Hot", "bad": "Slumping",
                                        "info": "Cold vs tough sched"}[f[0][0]]])
                return c
            top_mm = []
            for off in (h, a):
                for x in (mm.get(off) or [])[:2]:
                    if abs(x["score"]) >= 1.5:
                        if x["score"] > 0:
                            top_mm.append(f"{teams[off]['abbr']} offence edge: {x['label']}")
                        else:
                            top_mm.append(f"{teams[a if off == h else h]['abbr']} defence edge: {x['label']}")
            index.append({
                "id": gid, "date": g["date"], "state": g["state"], "detail": g["detail"], "hs": g["hs"],
                "as": g["as"], "venue": g.get("venue"), "note": g.get("note"), "broadcast": g.get("broadcast"),
                "home": {k: hb.get(k) for k in ("id", "abbr", "name", "short", "logo", "color")} | {
                    "rec": f"{hb['season']['w']}-{hb['season']['l']}" if hb.get("season") else "0-0",
                    "net": (hb.get("season") or {}).get("net"), "chips": chips(hb, ab),
                    "lineup": (hb.get("lineup") or {}).get("status")},
                "away": {k: ab.get(k) for k in ("id", "abbr", "name", "short", "logo", "color")} | {
                    "rec": f"{ab['season']['w']}-{ab['season']['l']}" if ab.get("season") else "0-0",
                    "net": (ab.get("season") or {}).get("net"), "chips": chips(ab, hb),
                    "lineup": (ab.get("lineup") or {}).get("status")},
                "proj": (proj or {}).get("main"), "flags": short_flags(mkt), "mm": top_mm[:3], "edge": edge,
                "odds": (g.get("odds") or {}).get("close"),
                "stake": {"units": round(sum(b.get("units") or 0 for b in edge.get("bets", []))
                                         + sum(x.get("units") or 0 for x in pprops if x.get("strength") in ("Strong", "Lean")), 2),
                          "bets": sum(1 for b in edge.get("bets", []) if b.get("units"))
                                  + sum(1 for x in pprops if x.get("strength") in ("Strong", "Lean") and x.get("units")),
                          "strong_units": round(sum(b.get("units") or 0 for b in edge.get("bets", []) if b["strength"] == "Strong")
                                                + sum(x.get("units") or 0 for x in pprops if x.get("strength") == "Strong"), 2)}})
        except Exception:  # noqa: BLE001
            WARN.append(f"game {gid}: {traceback.format_exc(limit=3)}")

    # prune stale game files (older than the window)
    keep = {f"{x['id']}.json" for x in index}
    for f in os.listdir(os.path.join(OUT, "games")):
        if f.endswith(".json") and f not in keep:
            os.remove(os.path.join(OUT, "games", f))

    # ---------------- league page
    league_teams = []
    for t in M:
        league_teams.append({**{k: teams[t][k] for k in ("id", "abbr", "name", "short", "logo")},
                             "m": rd(M[t]), "rk": RK[t], "srs": round(SRS.get(t, 0), 2),
                             "sos": round(SOS.get(t, 0), 2), "luck": C.luck(M[t]), "recs": REC[t],
                             "l5": rd(C.agg(rows[t][-5:]))})
    league = {"teams": league_teams, "dvp": DVP, "dvp_lg": DVP_LG,
              "lg": {k: {"avg": round(v["avg"], 4), "sd": round(v["sd"], 4)} for k, v in lg.items()},
              "metrics": [{"k": k, "label": l, "fmt": f, "better": b} for k, l, f, b in C.TEAM_METRICS]}
    jdump(os.path.join(OUT, "league.json"), league)
    jdump(os.path.join(OUT, "index.json"), {"games": index})
    try:
        log_ = R.update(ROOT, CACHE, slate, snapshots, boxes)
        jdump(os.path.join(OUT, "results.json"), {"picks": log_})
        jdump(os.path.join(OUT, "review.json"), {"review": LRN.review(ROOT, None), "calibration": CAL})
        log("results log:", len(log_), "picks,", sum(1 for e in log_ if e["status"] == "open"), "open")
    except Exception:  # noqa: BLE001
        WARN.append("results: " + traceback.format_exc(limit=3))
    meta = {"updated": dt.datetime.now(dt.timezone.utc).isoformat(), "season": season,
            "season_label": f"{season - 1}-{str(season)[2:]}", "box_scores": len(boxes),
            "games_listed": len(index), "build_seconds": round(time.time() - t0, 1),
            "metrics": league["metrics"], "lg": league["lg"], "warnings": WARN[:50], "staking": PROVEN}
    jdump(os.path.join(OUT, "meta.json"), meta)
    stamp_assets()
    log(f"done in {time.time() - t0:.1f}s; {len(index)} games; {len(WARN)} warnings")
    for w in WARN[:15]:
        log("WARN", w[:300])


if __name__ == "__main__":
    main()
