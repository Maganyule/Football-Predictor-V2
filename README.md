# Football Predictor

Football match predictions for the top leagues, with an honest track record.
Built with Flask. Match data from football-data.org (free plan).

## Features
- Top picks across 5 leagues, filters, search and sorting
- Match details: likely scores, goals markets, form, head to head
- League tables, results, and a backtested track record
- Follow teams, save picks and check them after the match (stored on the phone)
- Share to WhatsApp, light and dark theme, installable app, offline fallback
- How it works, Legal, Privacy and responsible-gambling pages

## Run it on Render (free)
- Build command: `pip install -r requirements.txt`
- Start command: `gunicorn app:app --workers 1 --threads 4 --timeout 120`
- Environment variables:
  - `FOOTBALL_DATA_KEY` (required): your football-data.org API key
  - `PYTHON_VERSION`: `3.12.3`
  - `CONTACT_EMAIL` (optional): shown on the Legal page
- Health check path: `/healthz`

## Files
- `app.py` pages and routes
- `data.py` background data loader (keeps to the free plan's 10 requests a minute)
- `model.py` prediction model
- `*.html` page templates
- `app.css`, `app.js`, `sw.js` look, behaviour and offline support

## After editing app.css or app.js
Change `VERSION` at the top of `app.py` so phones load the new files.
