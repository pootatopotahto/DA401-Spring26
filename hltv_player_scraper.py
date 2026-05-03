"""
HLTV Player-Event Stats Scraper
================================
Strategy: For each target player × S-tier event, hit ONE page:
    https://www.hltv.org/stats/players/{player_id}/{handle}?event={event_id}

Stats are event-aggregated (per-map averages over the whole event).

Output:
    hltv_player_event_stats.csv   — one row per player × event (maps_played > 0)
    hltv_checkpoint.json          — resume state

Run locally:
    pip install requests beautifulsoup4 pandas lxml
    python hltv_player_scraper.py

Optional env vars:
    HLTV_COOKIE          — paste your HLTV session cookie if hitting 403s
    HLTV_BROWSER_FALLBACK=1  — use undetected-chromedriver as fallback
"""

import requests
import re
import json
import os
import time
import random
import atexit
from datetime import date, timedelta

from bs4 import BeautifulSoup
import pandas as pd
from types import SimpleNamespace

try:
    import cloudscraper
except ImportError:
    cloudscraper = None
try:
    import undetected_chromedriver as uc
except ImportError:
    uc = None

# ── Config ────────────────────────────────────────────────────────────────────

MIN_MAPS              = 1      # ignore rows where maps_played < this
USE_BROWSER_FALLBACK  = os.getenv("HLTV_BROWSER_FALLBACK", "0") == "1"
HEADLESS_BROWSER      = os.getenv("HLTV_HEADLESS", "0") == "1"
# Browser-primary: use visible Chrome for every request (bypasses Cloudflare).
USE_BROWSER_PRIMARY   = os.getenv("HLTV_BROWSER_PRIMARY", "1") == "1"
OUT_CSV               = "hltv_player_event_stats.csv"
CKPT                  = "hltv_checkpoint.json"
RANKINGS_CACHE        = "hltv_rankings_cache.json"

# ── Player registry ───────────────────────────────────────────────────────────
# Format: handle (lowercase, as in HLTV URL) → (hltv_player_id, years_active)
# years_active: list of years this player appears in the top-30 sample
# IDs sourced from HLTV profile URLs: hltv.org/player/{id}/{handle}

PLAYER_REGISTRY = {
    # handle (must match HLTV URL slug exactly) → (player_id, years_active)
    # IDs sourced from hltv.org/player/{id}/{handle}
    # Lines marked # VERIFY: ID is a best-guess — confirm before running.
    # Lines marked # NEED ID: no ID known; player will be skipped until filled in.
    #
    # ── 2021–2022 top20 core ──────────────────────────────────────────────────
    "s1mple":    (7998,  [2021, 2022, 2023]),
    "zywoo":     (11893, [2021, 2022, 2023, 2024, 2025]),
    "sh1ro":     (16920, [2021, 2022, 2023, 2024, 2025]),
    "ax1le":     (16555, [2021, 2022, 2023]),
    "niko":      (3741,  [2021, 2022, 2023, 2024, 2025]),
    "broky":     (18053, [2021, 2022, 2023, 2024]),
    "m0nesy":    (19230, [2022, 2023, 2024, 2025]),
    "ropz":      (11816, [2021, 2022, 2023, 2024, 2025]),
    "kscerato":  (15631, [2021, 2022, 2023, 2024, 2025]),
    "stavn":     (10994, [2021, 2022, 2023, 2024]),
    "twistzz":   (10394, [2021, 2022, 2023, 2024, 2025]),
    "blamef":    (15165, [2021, 2022, 2023]),
    "rain":      (8183,  [2021, 2022, 2023]),
    "hunter":    (3972,  [2021, 2022, 2023]),
    "yekindar":  (13915, [2021, 2022, 2025]),
    "b1t":       (18987, [2021, 2022, 2023, 2024, 2025]),
    "frozen":    (9960,  [2021, 2022, 2023, 2024, 2025]),
    "spinx":     (18221, [2021, 2022, 2023, 2024, 2025]),
    "yuurih":    (12553, [2022, 2024, 2025]),
    "jame":      (13776, [2021, 2022, 2023]),
    "electronic":(8918,  [2021, 2022, 2023]),
    "hobbit":    (8528,  [2021, 2022]),
    "elige":     (8738,  [2021, 2022, 2023, 2024, 2025]),
    "device":    (7592,  [2021, 2023]),
    # ── 2021 next20 (new entries) ─────────────────────────────────────────────
    "roej":      (14419, [2021, 2022]),
    "el1an":     (13281, [2021]),
    "h4rn":      (20097, [2021]),
    "mir":       (8789, [2021]),
    "dycha":     (16080, [2021, 2022]),
    "nafany":    (16921,  [2021]),
    "hampus":    (9766,  [2021]),
    "k0nfig":    (9078,  [2021, 2022]),
    "tabsen":    (5794,  [2021, 2022]),
    "qikert":    (13239, [2021]),
    "perfecto":  (16947, [2021]),
    # ── 2021–2022 next20 shared ───────────────────────────────────────────────
    "degster":   (17306, [2021, 2022]),
    "sunpayus":  (19164, [2021, 2022, 2023, 2024]),
    "nicoodoz":  (13602, [2021, 2022]),
    "jabbi":     (17956, [2021, 2023, 2024]),
    "rez":       (9278,  [2021, 2022, 2025]),
    "fl1t":      (12732, [2021, 2022, 2023, 2025]),
    # ── 2022 top20/next20 ─────────────────────────────────────────────────────
    "patsi":     (19673, [2022]),
    "fame":      (20101, [2022, 2025]),
    "naf":       (8520,  [2021, 2022, 2023, 2024]),
    "flamez":    (16693, [2022, 2024, 2025]),
    "teses":     (12018, [2022, 2024]),
    "cadian":    (7964,  [2022, 2023]),
    "magisk":    (9032,  [2022, 2023]),
    "brollan":   (13666, [2022, 2024]),
    # ── 2023 top20/next20 ─────────────────────────────────────────────────────
    "nertz":     (9436,  [2023, 2024]),
    "xantares":  (7938,  [2023, 2024, 2025]),
    "sdy":       (12731, [2023]),
    "jkaem":     (8248,  [2023]),
    "xertion":   (20312, [2023, 2024, 2025]),
    "torzsi":    (18072, [2023, 2024, 2025]),
    "krimbo":    (19899, [2023, 2024]),
    "im":        (14759, [2023, 2024, 2025]),
    "mezii":     (18462, [2023, 2025]),
    "headtr1ck": (19592, [2023]),
    "woro2k":    (16885, [2023]),
    "nawwk":     (13670, [2023]),
    "demqq":     (19733, [2023]),
    # ── 2024 top20/next20 ─────────────────────────────────────────────────────
    "donk":      (21167, [2024, 2025]),
    "jl":        (19206, [2024]),
    "w0nderful": (20127, [2024, 2025]),
    "malbsmd":   (11617, [2024]),
    "jimpphat":  (18850, [2024]),
    "biguzera":  (18141, [2024]),
    "senzu":     (20903, [2024, 2025]),
    "hallzerk":  (12840, [2024]),
    "zont1x":    (20423, [2024, 2025]),
    "techno":    (20275, [2024]),
    "jks":       (4679,  [2024]),
    "jdc":       (14929, [2024]),
    "staehr":    (20304, [2024, 2025]),
    "decenty":   (20183, [2024]),
    # ── 2025 top20/next20 ─────────────────────────────────────────────────────
    "molodoy":   (24144, [2025]),
    "kyousuke":  (24177, [2025]),
    "heavygod":  (20447, [2025]),
    "tn1r":      (19808, [2025]),
    "latto":     (19045, [2025]),
    "pr":        (22279, [2025]),
    "matys":     (21062, [2025]),
    "wicadia":   (21243, [2025]),
    "insani":    (21037, [2025]),
    "nqz":       (19694, [2025]),
    "mzinho":    (21001, [2025]),
}

