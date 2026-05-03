"""
add_rankings.py
===============
Enriches hltv_player_event_stats.csv with team-ranking columns sourced from
hltv_rankings_cache.json (produced by hltv_player_scraper.py).

For every player × event row the script looks up:
  • The HLTV team ranking published on the Monday *before* the event start
  • The HLTV team ranking published on the Monday *after* the event end

New columns added to the output CSV:
  rank_date_pre      — ISO date of the pre-event ranking snapshot
  team_rank_pre      — team's world rank before the event  (1 = best)
  team_points_pre    — HLTV points before the event
  rank_date_post     — ISO date of the post-event ranking snapshot
  team_rank_post     — team's world rank after the event
  team_points_post   — HLTV points after the event
  team_rank_change   — rank_pre − rank_post  (positive = rank improved)
  team_points_change — points_post − points_pre

Usage:
    python add_rankings.py
    python add_rankings.py --in my_stats.csv --cache my_cache.json --out enriched.csv
"""

import argparse
import json
import os
import re
from datetime import date, timedelta

import pandas as pd

# ── Defaults ──────────────────────────────────────────────────────────────────

DEFAULT_IN    = "hltv_player_event_stats.csv"
DEFAULT_CACHE = "hltv_rankings_cache.json"
DEFAULT_OUT   = "hltv_player_event_stats_ranked.csv"

# ── Event date table ──────────────────────────────────────────────────────────
# Mirrors the EVENTS list in hltv_player_scraper.py (id → (start, end)).

_EVENT_DATES = {
    # 2021
    5469: ("2021-07-06", "2021-07-18"),
    4866: ("2021-10-26", "2021-11-07"),
    5607: ("2021-11-24", "2021-11-28"),
    5730: ("2021-12-02", "2021-12-12"),
    5608: ("2021-12-14", "2021-12-19"),
    # 2022
    6136: ("2022-02-15", "2022-02-27"),
    6137: ("2022-03-09", "2022-04-10"),
    6138: ("2022-05-30", "2022-06-05"),
    6140: ("2022-07-05", "2022-07-17"),
    6141: ("2022-08-31", "2022-10-02"),
    6345: ("2022-06-15", "2022-06-19"),
    6346: ("2022-08-19", "2022-08-28"),
    6348: ("2022-11-23", "2022-11-27"),
    6349: ("2022-12-14", "2022-12-18"),
    6372: ("2022-05-09", "2022-05-22"),
    6510: ("2022-06-22", "2022-06-30"),
    6586: ("2022-10-31", "2022-11-13"),
    # 2023
    6793: ("2023-05-08", "2023-05-21"),
    6809: ("2023-02-01", "2023-02-12"),
    6811: ("2023-07-26", "2023-08-06"),
    6861: ("2023-05-29", "2023-06-04"),
    6862: ("2023-02-22", "2023-03-26"),
    6863: ("2023-08-30", "2023-10-01"),
    6864: ("2023-04-17", "2023-04-23"),
    6970: ("2023-01-19", "2023-01-29"),
    6972: ("2023-06-07", "2023-06-11"),
    6973: ("2023-07-13", "2023-07-23"),
    7128: ("2023-08-16", "2023-08-20"),
    6865: ("2023-10-16", "2023-10-22"),
    6975: ("2023-11-22", "2023-11-26"),
    6976: ("2023-12-13", "2023-12-17"),
    7225: ("2023-10-25", "2023-11-02"),
    7289: ("2023-10-27", "2023-11-05"),
    7365: ("2023-11-08", "2023-11-12"),
    # 2024
    7148: ("2024-03-17", "2024-03-31"),
    7435: ("2024-01-31", "2024-02-11"),
    7436: ("2024-08-07", "2024-08-18"),
    7437: ("2024-04-08", "2024-04-14"),
    7438: ("2024-05-27", "2024-06-02"),
    7439: ("2024-10-07", "2024-10-13"),
    7440: ("2024-04-23", "2024-05-12"),
    7441: ("2024-09-03", "2024-09-22"),
    7475: ("2024-06-05", "2024-06-09"),
    7485: ("2024-06-12", "2024-06-16"),
    7524: ("2024-11-30", "2024-12-15"),
    7552: ("2024-01-22", "2024-01-28"),
    7554: ("2024-07-29", "2024-08-04"),
    7556: ("2024-09-25", "2024-09-29"),
    7557: ("2024-10-30", "2024-11-03"),
    7732: ("2024-07-17", "2024-07-21"),
    7755: ("2024-05-14", "2024-05-19"),
    7993: ("2024-08-24", "2024-09-01"),
    # 2025
    7902: ("2025-06-03", "2025-06-22"),
    7903: ("2025-01-23", "2025-01-26"),
    7905: ("2025-04-30", "2025-05-04"),
    7906: ("2025-08-14", "2025-08-17"),
    7907: ("2025-09-05", "2025-09-07"),
    7908: ("2025-11-12", "2025-11-16"),
    7912: ("2025-03-19", "2025-03-30"),
    8034: ("2025-01-29", "2025-02-09"),
    8036: ("2025-04-21", "2025-04-27"),
    8037: ("2025-05-19", "2025-05-25"),
    8038: ("2025-07-23", "2025-08-03"),
    8039: ("2025-08-20", "2025-08-24"),
    8040: ("2025-09-28", "2025-10-12"),
    8041: ("2025-11-03", "2025-11-09"),
    8042: ("2025-11-24", "2025-12-14"),
    8043: ("2025-02-14", "2025-02-23"),
    8044: ("2025-04-06", "2025-04-13"),
    8045: ("2025-05-10", "2025-05-18"),
    8064: ("2025-09-12", "2025-09-21"),
    8292: ("2025-03-01", "2025-03-16"),
}

