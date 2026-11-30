# NBA Matchup Board

A self-updating website that breaks down every NBA game using the data points from the
game-simulator skill (NBA module): team ratings, form vs norm, schedule spot, injuries,
expected/confirmed starters, mismatches, defence vs position, rosters and a baseline
expected-points build compared with the market.

## How it works

- `build/build_data.py` pulls the data and writes JSON into `site/data/`.
  Python 3.9+ standard library only, no packages to install.
- `site/` is a static website (plain HTML/CSS/JS) that reads that JSON.
- `.github/workflows/update.yml` rebuilds the data every 15 minutes and publishes the
  site to GitHub Pages. Finished box scores are cached, so each run only fetches new games.
- On a game page, live scores refresh every minute straight from ESPN.

## Data sources

| Data | Source |
|---|---|
| Schedule, box scores, play-by-play (shot zones, 2nd-chance points, points off turnovers, clutch), odds (DraftKings), injuries, rosters, career stats | ESPN public JSON feeds |
| Expected / confirmed starting lineups | NBA.com daily lineups feed |
| Player positions (PG/SG/SF/PF/C) for defence vs position | Basketball-Reference (falls back to ESPN G/F/C) |

Not available: Synergy play-type data and NBA.com player-tracking matchup data. The NBA
stats API blocks automated access.

## Run locally

```bash
python3 build/build_data.py
```

```bash
cd site && python3 -m http.server 8000
```

Then open http://localhost:8000.

## Set up on GitHub (one time)

1. Push this repo to GitHub. Make it **public**: GitHub Pages and unlimited Actions minutes are
   free for public repos. A private repo running every 15 minutes would use about 3,000 of the
   2,000 free minutes a month.
2. Settings → Pages → Build and deployment → Source: **GitHub Actions**.
3. Actions tab → "Update NBA data and deploy" → **Run workflow** for the first build.
   After that it runs on its own.

The site URL is `https://<your-username>.github.io/<repo-name>/`.
