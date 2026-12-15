"""Match data: fetched from football-data.org in a background thread.

All API calls go through one worker thread that keeps to the free plan's
limit (10 requests a minute). Web pages never wait for the API: they show
what is ready and a loading state for the rest.
"""
import os
import threading
import time
import traceback
from collections import deque

import requests

import model as fm

API = "https://api.football-data.org/v4"

LEAGUES = [
    {"code": "PL", "name": "Premier League", "main": True, "top": 4, "top_label": "Top 4", "down": 3},
    {"code": "PD", "name": "La Liga", "main": True, "top": 4, "top_label": "Top 4", "down": 3},
    {"code": "SA", "name": "Serie A", "main": True, "top": 4, "top_label": "Top 4", "down": 3},
    {"code": "BL1", "name": "Bundesliga", "main": True, "top": 4, "top_label": "Top 4", "down": 2},
    {"code": "FL1", "name": "Ligue 1", "main": True, "top": 4, "top_label": "Top 4", "down": 2},
    {"code": "DED", "name": "Eredivisie", "main": False, "top": 0, "top_label": "", "down": 2},
    {"code": "PPL", "name": "Primeira Liga", "main": False, "top": 0, "top_label": "", "down": 2},
    {"code": "ELC", "name": "Championship", "main": False, "top": 2, "top_label": "Promotion (top 2)", "down": 3},
]
BY_CODE = {l["code"]: l for l in LEAGUES}
MAIN = [l["code"] for l in LEAGUES if l["main"]]

TTL_CUR = 20 * 60          # refresh this season's matches every 20 minutes
TTL_PREV = 7 * 24 * 3600   # last season hardly ever changes
TTL_STAND = 20 * 60
RETRY_AFTER = 60           # wait before trying again after an error
DENIED_RETRY = 6 * 3600    # wait before asking again for something not allowed


def api_key():
    return os.environ.get("FOOTBALL_DATA_KEY", "").strip()


def min_gap():
    return float(os.environ.get("FP_MIN_GAP", "6.5"))


def rate_block():
    return float(os.environ.get("FP_RATE_BLOCK", "65"))


class RateLimited(Exception):
    pass


class ApiError(Exception):
    def __init__(self, message, denied=False):
        Exception.__init__(self, message)
        self.denied = denied


def http_get(path, params=None):
    try:
        r = requests.get(API + path, headers={"X-Auth-Token": api_key()}, params=params, timeout=25)
    except requests.RequestException:
        raise ApiError("Could not reach football-data.org.")
    if r.status_code == 429:
        raise RateLimited()
    if r.status_code in (400, 401):
        raise ApiError("football-data.org did not accept the API key.", denied=True)
    if r.status_code in (403, 404):
        raise ApiError("This competition is not available on your football-data.org plan.", denied=True)
    if r.status_code != 200:
        raise ApiError("football-data.org returned error %d." % r.status_code)
    return r.json()


# ---------- the store and the worker thread ----------

_lock = threading.RLock()
_cond = threading.Condition(_lock)
_items = {}        # key -> {"value", "at", "tried", "error", "denied"}
_queue = deque()
_queued = set()    # keys waiting or running
_state = {"thread": None, "pid": None, "last_call": 0.0, "blocked": 0.0}
_alock = threading.Lock()
_acache = {}       # league code -> (signature, analysis)


def _enqueue(key, front=False):
    with _cond:
        if key in _queued:
            if front and key in _queue:
                _queue.remove(key)
                _queue.appendleft(key)
            return
        _queued.add(key)
        if front:
            _queue.appendleft(key)
        else:
            _queue.append(key)
        _cond.notify()


def _need(key, ttl, front=True):
    """Return the stored item (maybe stale) and queue a refresh if needed."""
    with _lock:
        it = _items.get(key)
        now = time.time()
        if it is not None and it.get("value") is not None and now - it["at"] < ttl:
            return it
        if key in _queued:
            if front:
                _enqueue(key, True)
            return it
        if it is not None and it.get("tried") and it.get("error"):
            wait = DENIED_RETRY if it.get("denied") else RETRY_AFTER
            if now - it["tried"] < wait:
                return it
        _enqueue(key, front)
        return it


def _fetch(key):
    kind, code, extra = key
    if kind == "m":
        params = {"season": extra} if extra else None
        return http_get("/competitions/%s/matches" % code, params).get("matches", [])
    payload = http_get("/competitions/%s/standings" % code)
    table = []
    for s in payload.get("standings", []):
        if s.get("type") == "TOTAL":
            table = s.get("table", [])
            break
    rows = []
    for t in table:
        tm = t.get("team") or {}
        rows.append(
            {
                "pos": t.get("position"),
                "team": fm.name_of(tm),
                "crest": tm.get("crest") or "",
                "played": t.get("playedGames") or 0,
                "won": t.get("won") or 0,
                "draw": t.get("draw") or 0,
                "lost": t.get("lost") or 0,
                "gf": t.get("goalsFor") or 0,
                "ga": t.get("goalsAgainst") or 0,
                "gd": t.get("goalDifference") or 0,
                "pts": t.get("points") or 0,
            }
        )
    return rows