PLAYERS_BY_YEAR = {
    2021: {
        "top20":  ["s1mple","zywoo","niko","sh1ro","ax1le","hobbit","electronic",
                   "yekindar","b1t","jame","device","hunter","blamef","naf",
                   "kscerato","stavn","twistzz","ropz","elige","broky"],
        "next20": ["roej","el1an","degster","nicoodoz","h4rn","spinx","mir","dycha",
                   "jabbi","sunpayus","nafany","hampus","k0nfig","fl1t","tabsen",
                   "rez","rain","qikert","frozen","perfecto"],
    },
    2022: {
        "top20":  ["s1mple","zywoo","sh1ro","ax1le","niko","broky","m0nesy","ropz",
                   "kscerato","stavn","twistzz","blamef","rain","hunter","yekindar",
                   "b1t","frozen","spinx","yuurih","jame"],
        "next20": ["degster","sunpayus","patsi","fame","naf","elige","nicoodoz",
                   "electronic","hobbit","rez",
                   "k0nfig","roej","fl1t","flamez","dycha","teses","cadian",
                   "tabsen","magisk","brollan"],
    },
    2023: {
        "top20":  ["zywoo","niko","ropz","m0nesy","spinx","sunpayus","s1mple","sh1ro",
                   "stavn","broky","device","frozen","hunter","nertz","jabbi",
                   "blamef","magisk","cadian","kscerato","twistzz"],
        "next20": ["xantares","jame","sdy","fl1t","ax1le","jkaem","elige",
                   "xertion","torzsi","electronic",
                   "naf","krimbo","im","headtr1ck","mezii","b1t","woro2k",
                   "nawwk","rain","demqq"],
    },
    2024: {
        "top20":  ["donk","m0nesy","zywoo","niko","jl","sh1ro","flamez","broky",
                   "b1t","frozen","w0nderful","malbsmd","spinx","xertion","xantares",
                   "im","jimpphat","ropz","elige","torzsi"],
        "next20": ["kscerato","twistzz","biguzera","naf","nertz","krimbo","senzu",
                   "brollan","jabbi","hallzerk",
                   "zont1x","stavn","sunpayus","techno","teses","jks","jdc",
                   "yuurih","staehr","decenty"],
    },
    2025: {
        "top20":  ["zywoo","donk","ropz","m0nesy","sh1ro","molodoy","flamez","frozen",
                   "kscerato","spinx","twistzz","mezii","senzu","xantares","yekindar",
                   "xertion","torzsi","niko","im","b1t"],
        "next20": ["kyousuke","heavygod","tn1r","latto","pr","matys","rez",
                   "wicadia","elige","w0nderful",
                   "zont1x","yuurih","insani","staehr","nqz","fl1t","fame","mzinho"],
    },
}

def _s(t):
    return re.sub(r"[^a-z0-9]", "", t.lower())

def get_tier(handle, year):
    slug = _s(handle)
    for tier_name, handles in PLAYERS_BY_YEAR.get(year, {}).items():
        for h in handles:
            if _s(h) == slug:
                return tier_name
    return None

# ── Event list ────────────────────────────────────────────────────────────────

