"""Football Predictor - web app (Flask)."""
import os
import re
import time

from flask import Flask, Response, abort, jsonify, render_template, request, send_from_directory

import data

BASE = os.path.dirname(os.path.abspath(__file__))
VERSION = "2.0.1"

app = Flask(__name__, template_folder=BASE, static_folder=None)
app.jinja_env.trim_blocks = True
app.jinja_env.lstrip_blocks = True

ASSETS = {
    "app.css", "app.js",
    "icon-192.png", "icon-512.png", "icon-maskable-512.png", "apple-touch-icon.png",
}


@app.template_filter("ago")
def ago(ts):
    if not ts:
        return ""
    s = int(time.time() - ts)
    if s < 60:
        return "just now"
    m = s // 60
    if m < 60:
        return "%d min ago" % m
    h = m // 60
    if h < 24:
        return "%d h ago" % h
    return "%d d ago" % (h // 24)


app.jinja_env.globals.update(leagues=data.LEAGUES, version=VERSION, site="Football Predictor")


@app.context_processor
def inject():
    return {"contact": os.environ.get("CONTACT_EMAIL", "")}


@app.before_request
def warm_up():
    data.start()  # cheap after the first call; begins loading match data as early as possible


@app.after_request
def headers(resp):
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    if resp.mimetype == "text/html":
        resp.headers["Cache-Control"] = "no-cache"
    return resp


def pick_league(default="PL", allow_all=False):
    code = request.args.get("league", default)
    if allow_all and code == "ALL":
        return "ALL"
    return code if code in data.BY_CODE else default


# ---------- pages ----------

@app.route("/")
def top():
    d = data.top_picks()
    d["rec"] = data.record(data.MAIN)["stats"]
    return render_template("top.html", nav="top", title="Top picks", **d)


@app.route("/matches")
def matches():
    code = pick_league()
    lg = data.league(code)
    return render_template("matches.html", nav="matches", title="Matches", league=code, lg=lg)


@app.route("/results")
def results():
    code = pick_league()
    lg = data.league(code)
    return render_template("results.html", nav="matches", title="Results", league=code, lg=lg)


@app.route("/match/<code>/<int:match_id>")
def match(code, match_id):
    if code not in data.BY_CODE:
        abort(404)
    lg, m = data.match_detail(code, match_id)
    title = "%s vs %s" % (m["home"], m["away"]) if m else "Match"
    return render_template("match.html", nav="matches", title=title, league=code, lg=lg, m=m)


@app.route("/tables")
def tables():
    code = pick_league()
    t = data.table(code)
    return render_template("tables.html", nav="tables", title="League table", league=code, t=t)


@app.route("/record")
def record():
    code = pick_league(default="ALL", allow_all=True)
    codes = data.MAIN if code == "ALL" else [code]
    d = data.record(codes)
    return render_template("record.html", nav="record", title="Track record", league=code, multi=code == "ALL", **d)


@app.route("/mine")
def mine():
    ids = []
    for part in request.args.get("teams", "").split(","):
        part = part.strip()
        if part.isdigit() and len(part) < 9:
            ids.append(int(part))
    ids = ids[:40]
    d = data.upcoming_for_teams(ids) if ids else {"matches": [], "loading": False, "updated": 0}
    return render_template("mine.html", nav="mine", title="My teams", tab="teams", ids=ids, **d)


@app.route("/picks")
def picks():
    return render_template("picks.html", nav="mine", title="My picks", tab="picks")


@app.route("/about")
def about():
    return render_template("about.html", nav="", title="How it works")


@app.route("/legal")
def legal():
    return render_template("legal.html", nav="", title="Legal")


@app.route("/offline")
def offline():
    return render_template("offline.html", nav="", title="Offline")


# ---------- small JSON endpoints ----------

@app.route("/api/outcomes")
def api_outcomes():
    pairs = []
    for part in request.args.get("ids", "").split(",")[:60]:
        m = re.fullmatch(r"([A-Z0-9]{2,4}):(\d{1,9})", part.strip())
        if m:
            pairs.append((m.group(1), int(m.group(2))))
    return jsonify(data.outcomes(pairs))


@app.route("/healthz")
def healthz():
    d = data.status()
    d["ok"] = True
    return jsonify(d)


# ---------- app files: manifest, service worker, icons, css, js ----------

@app.route("/manifest.json")
def manifest():
    body = {
        "id": "/",
        "name": "Football Predictor",
        "short_name": "Predictor",
        "description": "Football match predictions with an honest track record.",
        "start_url": "/",
        "scope": "/",
        "display": "standalone",
        "orientation": "portrait",
        "background_color": "#0b1220",
        "theme_color": "#0b1220",
        "icons": [
            {"src": "/assets/icon-192.png", "sizes": "192x192", "type": "image/png", "purpose": "any"},
            {"src": "/assets/icon-512.png", "sizes": "512x512", "type": "image/png", "purpose": "any"},
            {"src": "/assets/icon-maskable-512.png", "sizes": "512x512", "type": "image/png", "purpose": "maskable"},
        ],
        "shortcuts": [
            {"name": "Matches", "url": "/matches"},
            {"name": "Tables", "url": "/tables"},
            {"name": "Track record", "url": "/record"},
        ],
    }
    resp = jsonify(body)
    resp.mimetype = "application/manifest+json"
    return resp


@app.route("/sw.js")
def service_worker():
    resp = send_from_directory(BASE, "sw.js", mimetype="application/javascript")
    resp.headers["Cache-Control"] = "no-cache"
    resp.headers["Service-Worker-Allowed"] = "/"
    return resp


@app.route("/assets/<name>")
def assets(name):
    if name not in ASSETS:
        abort(404)
    resp = send_from_directory(BASE, name)
    resp.headers["Cache-Control"] = "public, max-age=86400"
    return resp


def _logo_svg(radius):
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 512 512">'
        '<defs><linearGradient id="bg" x1="0" y1="0" x2="1" y2="1">'
        '<stop offset="0" stop-color="#12233f"/><stop offset="1" stop-color="#0b1220"/>'
        "</linearGradient></defs>"
        '<rect width="512" height="512" rx="%d" fill="url(#bg)"/>'
        '<circle cx="256" cy="256" r="168" fill="none" stroke="#22c55e" stroke-width="14"/>'
        '<circle cx="256" cy="256" r="128" fill="#ffffff"/>'
        '<polygon points="256,208 301.7,241.2 284.2,294.8 227.8,294.8 210.3,241.2" fill="#0b1220"/>'
        '<g stroke="#0b1220" stroke-width="10" stroke-linecap="round">'
        '<line x1="256" y1="208" x2="256" y2="136"/><line x1="301.7" y1="241.2" x2="370" y2="219"/>'
        '<line x1="284.2" y1="294.8" x2="326" y2="353"/><line x1="227.8" y1="294.8" x2="186" y2="353"/>'
        '<line x1="210.3" y1="241.2" x2="142" y2="219"/></g></svg>' % radius
    )


@app.route("/icon.svg")
def icon_svg():
    resp = Response(_logo_svg(112), mimetype="image/svg+xml")
    resp.headers["Cache-Control"] = "public, max-age=86400"
    return resp


# ---------- errors ----------

@app.errorhandler(404)
def not_found(e):
    return render_template("error.html", nav="", title="Not found", code=404,
                           message="We could not find that page."), 404


@app.errorhandler(500)
def server_error(e):
    return render_template("error.html", nav="", title="Error", code=500,
                           message="Something went wrong on our side. Please try again in a minute."), 500


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", "8000")), debug=False)