def _store(key, value):
    now = time.time()
    with _lock:
        _items[key] = {"value": value, "at": now, "tried": now, "error": None, "denied": False}
    kind, code, extra = key
    if kind == "m" and extra is None:
        year = fm.prev_year(value)
        if year:
            _need(("m", code, year), TTL_PREV, front=True)


def _record_error(key, message, denied=False):
    with _lock:
        old = _items.get(key)
        it = dict(old) if old else {"value": None, "at": 0}
        it.update(error=message, tried=time.time(), denied=denied)
        _items[key] = it


def _run(key):
    """Fetch one key. Returns True if it was put back in the queue."""
    wait = max(_state["last_call"] + min_gap() - time.time(), _state["blocked"] - time.time(), 0)
    if wait > 0:
        time.sleep(wait)
    _state["last_call"] = time.time()
    try:
        value = _fetch(key)
    except RateLimited:
        _state["blocked"] = time.time() + rate_block()
        with _cond:
            _queue.appendleft(key)
        return True
    except ApiError as e:
        _record_error(key, str(e), e.denied)
        return False
    _store(key, value)
    return False


def _worker():
    while True:
        with _cond:
            while not _queue:
                _cond.wait()
            key = _queue.popleft()
        requeued = False
        try:
            requeued = _run(key)
        except Exception as e:  # the worker must never stop
            _record_error(key, "Unexpected error: %s" % e)
        if not requeued:
            with _lock:
                _queued.discard(key)


def start():
    """Start the background worker (once per process) and warm up the main leagues."""
    if not api_key():
        return
    with _lock:
        t = _state["thread"]
        if t is not None and _state["pid"] == os.getpid() and t.is_alive():
            return
        _state["pid"] = os.getpid()
        t = threading.Thread(target=_worker, name="fp-worker", daemon=True)
        _state["thread"] = t
        t.start()
    for code in MAIN:
        _need(("m", code, None), TTL_CUR, front=False)


# ---------- what the pages ask for (never blocks) ----------

NO_KEY = "The API key is missing. Add FOOTBALL_DATA_KEY in your hosting settings."


def league(code, front=True, trigger=True):
    """State of one league: {"state": "loading" | "error" | "ready", ...}."""
    if code not in BY_CODE:
        return {"state": "error", "error": "Unknown league."}
    if not api_key():
        return {"state": "error", "error": NO_KEY}
    start()
    ckey = ("m", code, None)
    cur = _need(ckey, TTL_CUR, front) if trigger else _items.get(ckey)
    if cur is None or cur.get("value") is None:
        if cur is not None and cur.get("error") and ckey not in _queued:
            return {"state": "error", "error": cur["error"], "denied": bool(cur.get("denied"))}
        return {"state": "loading"}

    prev = None
    year = fm.prev_year(cur["value"])
    if year:
        pkey = ("m", code, year)
        prev = _need(pkey, TTL_PREV, front) if trigger else _items.get(pkey)
        settled = prev is not None and (prev.get("value") is not None or prev.get("tried"))
        if not settled:
            return {"state": "loading"}
    prev_value = prev["value"] if prev is not None and prev.get("value") is not None else []
    sig = (cur["at"], prev["at"] if prev_value else 0)
    with _alock:
        cached = _acache.get(code)
        if cached is not None and cached[0] == sig:
            analysis = cached[1]
        else:
            try:
                analysis = fm.analyse(cur["value"], prev_value)
            except Exception:
                traceback.print_exc()
                return {"state": "error", "error": "Could not process the match data for this league."}
            _acache[code] = (sig, analysis)
    return {"state": "ready", "analysis": analysis, "updated": cur["at"], "name": BY_CODE[code]["name"]}


def table(code):
    """League table: official if possible, otherwise calculated from results."""
    if code not in BY_CODE:
        return {"state": "error", "error": "Unknown league."}
    if not api_key():
        return {"state": "error", "error": NO_KEY}
    start()
    cfg = BY_CODE[code]
    skey = ("s", code, None)
    st = _need(skey, TTL_STAND, True)
    if st is not None and st.get("value"):
        rows = fm.mark_zones([dict(r) for r in st["value"]], cfg["top"], cfg["down"])
        return {"state": "ready", "rows": rows, "source": "official", "updated": st["at"], "cfg": cfg}
    failed = st is not None and st.get("tried") and skey not in _queued
    if not failed:
        return {"state": "loading"}
    lg = league(code)
    if lg["state"] != "ready":
        return lg if lg["state"] == "error" else {"state": "loading"}
    raw = _items[("m", code, None)]["value"]
    rows = fm.mark_zones(fm.table_from_matches(raw), cfg["top"], cfg["down"])
    return {"state": "ready", "rows": rows, "source": "calculated", "updated": lg["updated"], "cfg": cfg}