EVENTS = [
    # 2021 — CS:GO / Rating 2.0  (IDs verified from HLTV event URLs)
    {"id": 5469, "name": "IEM Cologne 2021",                 "year": 2021, "era": "csgo", "start": "2021-07-06", "end": "2021-07-18"},
    {"id": 4866, "name": "PGL Major Stockholm 2021",          "year": 2021, "era": "csgo", "start": "2021-10-26", "end": "2021-11-07"},
    {"id": 5607, "name": "BLAST Premier Fall Final 2021",     "year": 2021, "era": "csgo", "start": "2021-11-24", "end": "2021-11-28"},
    {"id": 5730, "name": "IEM Winter 2021",                   "year": 2021, "era": "csgo", "start": "2021-12-02", "end": "2021-12-12"},
    {"id": 5608, "name": "BLAST Premier World Final 2021",    "year": 2021, "era": "csgo", "start": "2021-12-14", "end": "2021-12-19"},
    # 2022 — CS:GO / Rating 2.0
    {"id": 6136, "name": "IEM Katowice 2022",                "year": 2022, "era": "csgo", "start": "2022-02-15", "end": "2022-02-27"},
    {"id": 6137, "name": "ESL Pro League S15",               "year": 2022, "era": "csgo", "start": "2022-03-09", "end": "2022-04-10"},
    {"id": 6138, "name": "IEM Dallas 2022",                  "year": 2022, "era": "csgo", "start": "2022-05-30", "end": "2022-06-05"},
    {"id": 6140, "name": "IEM Cologne 2022",                 "year": 2022, "era": "csgo", "start": "2022-07-05", "end": "2022-07-17"},
    {"id": 6141, "name": "ESL Pro League S16",               "year": 2022, "era": "csgo", "start": "2022-08-31", "end": "2022-10-02"},
    {"id": 6345, "name": "BLAST Premier Spring Finals 2022", "year": 2022, "era": "csgo", "start": "2022-06-15", "end": "2022-06-19"},
    {"id": 6346, "name": "BLAST Premier Fall Groups 2022",   "year": 2022, "era": "csgo", "start": "2022-08-19", "end": "2022-08-28"},
    {"id": 6348, "name": "BLAST Premier Fall Final 2022",    "year": 2022, "era": "csgo", "start": "2022-11-23", "end": "2022-11-27"},
    {"id": 6349, "name": "BLAST Premier World Final 2022",   "year": 2022, "era": "csgo", "start": "2022-12-14", "end": "2022-12-18"},
    {"id": 6372, "name": "PGL Major Antwerp 2022",           "year": 2022, "era": "csgo", "start": "2022-05-09", "end": "2022-05-22"},
    {"id": 6510, "name": "Roobet Cup 2022",                  "year": 2022, "era": "csgo", "start": "2022-06-22", "end": "2022-06-30"},
    {"id": 6586, "name": "IEM Rio Major 2022",               "year": 2022, "era": "csgo", "start": "2022-10-31", "end": "2022-11-13"},
    # 2023 — CS:GO / Rating 2.0
    {"id": 6793, "name": "BLAST.tv Paris Major 2023",        "year": 2023, "era": "csgo", "start": "2023-05-08", "end": "2023-05-21"},
    {"id": 6809, "name": "IEM Katowice 2023",                "year": 2023, "era": "csgo", "start": "2023-02-01", "end": "2023-02-12"},
    {"id": 6811, "name": "IEM Cologne 2023",                 "year": 2023, "era": "csgo", "start": "2023-07-26", "end": "2023-08-06"},
    {"id": 6861, "name": "IEM Dallas 2023",                  "year": 2023, "era": "csgo", "start": "2023-05-29", "end": "2023-06-04"},
    {"id": 6862, "name": "ESL Pro League S17",               "year": 2023, "era": "csgo", "start": "2023-02-22", "end": "2023-03-26"},
    {"id": 6863, "name": "ESL Pro League S18",               "year": 2023, "era": "csgo", "start": "2023-08-30", "end": "2023-10-01"},
    {"id": 6864, "name": "IEM Rio 2023",                     "year": 2023, "era": "csgo", "start": "2023-04-17", "end": "2023-04-23"},
    {"id": 6970, "name": "BLAST Spring Groups 2023",         "year": 2023, "era": "csgo", "start": "2023-01-19", "end": "2023-01-29"},
    {"id": 6972, "name": "BLAST Spring Final 2023",          "year": 2023, "era": "csgo", "start": "2023-06-07", "end": "2023-06-11"},
    {"id": 6973, "name": "BLAST Fall Groups 2023",           "year": 2023, "era": "csgo", "start": "2023-07-13", "end": "2023-07-23"},
    {"id": 7128, "name": "Gamers8 2023",                     "year": 2023, "era": "csgo", "start": "2023-08-16", "end": "2023-08-20"},
    # 2023 — CS2 / Rating 3.0
    {"id": 6865, "name": "IEM Sydney 2023",                  "year": 2023, "era": "cs2", "start": "2023-10-16", "end": "2023-10-22"},
    {"id": 6975, "name": "BLAST Fall Final 2023",            "year": 2023, "era": "cs2", "start": "2023-11-22", "end": "2023-11-26"},
    {"id": 6976, "name": "BLAST World Final 2023",           "year": 2023, "era": "cs2", "start": "2023-12-13", "end": "2023-12-17"},
    {"id": 7225, "name": "Roobet Cup 2023",                  "year": 2023, "era": "cs2", "start": "2023-10-25", "end": "2023-11-02"},
    {"id": 7289, "name": "Thunderpick WC 2023",              "year": 2023, "era": "cs2", "start": "2023-10-27", "end": "2023-11-05"},
    {"id": 7365, "name": "CS Asia Championships 2023",       "year": 2023, "era": "cs2", "start": "2023-11-08", "end": "2023-11-12"},
    # 2024 — CS2 / Rating 3.0
    {"id": 7148, "name": "PGL Major Copenhagen 2024",        "year": 2024, "era": "cs2", "start": "2024-03-17", "end": "2024-03-31"},
    {"id": 7435, "name": "IEM Katowice 2024",                "year": 2024, "era": "cs2", "start": "2024-01-31", "end": "2024-02-11"},
    {"id": 7436, "name": "IEM Cologne 2024",                 "year": 2024, "era": "cs2", "start": "2024-08-07", "end": "2024-08-18"},
    {"id": 7437, "name": "IEM Chengdu 2024",                 "year": 2024, "era": "cs2", "start": "2024-04-08", "end": "2024-04-14"},
    {"id": 7438, "name": "IEM Dallas 2024",                  "year": 2024, "era": "cs2", "start": "2024-05-27", "end": "2024-06-02"},
    {"id": 7439, "name": "IEM Rio 2024",                     "year": 2024, "era": "cs2", "start": "2024-10-07", "end": "2024-10-13"},
    {"id": 7440, "name": "ESL Pro League S19",               "year": 2024, "era": "cs2", "start": "2024-04-23", "end": "2024-05-12"},
    {"id": 7441, "name": "ESL Pro League S20",               "year": 2024, "era": "cs2", "start": "2024-09-03", "end": "2024-09-22"},
    {"id": 7475, "name": "YaLLa Compass 2024",               "year": 2024, "era": "cs2", "start": "2024-06-05", "end": "2024-06-09"},
    {"id": 7485, "name": "BLAST Spring Final 2024",          "year": 2024, "era": "cs2", "start": "2024-06-12", "end": "2024-06-16"},
    {"id": 7524, "name": "PW Shanghai Major 2024",           "year": 2024, "era": "cs2", "start": "2024-11-30", "end": "2024-12-15"},
    {"id": 7552, "name": "BLAST Spring Groups 2024",         "year": 2024, "era": "cs2", "start": "2024-01-22", "end": "2024-01-28"},
    {"id": 7554, "name": "BLAST Fall Groups 2024",           "year": 2024, "era": "cs2", "start": "2024-07-29", "end": "2024-08-04"},
    {"id": 7556, "name": "BLAST Fall Final 2024",            "year": 2024, "era": "cs2", "start": "2024-09-25", "end": "2024-09-29"},
    {"id": 7557, "name": "BLAST World Final 2024",           "year": 2024, "era": "cs2", "start": "2024-10-30", "end": "2024-11-03"},
    {"id": 7732, "name": "Esports World Cup 2024",           "year": 2024, "era": "cs2", "start": "2024-07-17", "end": "2024-07-21"},
    {"id": 7755, "name": "BetBoom Dacha Belgrade 2024 #1",   "year": 2024, "era": "cs2", "start": "2024-05-14", "end": "2024-05-19"},
    {"id": 7993, "name": "BetBoom Dacha Belgrade 2024 #2",   "year": 2024, "era": "cs2", "start": "2024-08-24", "end": "2024-09-01"},
    # 2025 — CS2 / Rating 3.0
    {"id": 7902, "name": "BLAST.tv Austin Major 2025",       "year": 2025, "era": "cs2", "start": "2025-06-03", "end": "2025-06-22"},
    {"id": 7903, "name": "BLAST Bounty Spring 2025",         "year": 2025, "era": "cs2", "start": "2025-01-23", "end": "2025-01-26"},
    {"id": 7905, "name": "BLAST Rivals Spring 2025",         "year": 2025, "era": "cs2", "start": "2025-04-30", "end": "2025-05-04"},
    {"id": 7906, "name": "BLAST Bounty Fall 2025",           "year": 2025, "era": "cs2", "start": "2025-08-14", "end": "2025-08-17"},
    {"id": 7907, "name": "BLAST Open Fall 2025",             "year": 2025, "era": "cs2", "start": "2025-09-05", "end": "2025-09-07"},
    {"id": 7908, "name": "BLAST Rivals Fall 2025",           "year": 2025, "era": "cs2", "start": "2025-11-12", "end": "2025-11-16"},
    {"id": 7912, "name": "BLAST Open Spring 2025",           "year": 2025, "era": "cs2", "start": "2025-03-19", "end": "2025-03-30"},
    {"id": 8034, "name": "IEM Katowice 2025",                "year": 2025, "era": "cs2", "start": "2025-01-29", "end": "2025-02-09"},
    {"id": 8036, "name": "IEM Melbourne 2025",               "year": 2025, "era": "cs2", "start": "2025-04-21", "end": "2025-04-27"},
    {"id": 8037, "name": "IEM Dallas 2025",                  "year": 2025, "era": "cs2", "start": "2025-05-19", "end": "2025-05-25"},
    {"id": 8038, "name": "IEM Cologne 2025",                 "year": 2025, "era": "cs2", "start": "2025-07-23", "end": "2025-08-03"},
    {"id": 8039, "name": "Esports World Cup 2025",           "year": 2025, "era": "cs2", "start": "2025-08-20", "end": "2025-08-24"},
    {"id": 8040, "name": "ESL Pro League S22",               "year": 2025, "era": "cs2", "start": "2025-09-28", "end": "2025-10-12"},
    {"id": 8041, "name": "IEM Chengdu 2025",                 "year": 2025, "era": "cs2", "start": "2025-11-03", "end": "2025-11-09"},
    {"id": 8042, "name": "StarLadder Budapest Major 2025",   "year": 2025, "era": "cs2", "start": "2025-11-24", "end": "2025-12-14"},
    {"id": 8043, "name": "PGL Cluj-Napoca 2025",             "year": 2025, "era": "cs2", "start": "2025-02-14", "end": "2025-02-23"},
    {"id": 8044, "name": "PGL Bucharest 2025",               "year": 2025, "era": "cs2", "start": "2025-04-06", "end": "2025-04-13"},
    {"id": 8045, "name": "PGL Astana 2025",                  "year": 2025, "era": "cs2", "start": "2025-05-10", "end": "2025-05-18"},
    {"id": 8064, "name": "FISSURE Playground 2",             "year": 2025, "era": "cs2", "start": "2025-09-12", "end": "2025-09-21"},
    {"id": 8292, "name": "ESL Pro League S21",               "year": 2025, "era": "cs2", "start": "2025-03-01", "end": "2025-03-16"},
]

