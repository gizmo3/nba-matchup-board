"""Data fetchers: ESPN (schedule, box scores, odds, injuries, rosters, careers),
NBA.com daily lineups, Basketball-Reference positions. Stdlib only."""
import gzip
import json
import math
import os
import re
import time
import unicodedata
import urllib.error
import urllib.request

ESPN = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba"
ESPN_WEB = "https://site.web.api.espn.com/apis/common/v3/sports/basketball/nba"
NBA_LINEUPS = "https://stats.nba.com/js/data/leaders/00_daily_lineups_{date}.json"
BBREF_PER_GAME = "https://www.basketball-reference.com/leagues/NBA_{year}_per_game.html"
UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36"

# ESPN abbreviation -> NBA.com abbreviation (only the ones that differ)
ESPN_TO_NBA = {"GS": "GSW", "NO": "NOP", "NY": "NYK", "SA": "SAS", "UTAH": "UTA", "WSH": "WAS"}
ALTITUDE_HOMES = {"DEN", "UTAH"}


def http_get(url, headers=None, tries=3, timeout=30):
    h = {"User-Agent": UA, "Accept": "application/json,text/html;q=0.9,*/*;q=0.8",
         "Accept-Encoding": "gzip"}
    if headers:
        h.update(headers)
    last = None
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers=h)
            with urllib.request.urlopen(req, timeout=timeout) as r:
                data = r.read()
                if r.headers.get("Content-Encoding") == "gzip" or data[:2] == b"\x1f\x8b":
                    data = gzip.decompress(data)
                return data
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as e:
            last = e
            if isinstance(e, urllib.error.HTTPError) and e.code in (400, 403, 404):
                break
            time.sleep(1.5 * (i + 1))
    raise RuntimeError(f"GET failed {url}: {last}")


def get_json(url, **kw):
    return json.loads(http_get(url, **kw).decode("utf-8"))


def fnum(v, default=0.0):
    try:
        if v in (None, "", "--", "-"):
            return default
        return float(str(v).replace("+", ""))
    except ValueError:
        return default


def made_att(s):
    try:
        a, b = str(s).split("-")
        return int(a), int(b)
    except ValueError:
        return 0, 0


def norm_name(n):
    n = unicodedata.normalize("NFKD", n or "").encode("ascii", "ignore").decode().lower()
    n = re.sub(r"[^a-z ]", "", n.replace("-", " "))
    parts = [p for p in n.split() if p not in ("jr", "sr", "ii", "iii", "iv", "v")]
    return " ".join(parts)


def american_to_decimal(a):
    a = fnum(a, None)
    if a is None or a == 0:
        return None
    return round(1 + (a / 100 if a > 0 else 100 / -a), 3)


# --------------------------------------------------------------------------- teams / schedule

def fetch_teams():
    d = get_json(f"{ESPN}/teams")
    out = {}
    for t in d["sports"][0]["leagues"][0]["teams"]:
        t = t["team"]
        logo = (t.get("logos") or [{}])[0].get("href")
        out[t["id"]] = {"id": t["id"], "abbr": t["abbreviation"], "name": t["displayName"],
                        "short": t.get("shortDisplayName") or t.get("name"), "color": t.get("color"),
                        "alt": t.get("alternateColor"), "logo": logo}
    return out


def current_season():
    d = get_json(f"{ESPN}/scoreboard")
    s = d["leagues"][0]["season"]
    return int(s["year"]), int(s["type"]["type"]) if isinstance(s.get("type"), dict) else 2


def _score(x):
    s = x.get("score")
    if isinstance(s, dict):
        return int(fnum(s.get("value"), 0))
    return int(fnum(s, 0))