def top_picks(days=7, limit=40):
    end = time.time() + days * 86400
    picks, loading, errors, newest = [], [], [], 0
    for code in MAIN:
        lg = league(code, front=False)
        name = BY_CODE[code]["name"]
        if lg["state"] == "ready":
            newest = max(newest, lg["updated"])
            for m in lg["analysis"]["upcoming"]:
                if m["ts"] <= end:
                    item = dict(m)
                    item["league"] = name
                    item["code"] = code
                    picks.append(item)
        elif lg["state"] == "loading":
            loading.append(name)
        else:
            errors.append(lg["error"])
    picks.sort(key=lambda m: (-m["confidence"], m["ts"]))
    return {"picks": picks[:limit], "loading": loading, "errors": sorted(set(errors)), "updated": newest}


def upcoming_for_teams(team_ids):
    """Upcoming matches that involve any of the given team ids (for the 'My teams' page)."""
    ids = set(team_ids)
    found, loading, newest = [], False, 0
    for l in LEAGUES:
        code = l["code"]
        lg = league(code, front=False, trigger=l["main"])
        if lg["state"] == "loading" and l["main"]:
            loading = True
        if lg["state"] != "ready":
            continue
        newest = max(newest, lg["updated"])
        for m in lg["analysis"]["upcoming"]:
            if m["home_id"] in ids or m["away_id"] in ids:
                item = dict(m)
                item["league"] = l["name"]
                item["code"] = code
                found.append(item)
    found.sort(key=lambda m: m["ts"])
    return {"matches": found, "loading": loading, "updated": newest}


def record(codes):
    results, per_league, loading, errors = [], [], [], []
    for code in codes:
        lg = league(code, front=len(codes) == 1)
        name = BY_CODE[code]["name"]
        if lg["state"] == "ready":
            rs = lg["analysis"]["results"]
            results.extend(rs)
            n = len(rs)
            c = sum(1 for r in rs if r["correct"])
            per_league.append({"code": code, "name": name, "n": n, "correct": c,
                               "percent": round(100 * c / n) if n else 0})
        elif lg["state"] == "loading":
            loading.append(name)
        else:
            errors.append(lg["error"])
    stats = fm.track_stats(results) if results else None
    return {"stats": stats, "per_league": per_league, "loading": loading, "errors": sorted(set(errors)),
            "loaded": len(per_league)}


def outcomes(pairs):
    """Look up final scores for saved picks. pairs = [(league code, match id), ...]."""
    by_league = {}
    out = {}
    for code, mid in pairs:
        key = "%s:%d" % (code, mid)
        if code not in BY_CODE:
            out[key] = {"status": "unknown"}
            continue
        if code not in by_league:
            lg = league(code, front=False)
            raw = None
            if lg["state"] == "ready":
                raw = {m.get("id"): m for m in _items[("m", code, None)]["value"]}
            by_league[code] = (lg["state"], raw)
        state, raw = by_league[code]
        if state == "loading":
            out[key] = {"status": "loading"}
        elif state == "error" or raw is None:
            out[key] = {"status": "unknown"}
        else:
            m = raw.get(mid)
            if m is None:
                out[key] = {"status": "unknown"}
                continue
            ft = (m.get("score") or {}).get("fullTime") or {}
            if m.get("status") == "FINISHED" and ft.get("home") is not None and ft.get("away") is not None:
                hg, ag = ft["home"], ft["away"]
                out[key] = {"status": "finished", "score": "%d-%d" % (hg, ag),
                            "actual": "H" if hg > ag else ("A" if ag > hg else "D")}
            elif m.get("status") in ("POSTPONED", "CANCELLED", "SUSPENDED", "AWARDED"):
                out[key] = {"status": "void"}
            else:
                out[key] = {"status": "pending"}
    return out


def match_detail(code, match_id):
    lg = league(code)
    if lg["state"] != "ready":
        return lg, None
    return lg, fm.match_detail(lg["analysis"], match_id)


def status():
    """Small summary used by /healthz and for debugging."""
    with _lock:
        return {
            "key_set": bool(api_key()),
            "loaded": sorted("%s%s" % (k[1], "" if k[2] is None else "-" + str(k[2]))
                             for k, v in _items.items() if v.get("value") is not None),
            "queued": len(_queued),
        }