# ── Event flags ───────────────────────────────────────────────────────────────
# is_major    : Valve-partnered Major championship
# is_prestige : IEM Cologne or IEM Katowice (historically highest-prestige non-Major LANs)

_MAJOR_IDS = {
    4866,   # PGL Major Stockholm 2021
    6372,   # PGL Major Antwerp 2022
    6586,   # IEM Rio Major 2022
    6793,   # BLAST.tv Paris Major 2023
    7148,   # PGL Major Copenhagen 2024
    7524,   # PW Shanghai Major 2024
    7902,   # BLAST.tv Austin Major 2025
    8042,   # StarLadder Budapest Major 2025
}

_PRESTIGE_IDS = {
    5469,   # IEM Cologne 2021
    6136,   # IEM Katowice 2022
    6140,   # IEM Cologne 2022
    6809,   # IEM Katowice 2023
    6811,   # IEM Cologne 2023
    7435,   # IEM Katowice 2024
    7436,   # IEM Cologne 2024
    8034,   # IEM Katowice 2025
    8038,   # IEM Cologne 2025
}

for _ev in EVENTS:
    _ev["is_major"]    = _ev["id"] in _MAJOR_IDS
    _ev["is_prestige"] = _ev["id"] in _PRESTIGE_IDS

# ── HTTP layer ────────────────────────────────────────────────────────────────

_BROWSER = None

def _build_session():
    if cloudscraper is not None:
        sess = cloudscraper.create_scraper(
            browser={"browser": "chrome", "platform": "windows", "desktop": True}
        )
    else:
        sess = requests.Session()
    sess.headers.update({
        "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                       "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"),
        "Accept":          "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
        "Referer":         "https://www.hltv.org/stats",
        "DNT":             "1",
    })
    cookie = os.getenv("HLTV_COOKIE", "").strip()
    if cookie:
        sess.headers["Cookie"] = cookie
    return sess

SESSION = _build_session()

def _fresh_opts():
    opts = uc.ChromeOptions()
    if HEADLESS_BROWSER:
        opts.add_argument("--headless=new")
    opts.add_argument("--disable-gpu")
    opts.add_argument("--no-sandbox")
    opts.add_argument("--window-size=1920,1080")
    return opts

def _create_uc_driver():
    """Create UC driver with automatic browser-version retry (fresh options each time)."""
    if uc is None:
        return None
    forced = os.getenv("UC_CHROME_MAJOR", "").strip()
    kwargs = {"options": _fresh_opts(), "use_subprocess": False}
    if forced.isdigit():
        kwargs["version_main"] = int(forced)
    try:
        return uc.Chrome(**kwargs)
    except Exception as e:
        m = re.search(r"Current browser version is (\d+)\.", str(e))
        if m:
            ver = int(m.group(1))
            print(f"  [browser] retrying with version_main={ver}", flush=True)
            return uc.Chrome(options=_fresh_opts(), use_subprocess=False, version_main=ver)
        raise

def _quit_browser():
    global _BROWSER
    try:
        if _BROWSER:
            _BROWSER.quit()
    except OSError:
        pass
    except Exception:
        pass

def _get_browser():
    global _BROWSER
    if _BROWSER is not None:
        return _BROWSER
    if uc is None:
        return None
    try:
        _BROWSER = _create_uc_driver()
        atexit.register(_quit_browser)
    except Exception as e:
        print(f"  [browser] init failed: {e}", flush=True)
    return _BROWSER

_CLOUDFLARE_CLEARED = False  # pause only once per session

def _is_cloudflare_page(html):
    return "Just a moment" in html or "cf-browser-verification" in html or "cf_chl" in html

