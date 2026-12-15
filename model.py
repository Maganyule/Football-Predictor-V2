"""Prediction model and match analysis. Pure Python, no web code."""
import copy
import math
from collections import deque
from datetime import datetime, timezone

K = 5               # smoothing: how much we trust the league average early on
HALF_LIFE = 90.0    # days: a match this old counts half as much
RHO = -0.10         # draw fix: makes 0-0 and 1-1 a bit more likely
SHRINK = 0.10       # pull predictions slightly toward the league's normal rates (avoids overconfidence)
MIN_MATCHES = 30    # matches needed before we start predicting
UPCOMING_LIMIT = 60

LABELS = {"H": "Home win", "D": "Draw", "A": "Away win"}
KEYS = {"H": "home", "D": "draw", "A": "away"}


def when(text):
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


def name_of(t):
    return t.get("shortName") or t.get("name") or "TBD"


def split(matches):
    finished, upcoming = [], []
    for m in matches:
        if (m.get("homeTeam") or {}).get("id") is None or (m.get("awayTeam") or {}).get("id") is None:
            continue
        if not m.get("utcDate"):
            continue
        ft = (m.get("score") or {}).get("fullTime") or {}
        m.setdefault("score", {})["fullTime"] = {"home": ft.get("home"), "away": ft.get("away")}
        ft = m["score"]["fullTime"]
        if m.get("status") == "FINISHED" and ft["home"] is not None and ft["away"] is not None:
            finished.append(m)
        elif m.get("status") in ("SCHEDULED", "TIMED"):
            upcoming.append(m)
    return finished, upcoming


def prev_year(matches):
    for m in matches:
        start = (m.get("season") or {}).get("startDate")
        if start:
            return int(start[:4]) - 1
    return None


# ---------- the maths ----------

def new_model():
    return {"n": 0, "hg": 0, "ag": 0, "h": 0, "d": 0, "a": 0, "teams": {}}


def team(model, tid, now):
    t = model["teams"].get(tid)
    if t is None:
        t = {"gf": 0.0, "ga": 0.0, "gn": 0.0, "t": now, "form": deque(maxlen=5)}
        model["teams"][tid] = t
    days = (now - t["t"]).total_seconds() / 86400
    if days > 0:
        f = 0.5 ** (days / HALF_LIFE)
        t["gf"] *= f
        t["ga"] *= f
        t["gn"] *= f
        t["t"] = now
    return t


def update(model, hid, aid, hg, ag, now):
    h = team(model, hid, now)
    a = team(model, aid, now)
    h["gf"] += hg
    h["ga"] += ag
    h["gn"] += 1
    a["gf"] += ag
    a["ga"] += hg
    a["gn"] += 1
    h["form"].append("W" if hg > ag else ("D" if hg == ag else "L"))
    a["form"].append("W" if ag > hg else ("D" if hg == ag else "L"))
    model["n"] += 1
    model["hg"] += hg
    model["ag"] += ag
    model["h" if hg > ag else ("d" if hg == ag else "a")] += 1


def pmf(lam, size=10):
    out = [math.exp(-lam)]
    for k in range(1, size):
        out.append(out[-1] * lam / k)
    return out


def tau(i, j, lh, la):
    if i == 0 and j == 0:
        return 1 - lh * la * RHO
    if i == 0 and j == 1:
        return 1 + lh * RHO
    if i == 1 and j == 0:
        return 1 + la * RHO
    if i == 1 and j == 1:
        return 1 - RHO
    return 1.0


def score_grid(lam_h, lam_a):
    ph, pa = pmf(lam_h), pmf(lam_a)
    cells, total = [], 0.0
    for i in range(10):
        for j in range(10):
            p = ph[i] * pa[j] * tau(i, j, lam_h, lam_a)
            cells.append((p, i, j))
            total += p
    return cells, total


