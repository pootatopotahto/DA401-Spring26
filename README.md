# Uncovering the Sacred Stat: Reverse-Engineering HLTV's Rating 3.0

Daniel Chu | DA 401 – Spring 2026 | Professor Mason Shero

---

## What this is

Code and data for my DA 401 capstone. The paper reverse-engineers HLTV's Rating 3.0 using OLS regression on 1,822 player-event observations from S-tier LAN events (2021–2025), then uses the residuals to figure out which player types the formula quietly rewards or penalizes.

---

## Files

```
├── hltv_player_scraper.py              # scrapes HLTV stats pages
├── add_rankings.py                     # joins team ranking data
├── analysis_rating30.py                # all models and figures
├── hltv_player_event_stats_ranked.csv  # final dataset (1,822 rows × 89 columns)
└── README.md
```

---

## Dataset

Each row is one player at one event. The unit of observation is a player-event aggregate, not per-map or per-match.

| Columns | What they are |
|---|---|
| `player_id`, `handle`, `team`, `country` | player identifiers |
| `event_id`, `event_name`, `year`, `era` | event metadata |
| `is_major`, `is_prestige` | flags for majors and IEM Cologne/Katowice |
| `rating`, `t_rating`, `ct_rating` | HLTV composite rating and side splits |
| `kpr`, `dpr`, `kast_pct`, `adr`, `impact` | core inputs shared across Rating 2.0 and 3.0 |
| `swing_pct`, `mk_rating` | Rating 3.0-specific inputs |
| `score_firepower` … `score_utility` | seven HLTV role scores |
| `opening_kills_pr`, `traded_deaths_pct`, `sniper_kills_pr`, etc. | detailed sub-statistics |
| `team_rank_pre`, `team_rank_post`, `team_rank_change`, etc. | pre/post-event HLTV team rankings |

**Era boundary:** September 27, 2023 (CS2 launch). Rows with `era == "csgo"` carry Rating 2.0; rows with `era == "cs2"` carry Rating 3.0. `swing_pct` is CS2-era only and correctly null for CS:GO-era rows.

---

## Scripts

### `hltv_player_scraper.py`

Hits one URL per player × event:
```
https://www.hltv.org/stats/players/{player_id}/{handle}?event={event_id}
```
~1,860 requests total. Uses cloudscraper with an undetected-chromedriver fallback. Saves progress after each successful request so interrupted runs can resume. Skips any player with id=0 (placeholder). Player pool is HLTV Top 20 plus next 20 by raw rating per year, 2021–2025, covering 86 unique players across 45 events.

```bash
pip install cloudscraper undetected-chromedriver beautifulsoup4 pandas
python hltv_player_scraper.py
# output: hltv_player_event_stats.csv
```

### `add_rankings.py`

Takes the scraper output and joins pre/post-event HLTV team rankings from `hltv_rankings_cache.json` (written by the scraper). Looks up the ranking snapshot from the Monday before each event starts and the Monday after it ends.

```bash
python add_rankings.py \
  --in hltv_player_event_stats.csv \
  --cache hltv_rankings_cache.json \
  --out hltv_player_event_stats_ranked.csv
```

### `analysis_rating30.py`

All five model specifications from the paper plus robustness checks. Figures save as `.png` to the working directory; regression summaries print to stdout.

| Model | N | Predictors | Paper location |
|---|---|---|---|
| Rating 2.0 approximation | 759 | KPR, DPR, KAST, ADR, Impact | Table 1, Figure 1 |
| Rating 3.0 baseline | 1,063 | shared vars only | Figure 2 |
| Rating 3.0 full | 1,063 | + Swing, MK Rating | Table 2, Figure 3 |
| Rating 3.0 expanded | 1,063 | + 7 behavioral indicators | Section 3.2 |
| Cross-era divergence | 46 players | R2.0 model on CS2 data | Table 3, Figures 5–7 |
| Residual analysis | CS2 players | per-player mean residuals | Tables 4–5, Figure 8 |

```bash
pip install pandas numpy statsmodels scipy matplotlib
python analysis_rating30.py
```

---

## Reproducing from scratch

1. Run `hltv_player_scraper.py` — takes several hours due to rate limiting.
2. Run `add_rankings.py` to join team rankings.
3. Run `analysis_rating30.py` for all tables and figures.

To skip scraping, start at step 3 using the included CSV.

---

## Dependencies

```
python >= 3.9
pandas, numpy, statsmodels, scipy, matplotlib
beautifulsoup4, cloudscraper, undetected-chromedriver
```

---

HLTV does not have a public API. All data comes from publicly accessible stats pages. The scraper is rate-limited by design.