# ── Date helpers ──────────────────────────────────────────────────────────────

def _prev_monday(d: date) -> date:
    return d - timedelta(days=d.weekday())

def _next_monday(d: date) -> date:
    return d if d.weekday() == 0 else d + timedelta(days=7 - d.weekday())

def _ranking_dates(event_id: int):
    """Return (pre_monday_iso, post_monday_iso) for event_id, or (None, None)."""
    if event_id not in _EVENT_DATES:
        return None, None
    start_str, end_str = _EVENT_DATES[event_id]
    pre  = _prev_monday(date.fromisoformat(start_str))
    post = _next_monday(date.fromisoformat(end_str))
    return pre.isoformat(), post.isoformat()

# ── Team-name normalisation ───────────────────────────────────────────────────

def _normalise(name: str) -> str:
    """Lowercase, strip punctuation/spaces for fuzzy matching."""
    return re.sub(r"[^a-z0-9]", "", name.lower()) if isinstance(name, str) else ""

def _build_lookup(ranking_list: list) -> dict:
    """
    Build {normalised_name: {rank, team, points}} from a ranking snapshot.
    Also keys by the original name for exact-match priority.
    """
    exact, fuzzy = {}, {}
    for entry in (ranking_list or []):
        exact[entry["team"]] = entry
        fuzzy[_normalise(entry["team"])] = entry
    return exact, fuzzy

def _find_team(team_name: str, exact: dict, fuzzy: dict):
    """Return the ranking entry for a team, or None if not ranked."""
    if not isinstance(team_name, str):
        return None
    if team_name in exact:
        return exact[team_name]
    key = _normalise(team_name)
    if key in fuzzy:
        return fuzzy[key]
    # Partial match: check if any ranked team name contains the query or vice-versa
    for rk, entry in fuzzy.items():
        if key and (key in rk or rk in key):
            return entry
    return None

# ── Main ──────────────────────────────────────────────────────────────────────