def _is_valid_stats_page(html):
    return "stats-section" in html or "player-summary" in html or "summaryStatBreakdownDataValue" in html

def _fetch_browser(url):
    global _CLOUDFLARE_CLEARED
    drv = _get_browser()
    if not drv:
        return None
    try:
        drv.get(url)
        time.sleep(1.5)
        html = drv.page_source or ""

        # If Cloudflare challenge is shown, ask user to solve it once.
        if _is_cloudflare_page(html) or not _is_valid_stats_page(html):
            if not _CLOUDFLARE_CLEARED:
                input("\n  [browser] Solve Cloudflare in the Chrome window, then press Enter here...")
                _CLOUDFLARE_CLEARED = True
                time.sleep(2)
                html = drv.page_source or ""
            else:
                # Already cleared before — just wait a bit longer and retry.
                time.sleep(5)
                html = drv.page_source or ""

        if not _is_valid_stats_page(html):
            return None
        return SimpleNamespace(text=html, url=url)
    except Exception as e:
        print(f"  [browser] fetch error: {e}", flush=True)
        return None

def delay(lo=1.5, hi=3.5):
    t = random.uniform(lo, hi)
    time.sleep(t)

def get_page(url, retries=4):
    if USE_BROWSER_PRIMARY:
        br = _fetch_browser(url)
        if br is not None:
            return br
    for attempt in range(retries):
        try:
            r = SESSION.get(url, timeout=25)
            if r.status_code == 200:
                return r
            if r.status_code == 429:
                wait = 60 + attempt * 30
                print(f"\n    [429] sleeping {wait}s...", flush=True)
                time.sleep(wait)
                continue
            if r.status_code == 403:
                print(f"\n    [403] {url}", flush=True)
                if USE_BROWSER_FALLBACK:
                    br = _fetch_browser(url)
                    if br:
                        return br
                time.sleep(10 + attempt * 5)
                continue
            print(f"\n    [HTTP {r.status_code}]", flush=True)
            time.sleep(8)
        except Exception as e:
            print(f"\n    [ERR {attempt+1}] {e}", flush=True)
            time.sleep(8 * (attempt + 1))
    return None

# ── Parser ────────────────────────────────────────────────────────────────────

def _txt(el):
    return el.get_text(strip=True) if el else ""

def _num(s):
    """Strip %, s, m, commas; return float or None."""
    s = re.sub(r"[%smc ,]", "", str(s)).strip()
    # Handle "1m 16s" → convert to seconds (for time values)
    m = re.match(r"^(\d+)m(\d+)$", s)  # already stripped of spaces/units
    if m:
        return int(m.group(1)) * 60 + int(m.group(2))
    try:
        return float(s)
    except ValueError:
        return None