def fetch_team_schedule(tid, season):
    games = {}
    for stype in (2, 3):
        try:
            d = get_json(f"{ESPN}/teams/{tid}/schedule?season={season}&seasontype={stype}")
        except RuntimeError:
            continue
        for e in d.get("events", []):
            c = e["competitions"][0]
            comp = {x["homeAway"]: x for x in c["competitors"]}
            if "home" not in comp or "away" not in comp:
                continue
            st = c.get("status", {}).get("type", {})
            games[e["id"]] = {"id": e["id"], "date": e["date"], "home": comp["home"]["id"],
                              "away": comp["away"]["id"], "hs": _score(comp["home"]), "as": _score(comp["away"]),
                              "completed": bool(st.get("completed")), "state": st.get("state"),
                              "neutral": bool(c.get("neutralSite")), "stype": stype}
    return games


def fetch_schedule(team_ids, season, pmap):
    """Full schedule (regular season + postseason) from each team's schedule feed."""
    games = {}
    for part in pmap(lambda t: fetch_team_schedule(t, season), list(team_ids)):
        if part:
            games.update(part)
    return games


# --------------------------------------------------------------------------- box score processing

def _shot_zone(x, y, pts):
    d = math.hypot(x - 25, y)
    if pts == 3:
        return "c3" if y <= 9 else "ab3"
    if d <= 4.5:
        return "ra"
    if abs(x - 25) <= 8 and y <= 14:
        return "paint"
    return "mid"


def _clock_secs(s):
    try:
        if ":" in s:
            m, sec = s.split(":")
            return int(m) * 60 + float(sec)
        return float(s)
    except (ValueError, AttributeError):
        return 999


def _pbp(plays, home_id, away_id):
    """Second-chance points, points off turnovers, shot zones, clutch flag from play-by-play."""
    teams = (home_id, away_id)
    other = {home_id: away_id, away_id: home_id}
    flags = {home_id: set(), away_id: set()}
    sec = {t: 0 for t in teams}
    pot = {t: 0 for t in teams}
    zones = {t: {z: [0, 0] for z in ("ra", "paint", "mid", "c3", "ab3")} for t in teams}
    pzones = {}
    clutch = False
    for p in plays:
        tid = (p.get("team") or {}).get("id")
        typ = (p.get("type") or {}).get("text", "")
        text = p.get("text", "")
        per = (p.get("period") or {}).get("number", 0)
        if per >= 4 and _clock_secs((p.get("clock") or {}).get("displayValue", "")) <= 300:
            if abs(int(p.get("homeScore", 0)) - int(p.get("awayScore", 0))) <= 5:
                clutch = True
        if typ in ("End Period", "Jumpball") or "End of" in text:
            flags[home_id], flags[away_id] = set(), set()
        if tid not in other:
            continue
        opp = other[tid]
        if "Turnover" in typ:
            flags[opp] = {"to"}
            continue
        if typ == "Defensive Rebound":
            flags[tid] = set()
            continue
        if typ == "Offensive Rebound":
            flags[tid].add("oreb")
            continue
        if p.get("shootingPlay"):
            val = int(p.get("scoreValue") or 0)
            if val and p.get("scoringPlay"):
                if "oreb" in flags[tid]:
                    sec[tid] += val
                if "to" in flags[tid]:
                    pot[tid] += val
            is_ft = "Free Throw" in typ
            if not is_ft:
                c = p.get("coordinate") or {}
                pa = int(p.get("pointsAttempted") or (3 if "three point" in text else 2))
                x, y = c.get("x"), c.get("y")
                if x is not None and y is not None and -10 < x < 60:
                    z = _shot_zone(x, y, pa)
                    zones[tid][z][1] += 1
                    made = 1 if p.get("scoringPlay") else 0
                    zones[tid][z][0] += made
                    parts = p.get("participants") or []
                    if parts:
                        aid = parts[0].get("athlete", {}).get("id")
                        if aid:
                            pz = pzones.setdefault(aid, {})
                            pz.setdefault(z, [0, 0])
                            pz[z][0] += made
                            pz[z][1] += 1
                if val:
                    flags[opp] = set()  # made FG -> opponent inbounds, fresh possession
            else:
                last = re.search(r"(\d) of (\d)", typ)
                if val and last and last.group(1) == last.group(2):
                    flags[opp] = set()
    return {"sec": sec, "pot": pot, "zones": zones, "pzones": pzones, "clutch": clutch}