def predict(model, hid, aid, now):
    """Returns (p_home, p_draw, p_away, expected_home_goals, expected_away_goals)."""
    n = model["n"]
    if n == 0:
        return (1 / 3, 1 / 3, 1 / 3, 1.3, 1.1)
    avg_h = max(model["hg"] / n, 0.2)
    avg_a = max(model["ag"] / n, 0.2)
    mu = (avg_h + avg_a) / 2
    h = team(model, hid, now)
    a = team(model, aid, now)

    def strength(t):
        att = ((t["gf"] + K * mu) / (t["gn"] + K)) / mu
        dfn = ((t["ga"] + K * mu) / (t["gn"] + K)) / mu
        return att, dfn

    h_att, h_def = strength(h)
    a_att, a_def = strength(a)
    lam_h = min(max(avg_h * h_att * a_def, 0.2), 4.5)
    lam_a = min(max(avg_a * a_att * h_def, 0.2), 4.5)

    cells, total = score_grid(lam_h, lam_a)
    home = sum(p for p, i, j in cells if i > j)
    draw = sum(p for p, i, j in cells if i == j)
    away = sum(p for p, i, j in cells if i < j)
    ph, pd, pa = home / total, draw / total, away / total
    if n >= 20:
        ph = (1 - SHRINK) * ph + SHRINK * model["h"] / n
        pd = (1 - SHRINK) * pd + SHRINK * model["d"] / n
        pa = (1 - SHRINK) * pa + SHRINK * model["a"] / n
    return (ph, pd, pa, lam_h, lam_a)


def best(probs):
    three = list(probs[:3])
    idx = three.index(max(three))
    return "HDA"[idx], round(max(three) * 100)


def level_of(conf):
    if conf >= 55:
        return "high"
    if conf >= 45:
        return "mid"
    return "low"


def safer(probs):
    if probs[0] >= probs[2]:
        return "Home or Draw", round((probs[0] + probs[1]) * 100)
    return "Draw or Away", round((probs[1] + probs[2]) * 100)


# ---------- analysis of a whole league ----------

def analyse(cur_matches, prev_matches=None):
    prev_matches = prev_matches or []
    cur_finished, upcoming = split(cur_matches)
    prev_finished, _ = split(prev_matches)

    rows = [(m, False) for m in prev_finished] + [(m, True) for m in cur_finished]
    rows.sort(key=lambda r: r[0]["utcDate"])
    upcoming.sort(key=lambda m: m["utcDate"])
    upcoming = upcoming[:UPCOMING_LIMIT]

    mdl = new_model()
    results = []
    for m, is_current in rows:
        t = when(m["utcDate"])
        hid, aid = m["homeTeam"]["id"], m["awayTeam"]["id"]
        hg = m["score"]["fullTime"]["home"]
        ag = m["score"]["fullTime"]["away"]
        if is_current and mdl["n"] >= MIN_MATCHES:
            probs = predict(mdl, hid, aid, t)
            pick, conf = best(probs)
            actual = "H" if hg > ag else ("A" if ag > hg else "D")
            results.append(
                {
                    "id": m.get("id"),
                    "date": m["utcDate"],
                    "home": name_of(m["homeTeam"]),
                    "away": name_of(m["awayTeam"]),
                    "home_crest": m["homeTeam"].get("crest") or "",
                    "away_crest": m["awayTeam"].get("crest") or "",
                    "score": "%d-%d" % (hg, ag),
                    "pick": LABELS[pick],
                    "pick_code": pick,
                    "pick_key": KEYS[pick],
                    "actual": actual,
                    "confidence": conf,
                    "level": level_of(conf),
                    "correct": pick == actual,
                    "safer": safer(probs)[0],
                    "safer_pct": safer(probs)[1],
                    "safer_ok": actual in (("H", "D") if probs[0] >= probs[2] else ("D", "A")),
                }
            )
        update(mdl, hid, aid, hg, ag, t)

    total = len(results)
    correct = sum(1 for r in results if r["correct"])
    home_wins = sum(1 for r in results if r["actual"] == "H")
    summary = {
        "total": total,
        "correct": correct,
        "percent": round(100 * correct / total) if total else 0,
        "baseline": round(100 * home_wins / total) if total else 0,
        "last_season": len(prev_finished) > 0,
    }

    now = datetime.now(timezone.utc)
    ups = []
    for m in upcoming:
        hid, aid = m["homeTeam"]["id"], m["awayTeam"]["id"]
        probs = predict(mdl, hid, aid, now)
        pick, conf = best(probs)
        s_label, s_pct = safer(probs)
        ups.append(
            {
                "id": m.get("id"),
                "date": m["utcDate"],
                "ts": when(m["utcDate"]).timestamp(),
                "matchday": m.get("matchday"),
                "home": name_of(m["homeTeam"]),
                "away": name_of(m["awayTeam"]),
                "home_id": hid,
                "away_id": aid,
                "home_crest": m["homeTeam"].get("crest") or "",
                "away_crest": m["awayTeam"].get("crest") or "",
                "home_form": "".join(team(mdl, hid, now)["form"]),
                "away_form": "".join(team(mdl, aid, now)["form"]),
                "p_home": round(probs[0] * 100),
                "p_draw": round(probs[1] * 100),
                "p_away": round(probs[2] * 100),
                "xg_home": round(probs[3], 1),
                "xg_away": round(probs[4], 1),
                "pick": LABELS[pick],
                "pick_code": pick,
                "pick_key": KEYS[pick],
                "confidence": conf,
                "level": level_of(conf),
                "safer": s_label,
                "safer_pct": s_pct,
            }
        )

    finished = sorted(prev_finished + cur_finished, key=lambda m: m["utcDate"])
    return {
        "upcoming": ups,
        "raw_upcoming": upcoming,
        "results": results,
        "summary": summary,
        "model": mdl,
        "finished": finished,
    }