def parse_player_event_page(html, handle, player_id, event_meta, year):
    """
    Parse https://www.hltv.org/stats/players/{id}/{handle}?event={event_id}
    Returns a dict of stats or None if the player didn't participate.
    """
    soup = BeautifulSoup(html, "lxml")

    # ── Check participation ──────────────────────────────────────────────────
    # "8 maps" badge appears in the right side of the summary box
    maps_played = 0
    map_count_el = soup.select_one(".player-summary-stat-box-right-map-count")
    if map_count_el:
        m = re.search(r"(\d+)", _txt(map_count_el))
        if m:
            maps_played = int(m.group(1))

    # Fallback: "Maps played" row in the statistics table
    if maps_played == 0:
        for row in soup.select(".stats-row"):
            cells = row.find_all(recursive=False)
            if len(cells) >= 2 and "maps played" in _txt(cells[0]).lower():
                maps_played = int(_txt(cells[1])) if _txt(cells[1]).isdigit() else 0
                break

    if maps_played < MIN_MAPS:
        return None

    # ── Team & country ────────────────────────────────────────────────────────
    # Team: logo img alt inside the team-logo-wrapper anchor
    team_logo_img = soup.select_one(".player-summary-stat-box-left-team-logo-wrapper img")
    team_name = team_logo_img.get("alt", "").strip() if team_logo_img else None

    # Country: flag img inside the left-flag div
    flag_img = soup.select_one(".player-summary-stat-box-left-flag img")
    country  = ((flag_img.get("title") or flag_img.get("alt", "")).strip()
                if flag_img else None)

    row = {
        # ── Identifiers ──────────────────────────────────────────────────────
        "player_id":   player_id,
        "handle":      handle,
        "team":        team_name,
        "country":     country,
        "event_id":    event_meta["id"],
        "event_name":  event_meta["name"],
        "year":        year,
        "era":         event_meta["era"],
        "is_major":    event_meta["is_major"],
        "is_prestige": event_meta["is_prestige"],
        "tier":        get_tier(handle, year),
        "maps_played": maps_played,
        "url":         f"https://www.hltv.org/stats/players/{player_id}/{handle}?event={event_meta['id']}",
    }

    # ── Summary stat box (top section) ───────────────────────────────────────
    box = soup.select_one(".player-summary-stat-box-right")
    if box:
        # Overall rating displayed in the half-circle widget
        rating_el = soup.select_one(".player-summary-stat-box-rating-data-text")
        if rating_el:
            row["rating"] = _num(_txt(rating_el))

        # T-rating / CT-rating
        t_rating_el  = soup.select_one(".t-rating .player-summary-stat-box-side-rating-background-wrapper")
        ct_rating_el = soup.select_one(".ct-rating .player-summary-stat-box-side-rating-background-wrapper")
        if t_rating_el:
            row["t_rating"]  = _num(t_rating_el.get_text(separator=" ", strip=True).split()[0])
        if ct_rating_el:
            row["ct_rating"] = _num(ct_rating_el.get_text(separator=" ", strip=True).split()[0])

        # The six bottom stats: Swing, DPR, KAST, Multi-kill, ADR, KPR
        # Each is a .player-summary-stat-box-data-wrapper with label and value.
        # Note: Round Swing's value div lacks the traditionalData class, so fall
        # back to the bare .player-summary-stat-box-data selector when needed.
        for wrapper in box.select(".player-summary-stat-box-data-wrapper"):
            label_el = wrapper.select_one(".player-summary-stat-box-data-text")
            value_el = wrapper.select_one(".player-summary-stat-box-data.traditionalData")
            if not value_el:
                value_el = wrapper.select_one(".player-summary-stat-box-data")
            if not label_el or not value_el:
                continue
            # Strip child spans before reading text (Swing has a trailing % span).
            for span in value_el.find_all("span"):
                span.decompose()
            label = _txt(label_el).lower().strip()
            val   = _num(value_el.get_text(strip=True))
            if "round swing" in label or "swing" in label:
                row["swing_pct"] = val
            elif "dpr" in label or "deaths per round" in label:
                row["dpr"] = val
            elif "kast" in label:
                row["kast_pct"] = val
            elif "multi-kill" in label:
                row["multikill_pct"] = val
            elif "adr" in label or "damage per round" in label:
                row["adr"] = val
            elif "kpr" in label or "kills per round" in label:
                row["kpr"] = val

        # Eco-adjusted MK rating (hidden behind toggle, but in DOM)
        mk_rating_el = soup.select_one(
            ".player-summary-stat-box-data-wrapper .player-summary-stat-box-data.ecoAdjustedData"
        )
        if mk_rating_el:
            prev_label = ""
            for wrapper in box.select(".player-summary-stat-box-data-wrapper"):
                trad  = wrapper.select_one(".player-summary-stat-box-data-text.traditionalData")
                eco_d = wrapper.select_one(".player-summary-stat-box-data-text.ecoAdjustedData")
                if eco_d and "mk rating" in _txt(eco_d).lower():
                    eco_val = wrapper.select_one(".player-summary-stat-box-data.ecoAdjustedData")
                    row["mk_rating"] = _num(_txt(eco_val)) if eco_val else None
                    break

    # ── Statistics table (Total kills, HS%, etc.) ─────────────────────────────
    for stats_row in soup.select(".statistics .stats-row"):
        cells = stats_row.find_all(recursive=False)
        if len(cells) < 2:
            continue
        label = _txt(cells[0]).strip().lower()
        value = _txt(cells[1]).strip()
        if "total kills" in label:
            row["total_kills"]    = _num(value)
        elif "headshot" in label:
            row["hs_pct"]         = _num(value)
        elif "total deaths" in label:
            row["total_deaths"]   = _num(value)
        elif "k/d ratio" in label:
            row["kd"]             = _num(value)
        elif "damage / round" in label:
            row["adr"]            = _num(value)   # overwrite if present
        elif "grenade dmg" in label:
            row["grenade_dmg_pr"] = _num(value)
        elif "maps played" in label:
            row["maps_played"]    = int(value) if value.isdigit() else maps_played
        elif "rounds played" in label:
            row["rounds_played"]  = _num(value)
        elif "kills / round" in label:
            row["kpr"]            = _num(value)
        elif "assists / round" in label:
            row["apr"]            = _num(value)
        elif "deaths / round" in label:
            row["dpr"]            = _num(value)
        elif "saved by teammate" in label:
            row["saved_by_tm_pr"] = _num(value)
        elif "saved teammates" in label:
            row["saved_tm_pr"]    = _num(value)
        elif "impact rating" in label:
            row["impact"]         = _num(value)

    # ── Featured ratings (vs top5/10/20/30/50) ────────────────────────────────
    for rb in soup.select(".rating-breakdown"):
        desc_el = rb.select_one(".rating-description")
        val_el  = rb.select_one(".rating-value")
        maps_el = rb.select_one(".rating-maps")
        if not desc_el or not val_el:
            continue
        desc = _txt(desc_el).lower()
        val  = _num(_txt(val_el))
        maps_txt = _txt(maps_el) if maps_el else ""
        maps_m   = re.search(r"(\d+)", maps_txt)
        maps_n   = int(maps_m.group(1)) if maps_m else None
        if "top 5"  in desc: row["rating_vs_top5"]  = val; row["maps_vs_top5"]  = maps_n
        elif "top 10" in desc: row["rating_vs_top10"] = val; row["maps_vs_top10"] = maps_n
        elif "top 20" in desc: row["rating_vs_top20"] = val; row["maps_vs_top20"] = maps_n
        elif "top 30" in desc: row["rating_vs_top30"] = val; row["maps_vs_top30"] = maps_n
        elif "top 50" in desc: row["rating_vs_top50"] = val; row["maps_vs_top50"] = maps_n

    # ── Role stats (all sections, both sides combined) ────────────────────────
    # Each section has .role-stats-row.stats-side-combined rows.
    # We also grab the section score (e.g. Firepower 94/100) and the
    # "Rating 2.0 / Rating 3.0" stat that lives inside the Firepower section.

    def _section_score(section_class):
        """Return the /100 composite score for a role section, or None."""
        section = soup.select_one(f".role-stats-section.{section_class}")
        if not section:
            return None
        # Score is in the first (combined) title wrapper
        score_el = section.select_one(
            ".role-stats-section-title-wrapper.stats-side-combined "
            ".row-stats-section-score"
        )
        if score_el:
            m = re.search(r"(\d+)", _txt(score_el))
            if m:
                return int(m.group(1))
        return None

    def _extract_role_section(section_class):
        """
        Return {stat_label_lowercase: numeric_value} for all combined-side
        stat rows in a role section.  Handles "1m 23s" time strings.
        """
        out = {}
        section = soup.select_one(f".role-stats-section.{section_class}")
        if not section:
            return out
        for stat_row in section.select(".role-stats-row.stats-side-combined"):
            title_el = stat_row.select_one(".role-stats-title")
            data_el  = stat_row.select_one(".role-stats-data")
            if not (title_el and data_el):
                continue
            label = _txt(title_el).strip().lower()
            raw   = _txt(data_el).strip()
            # Convert "1m 23s" → seconds
            tm = re.match(r"^(\d+)m\s*(\d+)s$", raw)
            if tm:
                val = int(tm.group(1)) * 60 + int(tm.group(2))
            else:
                val = _num(raw)
            out[label] = val
        return out

    # ── Section scores (composite /100 ratings) ───────────────────────────────
    row["score_firepower"]  = _section_score("role-firepower")
    row["score_entrying"]   = _section_score("role-entrying")
    row["score_trading"]    = _section_score("role-trading")
    row["score_opening"]    = _section_score("role-opening")
    row["score_clutching"]  = _section_score("role-clutching")
    row["score_sniping"]    = _section_score("role-sniping")
    row["score_utility"]    = _section_score("role-utility")

    # ── Firepower ─────────────────────────────────────────────────────────────
    # Stats: Kills per round | Rounds with a kill | Kills per round win |
    #        Rating 2.0/3.0 | Damage per round | Rounds with a multi-kill |
    #        Damage per round win | Pistol round rating
    fp = _extract_role_section("role-firepower")
    row["kpr"]              = fp.get("kills per round",            row.get("kpr"))
    row["rwk_pct"]          = fp.get("rounds with a kill")          # % rounds w/ ≥1 kill
    row["kills_per_rw"]     = fp.get("kills per round win")
    # Rating appears inside Firepower as "rating 2.0" or "rating 3.0"
    row["rating"]           = (fp.get("rating 2.0")
                                or fp.get("rating 3.0")
                                or row.get("rating"))
    row["adr"]              = fp.get("damage per round",            row.get("adr"))
    row["multikill_pct"]    = fp.get("rounds with a multi-kill",    row.get("multikill_pct"))
    row["dmg_per_rw"]       = fp.get("damage per round win")
    row["pistol_rating"]    = fp.get("pistol round rating")

    # ── Entrying ──────────────────────────────────────────────────────────────
    # Stats: Saved by teammate per round | Traded deaths per round |
    #        Traded deaths percentage | Opening deaths traded percentage |
    #        Assists per round | Support rounds
    en = _extract_role_section("role-entrying")
    row["saved_by_tm_pr"]    = en.get("saved by teammate per round",   row.get("saved_by_tm_pr"))
    row["traded_deaths_pr"]  = en.get("traded deaths per round")
    row["traded_deaths_pct"] = en.get("traded deaths percentage")
    row["open_traded_pct"]   = en.get("opening deaths traded percentage")
    row["apr"]               = en.get("assists per round",             row.get("apr"))
    row["support_rounds_pct"]= en.get("support rounds")

    # ── Trading ───────────────────────────────────────────────────────────────
    # Stats: Saved teammate per round | Trade kills per round |
    #        Trade kills percentage | Assisted kills percentage | Damage per kill
    tr = _extract_role_section("role-trading")
    row["saved_tm_pr"]       = tr.get("saved teammate per round",    row.get("saved_tm_pr"))
    row["trade_kills_pr"]    = tr.get("trade kills per round")
    row["trade_kills_pct"]   = tr.get("trade kills percentage")
    row["assisted_kills_pct"]= tr.get("assisted kills percentage")
    row["dmg_per_kill"]      = tr.get("damage per kill")

    # ── Opening ───────────────────────────────────────────────────────────────
    # Stats: Opening kills per round | Opening deaths per round |
    #        Opening attempts | Opening success | Win% after opening kill |
    #        Attacks per round
    op = _extract_role_section("role-opening")
    row["opening_kills_pr"]     = op.get("opening kills per round")
    row["opening_deaths_pr"]    = op.get("opening deaths per round")
    row["opening_attempts_pct"] = op.get("opening attempts")
    row["opening_success_pct"]  = op.get("opening success")
    row["win_pct_after_ok"]     = op.get("win% after opening kill")
    row["attacks_pr"]           = op.get("attacks per round")

    # ── Clutching ─────────────────────────────────────────────────────────────
    # Stats: Clutch points per round | Last alive percentage |
    #        1on1 win percentage | Time alive per round (→ seconds) |
    #        Saves per round loss
    cl = _extract_role_section("role-clutching")
    row["clutch_pts_pr"]     = cl.get("clutch points per round")
    row["last_alive_pct"]    = cl.get("last alive percentage")
    row["v1_win_pct"]        = cl.get("1on1 win percentage")
    row["time_alive_s"]      = cl.get("time alive per round")   # already in seconds via _extract
    row["saves_per_loss_pct"]= cl.get("saves per round loss")

    # ── Sniping ───────────────────────────────────────────────────────────────
    # Stats: Sniper kills per round | Sniper kills percentage |
    #        Rounds with sniper kills percentage | Sniper multi-kill rounds |
    #        Sniper opening kills per round
    sn = _extract_role_section("role-sniping")
    row["sniper_kills_pr"]      = sn.get("sniper kills per round")
    row["sniper_kills_pct"]     = sn.get("sniper kills percentage")
    row["rounds_w_sniper_pct"]  = sn.get("rounds with sniper kills percentage")
    row["sniper_mk_pr"]         = sn.get("sniper multi-kill rounds")
    row["sniper_ok_pr"]         = sn.get("sniper opening kills per round")

    # ── Utility ───────────────────────────────────────────────────────────────
    # Stats: Utility damage per round | Utility kills per 100 rounds |
    #        Flashes thrown per round | Flash assists per round |
    #        Time opponent flashed per round
    ut = _extract_role_section("role-utility")
    row["util_dmg_pr"]       = ut.get("utility damage per round")
    row["util_kills_p100"]   = ut.get("utility kills per 100 rounds")
    row["flashes_thrown_pr"] = ut.get("flashes thrown per round")
    row["flash_assists_pr"]  = ut.get("flash assists per round")
    row["opp_flashed_s_pr"]  = ut.get("time opponent flashed per round")

    return row