def enrich(in_csv: str, cache_file: str, out_csv: str):
    print(f"Loading stats:  {in_csv}")
    df = pd.read_csv(in_csv)
    original_cols = list(df.columns)
    print(f"  {len(df)} rows, {len(original_cols)} columns")

    print(f"Loading cache:  {cache_file}")
    with open(cache_file) as f:
        cache: dict = json.load(f)
    print(f"  {len(cache)} ranking snapshots")

    # Pre-build lookup tables for every cached date (avoids rebuilding per row)
    lookups: dict[str, tuple] = {
        d: _build_lookup(lst) for d, lst in cache.items()
    }

    # ── Per-event pre/post date mapping ──────────────────────────────────────
    event_ids = df["event_id"].unique()
    event_date_map = {}
    missing_events = []
    for eid in event_ids:
        pre, post = _ranking_dates(int(eid))
        event_date_map[eid] = (pre, post)
        if pre is None:
            missing_events.append(eid)
    if missing_events:
        print(f"  WARNING: no date info for event IDs: {missing_events}")

    # ── Enrich rows ───────────────────────────────────────────────────────────
    new_cols = {
        "rank_date_pre":      [],
        "team_rank_pre":      [],
        "team_points_pre":    [],
        "rank_date_post":     [],
        "team_rank_post":     [],
        "team_points_post":   [],
        "team_rank_change":   [],
        "team_points_change": [],
    }

    cache_misses = 0
    team_misses  = 0

    for _, row in df.iterrows():
        eid       = int(row["event_id"])
        team_name = row.get("team")
        pre_date, post_date = event_date_map.get(eid, (None, None))

        def _lookup(snapshot_date):
            if snapshot_date is None or snapshot_date not in lookups:
                return snapshot_date, None, None
            exact, fuzzy = lookups[snapshot_date]
            entry = _find_team(team_name, exact, fuzzy)
            if entry is None:
                return snapshot_date, None, None
            return snapshot_date, entry["rank"], entry["points"]

        pre_d,  pre_rank,  pre_pts  = _lookup(pre_date)
        post_d, post_rank, post_pts = _lookup(post_date)

        if pre_rank is None and pre_date is not None:
            if pre_date not in cache:
                cache_misses += 1
            else:
                team_misses += 1
        if post_rank is None and post_date is not None:
            if post_date not in cache:
                cache_misses += 1
            else:
                team_misses += 1

        rank_change   = (pre_rank  - post_rank  if pre_rank  is not None and post_rank  is not None else None)
        points_change = (post_pts  - pre_pts    if pre_pts   is not None and post_pts   is not None else None)

        new_cols["rank_date_pre"].append(pre_d)
        new_cols["team_rank_pre"].append(pre_rank)
        new_cols["team_points_pre"].append(pre_pts)
        new_cols["rank_date_post"].append(post_d)
        new_cols["team_rank_post"].append(post_rank)
        new_cols["team_points_post"].append(post_pts)
        new_cols["team_rank_change"].append(rank_change)
        new_cols["team_points_change"].append(points_change)

    for col, values in new_cols.items():
        df[col] = values

    # ── Summary ───────────────────────────────────────────────────────────────
    ranked_rows = df["team_rank_pre"].notna().sum()
    print(f"\nResults:")
    print(f"  Rows with pre-ranking found:  {ranked_rows}/{len(df)}")
    print(f"  Cache misses (date not in cache): {cache_misses}")
    print(f"  Team misses  (team not in snapshot): {team_misses}")
    if df["team_rank_change"].notna().any():
        avg_change = df["team_rank_change"].mean()
        print(f"  Avg rank change across events: {avg_change:+.2f}")

    print(f"\nWriting: {out_csv}")
    df.to_csv(out_csv, index=False)
    print(f"Done. {len(df)} rows, {len(df.columns)} columns → {out_csv}")

    # ── Quick per-event preview ───────────────────────────────────────────────
    print("\nPer-event ranking coverage:")
    summary = (
        df.groupby(["event_id", "event_name"])
        .agg(
            rows=("team_rank_pre", "count"),
            pre_found=("team_rank_pre", lambda x: x.notna().sum()),
            post_found=("team_rank_post", lambda x: x.notna().sum()),
            avg_pre_rank=("team_rank_pre", "mean"),
            avg_post_rank=("team_rank_post", "mean"),
        )
        .reset_index()
    )
    pd.set_option("display.max_rows", 200)
    pd.set_option("display.max_colwidth", 40)
    pd.set_option("display.width", 120)
    print(summary.to_string(index=False))


def main():
    parser = argparse.ArgumentParser(description="Add team rankings to player-event stats CSV.")
    parser.add_argument("--in",    dest="in_csv",  default=DEFAULT_IN,    help=f"Input CSV (default: {DEFAULT_IN})")
    parser.add_argument("--cache", dest="cache",   default=DEFAULT_CACHE, help=f"Rankings cache JSON (default: {DEFAULT_CACHE})")
    parser.add_argument("--out",   dest="out_csv", default=DEFAULT_OUT,   help=f"Output CSV (default: {DEFAULT_OUT})")
    args = parser.parse_args()

    for path in (args.in_csv, args.cache):
        if not os.path.exists(path):
            raise FileNotFoundError(f"Required file not found: {path}")

    enrich(args.in_csv, args.cache, args.out_csv)


if __name__ == "__main__":
    main()