# ---------- match details ----------

def recent(finished, tid, n):
    out = []
    for m in reversed(finished):
        hid, aid = m["homeTeam"]["id"], m["awayTeam"]["id"]
        if tid not in (hid, aid):
            continue
        hg = m["score"]["fullTime"]["home"]
        ag = m["score"]["fullTime"]["away"]
        home = tid == hid
        gf, ga = (hg, ag) if home else (ag, hg)
        opp = m["awayTeam"] if home else m["homeTeam"]
        out.append(
            {
                "date": m["utcDate"],
                "opp": name_of(opp),
                "venue": "H" if home else "A",
                "score": "%d-%d" % (gf, ga),
                "res": "W" if gf > ga else ("D" if gf == ga else "L"),
                "gf": gf,
                "ga": ga,
            }
        )
        if len(out) >= n:
            break
    return out


def head_to_head(finished, hid, aid, n=5):
    rows, won, drawn, lost = [], 0, 0, 0
    for m in reversed(finished):
        if {m["homeTeam"]["id"], m["awayTeam"]["id"]} != {hid, aid}:
            continue
        hg = m["score"]["fullTime"]["home"]
        ag = m["score"]["fullTime"]["away"]
        mine = hg if m["homeTeam"]["id"] == hid else ag
        theirs = ag if m["homeTeam"]["id"] == hid else hg
        if mine > theirs:
            won += 1
        elif mine == theirs:
            drawn += 1
        else:
            lost += 1
        rows.append(
            {
                "date": m["utcDate"],
                "home": name_of(m["homeTeam"]),
                "away": name_of(m["awayTeam"]),
                "score": "%d-%d" % (hg, ag),
            }
        )
    return {"rows": rows[:n], "won": won, "drawn": drawn, "lost": lost, "total": len(rows)}


def _avg(rows, key):
    return round(sum(r[key] for r in rows) / len(rows), 1) if rows else 0