# ── Team Rankings ─────────────────────────────────────────────────────────────

_MONTH_NAMES = {
    1: "january", 2: "february", 3: "march", 4: "april",
    5: "may", 6: "june", 7: "july", 8: "august",
    9: "september", 10: "october", 11: "november", 12: "december",
}

def _prev_monday(d):
    """Return the Monday on or before *d*."""
    return d - timedelta(days=d.weekday())  # weekday(): Mon=0

def _next_monday(d):
    """Return the Monday on or after *d*."""
    days_ahead = (7 - d.weekday()) % 7
    return d if d.weekday() == 0 else d + timedelta(days=days_ahead)

def _ranking_url(d):
    """Build HLTV ranking URL for a Monday date."""
    return (f"https://www.hltv.org/ranking/teams/"
            f"{d.year}/{_MONTH_NAMES[d.month]}/{d.day}")

def _is_valid_ranking_page(html):
    return "ranked-team" in html and "ranking-header" in html

def _fetch_ranking_page(url):
    """Fetch a ranking page via the browser (no stats-page validation)."""
    global _CLOUDFLARE_CLEARED
    drv = _get_browser()
    if not drv:
        return None
    try:
        drv.get(url)
        time.sleep(1.5)
        html = drv.page_source or ""

        if _is_cloudflare_page(html) or not _is_valid_ranking_page(html):
            if not _CLOUDFLARE_CLEARED:
                input("\n  [browser] Solve Cloudflare in the Chrome window, then press Enter here...")
                _CLOUDFLARE_CLEARED = True
                time.sleep(2)
                html = drv.page_source or ""
            else:
                time.sleep(5)
                html = drv.page_source or ""

        if not _is_valid_ranking_page(html):
            return None
        return html
    except Exception as e:
        print(f"  [browser] ranking fetch error: {e}", flush=True)
        return None

def parse_ranking_page(html):
    """
    Parse an HLTV ranking page and return a list of
    {"rank": int, "team": str, "points": int}.
    """
    soup = BeautifulSoup(html, "lxml")
    teams = []
    for block in soup.select(".ranked-team"):
        pos_el  = block.select_one(".position")
        name_el = block.select_one(".teamLine .name")
        pts_el  = block.select_one(".points")
        if not (pos_el and name_el):
            continue
        rank_str = pos_el.get_text(strip=True).lstrip("#")
        name = name_el.get_text(strip=True)
        pts = 0
        if pts_el:
            for span in pts_el.find_all("span"):
                span.decompose()
            pts_txt = re.sub(r"[^0-9]", "", pts_el.get_text(strip=True))
            pts = int(pts_txt) if pts_txt else 0
        teams.append({"rank": int(rank_str), "team": name, "points": pts})
    return teams