def parse_odds_details(details, home_abbr, away_abbr):
    """'NY -4.5' -> home spread from the home team's perspective."""
    if not details:
        return None
    d = details.strip().upper()
    if d in ("EVEN", "PK", "PICK"):
        return 0.0
    m = re.match(r"([A-Z]+)\s*([+-]?\d+(\.\d+)?)", d)
    if not m:
        return None
    abbr, line = m.group(1), float(m.group(2))
    if abbr == home_abbr.upper():
        return line
    if abbr == away_abbr.upper():
        return -line
    return None


def process_summary(eid, s):
    hc = s["header"]["competitions"][0]
    comp = {c["homeAway"]: c for c in hc["competitors"]}
    home, away = comp["home"]["id"], comp["away"]["id"]
    habbr = comp["home"]["team"]["abbreviation"]
    aabbr = comp["away"]["team"]["abbreviation"]
    periods = max(len(comp["home"].get("linescores") or []), 4)
    out = {"id": eid, "date": hc.get("date"), "home": home, "away": away,
           "hs": int(fnum(comp["home"].get("score"))), "as": int(fnum(comp["away"].get("score"))),
           "periods": periods, "neutral": bool(hc.get("neutralSite")), "teams": {}, "players": [], "dnp": []}
    for t in s["boxscore"]["teams"]:
        tid = t["team"]["id"]
        st = {x["name"]: x.get("displayValue") for x in t.get("statistics", [])}
        fgm, fga = made_att(st.get("fieldGoalsMade-fieldGoalsAttempted"))
        tpm, tpa = made_att(st.get("threePointFieldGoalsMade-threePointFieldGoalsAttempted"))
        ftm, fta = made_att(st.get("freeThrowsMade-freeThrowsAttempted"))
        out["teams"][tid] = {
            "fgm": fgm, "fga": fga, "tpm": tpm, "tpa": tpa, "ftm": ftm, "fta": fta,
            "oreb": fnum(st.get("offensiveRebounds")), "dreb": fnum(st.get("defensiveRebounds")),
            "reb": fnum(st.get("totalRebounds")), "ast": fnum(st.get("assists")), "stl": fnum(st.get("steals")),
            "blk": fnum(st.get("blocks")), "tov": fnum(st.get("totalTurnovers", st.get("turnovers"))),
            "pf": fnum(st.get("fouls")), "paint": fnum(st.get("pointsInPaint")),
            "fb": fnum(st.get("fastBreakPoints")), "to_pts_conceded": fnum(st.get("turnoverPoints")),
            "lead": fnum(st.get("largestLead")), "bench": 0,
        }
    for p in s["boxscore"].get("players", []):
        tid = p["team"]["id"]
        if not p.get("statistics"):
            continue
        stat = p["statistics"][0]
        keys = stat.get("keys", [])
        for a in stat.get("athletes", []):
            ath = a.get("athlete", {})
            base = {"id": ath.get("id"), "t": tid, "name": ath.get("displayName"),
                    "pos": (ath.get("position") or {}).get("abbreviation")}
            vals = a.get("stats") or []
            if a.get("didNotPlay") or not vals:
                out["dnp"].append({**base, "reason": a.get("reason")})
                continue
            m = dict(zip(keys, vals))
            fgm, fga = made_att(m.get("fieldGoalsMade-fieldGoalsAttempted"))
            tpm, tpa = made_att(m.get("threePointFieldGoalsMade-threePointFieldGoalsAttempted"))
            ftm, fta = made_att(m.get("freeThrowsMade-freeThrowsAttempted"))
            mins = fnum(m.get("minutes"))
            if mins <= 0 and fga == 0 and fta == 0:
                out["dnp"].append({**base, "reason": a.get("reason") or "DNP"})
                continue
            row = {**base, "st": 1 if a.get("starter") else 0, "min": mins, "pts": fnum(m.get("points")),
                   "fgm": fgm, "fga": fga, "tpm": tpm, "tpa": tpa, "ftm": ftm, "fta": fta,
                   "oreb": fnum(m.get("offensiveRebounds")), "dreb": fnum(m.get("defensiveRebounds")),
                   "reb": fnum(m.get("rebounds")), "ast": fnum(m.get("assists")), "stl": fnum(m.get("steals")),
                   "blk": fnum(m.get("blocks")), "tov": fnum(m.get("turnovers")), "pf": fnum(m.get("fouls")),
                   "pm": fnum(m.get("plusMinus"))}
            out["players"].append(row)
            if not row["st"] and tid in out["teams"]:
                out["teams"][tid]["bench"] += row["pts"]
    pb = _pbp(s.get("plays") or [], home, away)
    for tid in (home, away):
        if tid in out["teams"]:
            out["teams"][tid].update({"sec": pb["sec"][tid], "pot": pb["pot"][tid], "zones": pb["zones"][tid]})
    out["clutch"] = pb["clutch"]
    out["pzones"] = pb["pzones"]
    # closing odds
    pc = s.get("pickcenter") or []
    if pc:
        o = sorted(pc, key=lambda x: (x.get("provider") or {}).get("priority", 99))[0]
        hs = parse_odds_details(o.get("details"), habbr, aabbr)
        out["odds"] = {"spread": hs, "total": fnum(o.get("overUnder"), None),
                       "hml": fnum((o.get("homeTeamOdds") or {}).get("moneyLine"), None),
                       "aml": fnum((o.get("awayTeamOdds") or {}).get("moneyLine"), None)}
    return out