def match_detail(analysis, match_id):
    up = None
    for u in analysis["upcoming"]:
        if u.get("id") == match_id:
            up = u
            break
    if up is None:
        return None
    mdl = copy.deepcopy(analysis["model"])  # predict() decays team data, so work on a copy
    finished = analysis["finished"]
    now = datetime.now(timezone.utc)
    hid, aid = up["home_id"], up["away_id"]
    probs = predict(mdl, hid, aid, now)
    lam_h, lam_a = probs[3], probs[4]
    cells, total = score_grid(lam_h, lam_a)
    cells.sort(reverse=True)
    top_scores = [
        {"score": "%d-%d" % (i, j), "pct": round(100 * p / total, 1)} for p, i, j in cells[:6]
    ]
    over25 = sum(p for p, i, j in cells if i + j >= 3) / total
    btts = sum(p for p, i, j in cells if i >= 1 and j >= 1) / total
    home_recent = recent(finished, hid, 10)
    away_recent = recent(finished, aid, 10)
    d = dict(up)
    d.update(
        {
            "top_scores": top_scores,
            "over25": round(over25 * 100),
            "btts": round(btts * 100),
            "home_recent": home_recent[:5],
            "away_recent": away_recent[:5],
            "home_for": _avg(home_recent, "gf"),
            "home_against": _avg(home_recent, "ga"),
            "away_for": _avg(away_recent, "gf"),
            "away_against": _avg(away_recent, "ga"),
            "h2h": head_to_head(finished, hid, aid),
        }
    )
    return d


# ---------- league table ----------

def table_from_matches(matches):
    finished, _ = split(matches)
    finished.sort(key=lambda m: m["utcDate"])
    teams = {}

    def row(tm):
        r = teams.get(tm["id"])
        if r is None:
            r = {"team": name_of(tm), "crest": tm.get("crest") or "", "played": 0, "won": 0,
                 "draw": 0, "lost": 0, "gf": 0, "ga": 0, "pts": 0}
            teams[tm["id"]] = r
        return r

    for m in finished:
        h, a = row(m["homeTeam"]), row(m["awayTeam"])
        hg = m["score"]["fullTime"]["home"]
        ag = m["score"]["fullTime"]["away"]
        for r, gf, ga in ((h, hg, ag), (a, ag, hg)):
            r["played"] += 1
            r["gf"] += gf
            r["ga"] += ga
            if gf > ga:
                r["won"] += 1
                r["pts"] += 3
            elif gf == ga:
                r["draw"] += 1
                r["pts"] += 1
            else:
                r["lost"] += 1
    rows = list(teams.values())
    for r in rows:
        r["gd"] = r["gf"] - r["ga"]
    rows.sort(key=lambda r: (-r["pts"], -r["gd"], -r["gf"], r["team"]))
    for i, r in enumerate(rows, 1):
        r["pos"] = i
    return rows


def mark_zones(rows, top, down):
    n = len(rows)
    for r in rows:
        if top and r["pos"] <= top:
            r["zone"] = "top"
        elif down and r["pos"] > n - down:
            r["zone"] = "down"
        else:
            r["zone"] = ""
    return rows


# ---------- track record ----------

def _group(rows):
    n = len(rows)
    c = sum(1 for r in rows if r["correct"])
    s = sum(1 for r in rows if r["safer_ok"])
    return {
        "n": n,
        "correct": c,
        "percent": round(100 * c / n) if n else 0,
        "safer_percent": round(100 * s / n) if n else 0,
        "avg_conf": round(sum(r["confidence"] for r in rows) / n) if n else 0,
    }


def track_stats(results):
    total = len(results)
    correct = sum(1 for r in results if r["correct"])
    home_wins = sum(1 for r in results if r["actual"] == "H")
    levels = [("Strong", "high"), ("Medium", "mid"), ("Close call", "low")]
    picks = [("Home win", "H"), ("Draw", "D"), ("Away win", "A")]
    safers = ["Home or Draw", "Draw or Away"]
    return {
        "total": total,
        "correct": correct,
        "percent": round(100 * correct / total) if total else 0,
        "baseline": round(100 * home_wins / total) if total else 0,
        "safer_correct": sum(1 for r in results if r["safer_ok"]),
        "by_level": [dict(_group([r for r in results if r["level"] == k]), label=lb) for lb, k in levels],
        "by_pick": [dict(_group([r for r in results if r["pick_code"] == k]), label=lb) for lb, k in picks],
        "by_safer": [dict(_group([r for r in results if r["safer"] == lb]), label=lb) for lb in safers],
        }