def _ranking_dates_for_event(ev):
    """
    Return (pre_monday, post_monday) — the ranking Mondays to fetch
    for a given event (closest before start, closest after end).
    """
    start = date.fromisoformat(ev["start"])
    end   = date.fromisoformat(ev["end"])
    pre  = _prev_monday(start)
    post = _next_monday(end)
    return pre, post

def build_ranking_cache():
    """
    For every event in EVENTS, determine the two ranking dates (pre & post),
    collect unique dates, fetch each once, and save to RANKINGS_CACHE.
    Returns the cache dict: {"YYYY-MM-DD": [{"rank":..,"team":..,"points":..}, ...]}.
    """
    if os.path.exists(RANKINGS_CACHE):
        with open(RANKINGS_CACHE) as f:
            cache = json.load(f)
        print(f"Rankings cache loaded: {len(cache)} dates from {RANKINGS_CACHE}")
        return cache

    needed = set()
    for ev in EVENTS:
        pre, post = _ranking_dates_for_event(ev)
        needed.add(pre)
        needed.add(post)
    needed = sorted(needed)
    print(f"\nRankings: {len(needed)} unique Monday dates to fetch")

    cache = {}
    for i, d in enumerate(needed):
        key = d.isoformat()
        url = _ranking_url(d)
        print(f"  [{i+1}/{len(needed)}] {url}  ", end="", flush=True)
        delay()
        html = _fetch_ranking_page(url)
        if html is None:
            print("FETCH_FAIL", flush=True)
            continue
        teams = parse_ranking_page(html)
        if teams:
            cache[key] = teams
            print(f"OK ({len(teams)} teams)", flush=True)
        else:
            print("NO_TEAMS", flush=True)

        if (i + 1) % 5 == 0:
            with open(RANKINGS_CACHE, "w") as f:
                json.dump(cache, f, indent=1)
            print(f"  [checkpoint] {len(cache)} dates saved", flush=True)

    with open(RANKINGS_CACHE, "w") as f:
        json.dump(cache, f, indent=1)
    print(f"Rankings cache complete: {len(cache)} dates → {RANKINGS_CACHE}\n")
    return cache

def get_event_rankings(ev, cache):
    """
    Return {"pre": [...], "post": [...]} ranking lists for an event,
    or None entries if the ranking date is missing from the cache.
    """
    pre, post = _ranking_dates_for_event(ev)
    return {
        "pre":  cache.get(pre.isoformat()),
        "post": cache.get(post.isoformat()),
    }


# ── Main ──────────────────────────────────────────────────────────────────────

def main():
    active_events = list(EVENTS)

    # ── Team rankings (separate from player scraping) ─────────────────────────
    ranking_cache = build_ranking_cache()

    # Load checkpoint
    ckpt = {}
    if os.path.exists(CKPT):
        with open(CKPT) as f:
            ckpt = json.load(f)
    done_pairs = set(tuple(p) for p in ckpt.get("done_pairs", []))  # {(handle, event_id)}

    all_rows = []
    if os.path.exists(OUT_CSV):
        all_rows = pd.read_csv(OUT_CSV).to_dict("records")
        print(f"Resume: {len(all_rows)} rows from {OUT_CSV}")

    # Build work queue: (handle, player_id, year, event) for each year
    # A player is in-scope for an event if that event's year is in their active years.
    work = []
    for year, tiers in PLAYERS_BY_YEAR.items():
        year_handles = set(h for handles in tiers.values() for h in handles)
        for ev in active_events:
            if ev["year"] != year:
                continue
            for handle in year_handles:
                if handle not in PLAYER_REGISTRY:
                    continue
                player_id, active_years = PLAYER_REGISTRY[handle]
                if player_id == 0:
                    continue  # placeholder ID — fill in PLAYER_REGISTRY before running
                if year not in active_years:
                    continue
                if (handle, ev["id"]) in done_pairs:
                    continue
                work.append((handle, player_id, year, ev))

    total = len(work) + len(done_pairs)
    print(f"\nWork queue: {len(work)} pairs to scrape, {len(done_pairs)} already done")
    print(f"Events: {len(active_events)} active\n")

    for i, (handle, player_id, year, ev) in enumerate(work):
        url = (f"https://www.hltv.org/stats/players/{player_id}/{handle}"
               f"?event={ev['id']}")

        pct = (len(done_pairs) + i + 1) / total * 100
        print(f"[{len(done_pairs)+i+1}/{total} {pct:.0f}%] "
              f"{year} {ev['era']} | {handle} @ {ev['name']} ({ev['id']})  ",
              end="", flush=True)

        delay()
        r = get_page(url)
        if not r:
            print("FETCH_FAIL", flush=True)
            continue

        # Sanity check: did we get a stats page?
        if "player-summary-stat-box" not in r.text and "statistics" not in r.text.lower():
            print("NO_STATS_PAGE", flush=True)
            done_pairs.add((handle, ev["id"]))
            continue

        parsed = parse_player_event_page(r.text, handle, player_id, ev, year)

        if parsed is None:
            print(f"DNP (0 maps)", flush=True)
        else:
            maps = parsed.get("maps_played", 0)
            rating = parsed.get("rating", "?")
            print(f"OK  maps={maps}  rating={rating}", flush=True)
            all_rows.append(parsed)

        done_pairs.add((handle, ev["id"]))

        # Save every 20 requests
        if (i + 1) % 20 == 0:
            df = pd.DataFrame(all_rows)
            df.to_csv(OUT_CSV, index=False)
            ckpt["done_pairs"] = [list(p) for p in done_pairs]
            with open(CKPT, "w") as f:
                json.dump(ckpt, f)
            print(f"  [checkpoint] {len(all_rows)} rows saved", flush=True)

    # Final save
    df = pd.DataFrame(all_rows)
    df.to_csv(OUT_CSV, index=False)
    ckpt["done_pairs"] = [list(p) for p in done_pairs]
    with open(CKPT, "w") as f:
        json.dump(ckpt, f)

    print(f"\n{'='*60}")
    print(f"DONE. {len(df)} rows (player×event observations with data)")
    print(f"Unique players: {df['handle'].nunique()}")
    print(f"Output: {OUT_CSV}")

    # Quick summary
    if len(df):
        print("\nRows by year/era:")
        print(df.groupby(["year","era"]).size().to_string())
        print("\nRows by tier:")
        print(df.groupby("tier").size().to_string())
    return df


if __name__ == "__main__":
    main()