def fetch_game(eid):
    s = get_json(f"{ESPN}/summary?event={eid}")
    return process_summary(eid, s)


# --------------------------------------------------------------------------- live slate

def _odds_from_scoreboard(c, home_abbr, away_abbr):
    odds = c.get("odds") or []
    if not odds:
        return None
    o = sorted(odds, key=lambda x: (x.get("provider") or {}).get("priority", 99))[0]

    def g(path, key):
        cur = o
        for k in path:
            cur = (cur or {}).get(k)
        return (cur or {}).get(key) if isinstance(cur, dict) else None
    res = {"book": (o.get("provider") or {}).get("name"), "details": o.get("details")}
    for when in ("open", "close"):
        sp = g(["pointSpread", "home", when], "line")
        tot = g(["total", "over", when], "line")
        res[when] = {
            "spread": fnum(sp, None) if sp not in (None, "") else None,
            "spread_odds": fnum(g(["pointSpread", "home", when], "odds"), None),
            "away_spread_odds": fnum(g(["pointSpread", "away", when], "odds"), None),
            "total": fnum(str(tot).lstrip("ouOU"), None) if tot else None,
            "over_odds": fnum(g(["total", "over", when], "odds"), None),
            "under_odds": fnum(g(["total", "under", when], "odds"), None),
            "hml": fnum(g(["moneyline", "home", when], "odds"), None),
            "aml": fnum(g(["moneyline", "away", when], "odds"), None),
        }
    cur = res["close"]
    if cur["spread"] is None:
        cur["spread"] = parse_odds_details(o.get("details"), home_abbr, away_abbr)
    if cur["total"] is None:
        cur["total"] = fnum(o.get("overUnder"), None)
    return res


def fetch_slate(dates):
    """dates: list of YYYYMMDD (US dates). Returns list of game dicts with status/odds/venue."""
    out = {}
    for d in dates:
        try:
            sb = get_json(f"{ESPN}/scoreboard?dates={d}")
        except RuntimeError:
            continue
        for e in sb.get("events", []):
            c = e["competitions"][0]
            comp = {x["homeAway"]: x for x in c["competitors"]}
            st = c.get("status", {})
            out[e["id"]] = {
                "id": e["id"], "date": e["date"], "name": e.get("name"),
                "home": comp["home"]["id"], "away": comp["away"]["id"],
                "hs": int(fnum(comp["home"].get("score"))), "as": int(fnum(comp["away"].get("score"))),
                "state": st.get("type", {}).get("state"), "detail": st.get("type", {}).get("shortDetail"),
                "completed": bool(st.get("type", {}).get("completed")),
                "neutral": bool(c.get("neutralSite")),
                "venue": (c.get("venue") or {}).get("fullName"),
                "city": ((c.get("venue") or {}).get("address") or {}).get("city"),
                "broadcast": c.get("broadcast") or ", ".join(
                    n for b in c.get("broadcasts", []) for n in b.get("names", [])),
                "note": ((c.get("notes") or [{}])[0] or {}).get("headline"),
                "odds": _odds_from_scoreboard(c, comp["home"]["team"]["abbreviation"],
                                              comp["away"]["team"]["abbreviation"]),
            }
    return out


# --------------------------------------------------------------------------- rosters / injuries / lineups

def fetch_roster(tid):
    d = get_json(f"{ESPN}/teams/{tid}/roster")
    coach = d.get("coach") or [{}]
    coach = coach[0] if coach else {}
    out = {"coach": " ".join(x for x in (coach.get("firstName"), coach.get("lastName")) if x), "players": []}
    for a in d.get("athletes", []):
        out["players"].append({
            "id": a["id"], "name": a.get("displayName"), "pos": (a.get("position") or {}).get("abbreviation"),
            "jersey": a.get("jersey"), "age": a.get("age"),
            "headshot": (a.get("headshot") or {}).get("href")})
    return out


def fetch_injuries():
    d = get_json(f"{ESPN}/injuries")
    out = {}
    for t in d.get("injuries", []):
        for i in t.get("injuries", []):
            a = i.get("athlete", {})
            aid = None
            for l in a.get("links", []):
                m = re.search(r"/id/(\d+)", l.get("href", ""))
                if m:
                    aid = m.group(1)
                    break
            if not aid:
                continue
            det = i.get("details") or {}
            out[aid] = {"team": t.get("id"), "name": a.get("displayName"), "status": i.get("status"),
                        "date": i.get("date"), "short": i.get("shortComment"), "long": i.get("longComment"),
                        "type": " ".join(x for x in (det.get("side"), det.get("type"), det.get("detail")) if x
                                         and x != "Not Specified"),
                        "ret": det.get("returnDate"),
                        "fantasy": (det.get("fantasyStatus") or {}).get("abbreviation")}
    return out


def fetch_lineups(date_str):
    """NBA.com daily lineups (expected/confirmed starters). date_str = YYYYMMDD (US date)."""
    try:
        d = get_json(NBA_LINEUPS.format(date=date_str), tries=2, timeout=15,
                     headers={"Referer": "https://www.nba.com/", "Origin": "https://www.nba.com"})
    except RuntimeError:
        return []
    out = []
    for g in d.get("games", []):
        for side in ("homeTeam", "awayTeam"):
            t = g.get(side) or {}
            out.append({"nba_game": g.get("gameId"), "abbr": t.get("teamAbbreviation"),
                        "players": [{"name": p.get("playerName"), "pos": p.get("position"),
                                     "status": p.get("lineupStatus"), "roster": p.get("rosterStatus"),
                                     "ts": p.get("timestamp")} for p in t.get("players", [])]})
    return out


# --------------------------------------------------------------------------- positions / careers

def fetch_bbref_positions(season):
    html = http_get(BBREF_PER_GAME.format(year=season), headers={"Accept": "text/html"}).decode("utf-8", "ignore")
    out = {}
    for r in re.findall(r"<tr[^>]*>(.*?)</tr>", html, re.S):
        m = re.search(r'data-stat="name_display"[^>]*>(?:<a[^>]*>)?([^<]+)', r)
        p = re.search(r'data-stat="pos"[^>]*>([^<]*)', r)
        if m and p and p.group(1).strip() and m.group(1) != "Player":
            out.setdefault(norm_name(m.group(1)), p.group(1).strip())
    return out


def fetch_career(aid, season):
    """Returns prior-season and career-before-this-season shooting totals for an athlete."""
    d = get_json(f"{ESPN_WEB}/athletes/{aid}/stats")
    tot = next((c for c in d.get("categories", []) if c.get("name") == "totals"), None)
    avg = next((c for c in d.get("categories", []) if c.get("name") == "averages"), None)
    res = {"car": {"fgm": 0, "fga": 0, "tpm": 0, "tpa": 0, "ftm": 0, "fta": 0, "gp": 0, "pts": 0},
           "prev": {"fgm": 0, "fga": 0, "tpm": 0, "tpa": 0, "ftm": 0, "fta": 0, "gp": 0, "pts": 0, "min": 0}}
    if not tot:
        return res
    labels = tot.get("labels", [])
    alabels = (avg or {}).get("labels", [])
    avg_rows = (avg or {}).get("statistics", [])
    for i, row in enumerate(tot.get("statistics", [])):
        yr = int((row.get("season") or {}).get("year") or 0)
        if not yr or yr >= season:
            continue
        m = dict(zip(labels, row.get("stats", [])))
        fgm, fga = made_att(m.get("FG"))
        tpm, tpa = made_att(m.get("3PT"))
        ftm, fta = made_att(m.get("FT"))
        a = dict(zip(alabels, avg_rows[i].get("stats", []))) if i < len(avg_rows) else {}
        gp = fnum(a.get("GP"))
        buckets = [res["car"]] + ([res["prev"]] if yr == season - 1 else [])
        for b in buckets:
            b["fgm"] += fgm; b["fga"] += fga; b["tpm"] += tpm; b["tpa"] += tpa
            b["ftm"] += ftm; b["fta"] += fta; b["gp"] += gp; b["pts"] += fnum(m.get("PTS"))
        if yr == season - 1:
            res["prev"]["min"] += fnum(a.get("MIN")) * gp
    return res


# --------------------------------------------------------------------------- player props (DraftKings via ESPN)

PROP_TYPES = {"Total Points": "pts", "Total Rebounds": "reb", "Total Assists": "ast",
              "Total 3-Point Field Goals": "tpm", "Total Points, Rebounds, and Assists": "pra"}
PROP_MILESTONES = {"Points Milestones": "pts", "Rebounds Milestones": "reb", "Assists Milestones": "ast",
                   "3-Point Field Goals Milestones": "tpm", "Points + Assists + Rebounds Milestones": "pra"}
CORE = "https://sports.core.api.espn.com/v2/sports/basketball/leagues/nba"


def fetch_props(eid):
    """Over/under player props. ESPN lists each pair over-first (checked against milestone prices);
    where a matching milestone exists we use it to confirm which side is the over."""
    items = []
    page = 1
    while True:
        try:
            d = get_json(f"{CORE}/events/{eid}/competitions/{eid}/odds/100/propBets?limit=1000&page={page}", tries=2)
        except RuntimeError:
            if page == 1:
                return []  # props not posted yet
            break
        items += d.get("items", [])
        if page >= d.get("pageCount", 1):
            break
        page += 1
    aid = lambda x: ((x.get("athlete") or {}).get("$ref") or "").split("/athletes/")[-1].split("?")[0]
    pairs, miles = {}, {}
    for x in items:
        t = (x.get("type") or {}).get("name")
        tgt = ((x.get("current") or {}).get("target") or {}).get("value")
        dec = fnum(((x.get("odds") or {}).get("decimal") or {}).get("value"), None)
        if not aid(x) or tgt is None or not dec:
            continue
        if t in PROP_TYPES:
            pairs.setdefault((aid(x), PROP_TYPES[t]), []).append((float(tgt), dec, x))
        elif t in PROP_MILESTONES:
            miles[(aid(x), PROP_MILESTONES[t], float(tgt))] = dec
    out = []
    for (a, stat), rows in pairs.items():
        if len(rows) != 2 or rows[0][0] != rows[1][0]:
            continue
        line = rows[0][0]
        over, under = rows[0][1], rows[1][1]
        m = miles.get((a, stat, line + 0.5))
        if m and abs(under - m) < abs(over - m):
            over, under = under, over
        op = (((rows[0][2].get("open") or {}).get("target")) or {}).get("value")
        out.append({"aid": a, "stat": stat, "line": line, "over": over, "under": under, "open_line": op})
    return out
