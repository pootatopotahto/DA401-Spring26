"""
Reverse-Engineering HLTV Rating 3.0: Full Analysis Pipeline
============================================================
Produces all tables/figures referenced in the draft.
Run: python analysis_rating30.py --csv path/to/hltv_player_event_stats_ranked.csv
Outputs: figures/ directory + console tables for copy-paste into draft.
"""

import argparse
import os
import warnings
warnings.filterwarnings("ignore")

import numpy as np
import pandas as pd
import statsmodels.api as sm
from scipy import stats
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.gridspec as gridspec

# ── CLI ──────────────────────────────────────────────────────────────────────
parser = argparse.ArgumentParser()
parser.add_argument("--csv", default="hltv_player_event_stats_ranked.csv")
args = parser.parse_args()

os.makedirs("figures", exist_ok=True)

df = pd.read_csv(args.csv)
csgo = df[df["era"] == "csgo"].copy()
cs2  = df[df["era"] == "cs2"].copy()

print(f"Total observations: {len(df)}  (CS:GO={len(csgo)}, CS2={len(cs2)})")
print(f"Unique players: {df['handle'].nunique()}")
cross_era = sorted(set(csgo["handle"]) & set(cs2["handle"]))
print(f"Cross-era players: {len(cross_era)}\n")

# ═══════════════════════════════════════════════════════════════════════════════
# STAGE 1: Rating 2.0 Reverse-Engineering (CS:GO era)
# ═══════════════════════════════════════════════════════════════════════════════
print("=" * 72)
print("STAGE 1: OLS — Rating 2.0 (CS:GO)")
print("=" * 72)

iv_20 = ["kpr", "dpr", "kast_pct", "adr", "impact"]
X_20 = sm.add_constant(csgo[iv_20])
y_20 = csgo["rating"]
model_20 = sm.OLS(y_20, X_20).fit()
print(model_20.summary())

# ── Rating 2.0 residual analysis ────────────────────────────────────────────
csgo["predicted_20"] = model_20.predict(X_20)
csgo["residual_20"]  = csgo["rating"] - csgo["predicted_20"]

print("\nTop 10 most OVER-rated under Rating 2.0 model (positive residual):")
over = csgo.nlargest(10, "residual_20")[["handle", "event_name", "rating", "predicted_20", "residual_20"]]
print(over.to_string(index=False))

print("\nTop 10 most UNDER-rated under Rating 2.0 model (negative residual):")
under = csgo.nsmallest(10, "residual_20")[["handle", "event_name", "rating", "predicted_20", "residual_20"]]
print(under.to_string(index=False))


# ═══════════════════════════════════════════════════════════════════════════════
# STAGE 2: Rating 3.0 Reverse-Engineering (CS2 era)
# ═══════════════════════════════════════════════════════════════════════════════
print("\n" + "=" * 72)
print("STAGE 2A: OLS — Rating 3.0, shared vars only")
print("=" * 72)

iv_30_shared = ["kpr", "dpr", "kast_pct", "adr", "impact"]
X_30s = sm.add_constant(cs2[iv_30_shared])
y_30  = cs2["rating"]
model_30_shared = sm.OLS(y_30, X_30s).fit()
print(model_30_shared.summary())

print("\n" + "=" * 72)
print("STAGE 2B: OLS — Rating 3.0, full model (+ swing_pct, mk_rating)")
print("=" * 72)

iv_30_full = ["kpr", "dpr", "kast_pct", "adr", "impact", "swing_pct", "mk_rating"]
X_30f = sm.add_constant(cs2[iv_30_full])
model_30_full = sm.OLS(y_30, X_30f).fit()
print(model_30_full.summary())

# ── Incremental R² from Swing and MK Rating ────────────────────────────────
r2_shared = model_30_shared.rsquared
r2_full   = model_30_full.rsquared
print(f"\nR² (shared vars only):  {r2_shared:.4f}")
print(f"R² (+ swing + mk):     {r2_full:.4f}")
print(f"Incremental R²:        {r2_full - r2_shared:.4f}")

# ── Stepwise: add swing alone, then mk alone ───────────────────────────────
print("\n--- Stepwise addition ---")
for extra in ["swing_pct", "mk_rating"]:
    iv_step = iv_30_shared + [extra]
    X_step = sm.add_constant(cs2[iv_step])
    m_step = sm.OLS(y_30, X_step).fit()
    print(f"  + {extra:12s}  R²={m_step.rsquared:.4f}  (ΔR²={m_step.rsquared - r2_shared:.4f})")


# ═══════════════════════════════════════════════════════════════════════════════
# STAGE 3: Cross-era divergence analysis
# ═══════════════════════════════════════════════════════════════════════════════
print("\n" + "=" * 72)
print("STAGE 3: Cross-Era Divergence")
print("=" * 72)

# Apply the Rating 2.0 model to CS2 data to get counterfactual predictions
cs2["predicted_from_20"] = model_20.predict(sm.add_constant(cs2[iv_20]))
cs2["divergence"] = cs2["rating"] - cs2["predicted_from_20"]

print(f"\nDivergence stats (actual Rating 3.0 − predicted from Rating 2.0 model):")
print(cs2["divergence"].describe())

t_stat, p_val = stats.ttest_1samp(cs2["divergence"], 0)
print(f"\nOne-sample t-test (H0: mean divergence = 0): t={t_stat:.3f}, p={p_val:.6f}")

# ── Per-player mean divergence (cross-era players only) ─────────────────────
cs2_cross = cs2[cs2["handle"].isin(cross_era)]
player_div = cs2_cross.groupby("handle").agg(
    mean_divergence=("divergence", "mean"),
    std_divergence=("divergence", "std"),
    n_events=("divergence", "count"),
    mean_swing=("swing_pct", "mean"),
    mean_rating=("rating", "mean"),
    mean_kpr=("kpr", "mean"),
).sort_values("mean_divergence", ascending=False)

print("\nPer-player mean divergence (cross-era players, sorted):")
print(player_div.to_string())

# ── Swing as predictor of divergence ────────────────────────────────────────
print("\n--- Swing → Divergence regression ---")
X_sw = sm.add_constant(cs2["swing_pct"])
model_sw = sm.OLS(cs2["divergence"], X_sw).fit()
print(model_sw.summary())


# ═══════════════════════════════════════════════════════════════════════════════
# STAGE 4: Expanded models with richer sub-stats
# ═══════════════════════════════════════════════════════════════════════════════
print("\n" + "=" * 72)
print("STAGE 4: Expanded Rating 3.0 models (sub-stats)")
print("=" * 72)

# Model with all available detailed sub-stats
iv_expanded = [
    "kpr", "dpr", "kast_pct", "adr",
    "swing_pct", "mk_rating",
    "opening_kills_pr", "opening_deaths_pr",
    "trade_kills_pr", "traded_deaths_pct",
    "clutch_pts_pr", "saves_per_loss_pct",
    "util_dmg_pr", "sniper_kills_pr",
]
cs2_exp = cs2.dropna(subset=iv_expanded)
X_exp = sm.add_constant(cs2_exp[iv_expanded])
y_exp = cs2_exp["rating"]
model_exp = sm.OLS(y_exp, X_exp).fit()
print(model_exp.summary())
print(f"\nExpanded model R²: {model_exp.rsquared:.4f}  (N={len(cs2_exp)})")


# ═══════════════════════════════════════════════════════════════════════════════
# STAGE 5: Residual analysis — who breaks the model?
# ═══════════════════════════════════════════════════════════════════════════════
print("\n" + "=" * 72)
print("STAGE 5: Rating 3.0 Full-Model Residuals (systematic over/under-rating)")
print("=" * 72)

cs2["predicted_30"] = model_30_full.predict(X_30f)
cs2["residual_30"]  = cs2["rating"] - cs2["predicted_30"]

# Per-player mean residual
player_resid = cs2.groupby("handle").agg(
    mean_residual=("residual_30", "mean"),
    std_residual=("residual_30", "std"),
    n_obs=("residual_30", "count"),
    mean_rating=("rating", "mean"),
    mean_swing=("swing_pct", "mean"),
).sort_values("mean_residual", ascending=False)

print("\nPlayers systematically OVER-rated by model (top 15):")
print(player_resid.head(15).to_string())

print("\nPlayers systematically UNDER-rated by model (bottom 15):")
print(player_resid.tail(15).to_string())

# ── Correlate residuals with role-proxy stats ───────────────────────────────
print("\n--- Correlations: mean residual vs player characteristics ---")
player_stats = cs2.groupby("handle").agg({
    "residual_30": "mean",
    "opening_kills_pr": "mean",
    "opening_deaths_pr": "mean",
    "clutch_pts_pr": "mean",
    "saves_per_loss_pct": "mean",
    "sniper_kills_pr": "mean",
    "util_dmg_pr": "mean",
    "traded_deaths_pct": "mean",
    "support_rounds_pct": "mean",
}).dropna()

for col in player_stats.columns:
    if col != "residual_30":
        r, p = stats.pearsonr(player_stats["residual_30"], player_stats[col])
        print(f"  {col:25s}  r={r:.3f}  p={p:.4f}")


# ═══════════════════════════════════════════════════════════════════════════════
# FIGURES
# ═══════════════════════════════════════════════════════════════════════════════
print("\n" + "=" * 72)
print("Generating figures...")
print("=" * 72)
0
# ── Figure 1a: Rating 2.0 actual vs predicted ───────────────────────────────
fig, ax = plt.subplots(figsize=(6, 5))
ax.scatter(csgo["predicted_20"], csgo["rating"], alpha=0.3, s=15, c="steelblue")
ax.plot([0.6, 1.6], [0.6, 1.6], "k--", lw=0.8)
ax.set_xlabel("Predicted Rating (OLS)")
ax.set_ylabel("Actual HLTV Rating")
ax.set_title(f"Rating 2.0 (CS:GO)\nR²={model_20.rsquared:.3f}, N={len(csgo)}")
plt.tight_layout()
plt.savefig("figures/fig1a_actual_vs_predicted_20.png", dpi=200)
plt.close()
print("  Saved: figures/fig1a_actual_vs_predicted_20.png")

# ── Figure 1b: Rating 3.0 shared vars ───────────────────────────────────────
cs2["predicted_30s"] = model_30_shared.predict(X_30s)
fig, ax = plt.subplots(figsize=(6, 5))
ax.scatter(cs2["predicted_30s"], cs2["rating"], alpha=0.3, s=15, c="coral")
ax.plot([0.6, 1.6], [0.6, 1.6], "k--", lw=0.8)
ax.set_xlabel("Predicted Rating (shared vars OLS)")
ax.set_ylabel("Actual HLTV Rating 3.0")
ax.set_title(f"Rating 3.0 — Shared Vars Only\nR²={r2_shared:.3f}, N={len(cs2)}")
plt.tight_layout()
plt.savefig("figures/fig1b_actual_vs_predicted_30s.png", dpi=200)
plt.close()
print("  Saved: figures/fig1b_actual_vs_predicted_30s.png")

# ── Figure 1c: Rating 3.0 full model ────────────────────────────────────────
fig, ax = plt.subplots(figsize=(6, 5))
ax.scatter(cs2["predicted_30"], cs2["rating"], alpha=0.3, s=15, c="seagreen")
ax.plot([0.6, 1.6], [0.6, 1.6], "k--", lw=0.8)
ax.set_xlabel("Predicted Rating (full OLS)")
ax.set_ylabel("Actual HLTV Rating 3.0")
ax.set_title(f"Rating 3.0 — Full Model\nR²={r2_full:.3f}, N={len(cs2)}")
plt.tight_layout()
plt.savefig("figures/fig1c_actual_vs_predicted_30f.png", dpi=200)
plt.close()
print("  Saved: figures/fig1c_actual_vs_predicted_30f.png")

# ── Figure 2: Coefficient comparison across eras ────────────────────────────
fig, ax = plt.subplots(figsize=(10, 5))

shared_vars = ["kpr", "dpr", "kast_pct", "adr", "impact"]
coef_20 = [model_20.params[v] for v in shared_vars]
coef_30s = [model_30_shared.params[v] for v in shared_vars]
coef_30f = [model_30_full.params[v] for v in shared_vars]

x = np.arange(len(shared_vars))
w = 0.25
ax.bar(x - w, coef_20,  w, label="Rating 2.0 (CS:GO)", color="steelblue")
ax.bar(x,     coef_30s, w, label="Rating 3.0 shared-only", color="coral")
ax.bar(x + w, coef_30f, w, label="Rating 3.0 full", color="seagreen")
ax.set_xticks(x)
ax.set_xticklabels(shared_vars)
ax.set_ylabel("OLS Coefficient")
ax.set_title("Coefficient Weights Across Rating Systems")
ax.legend()
ax.axhline(0, color="grey", lw=0.5)

plt.tight_layout()
plt.savefig("figures/fig2_coefficient_comparison.png", dpi=200)
plt.close()
print("  Saved: figures/fig2_coefficient_comparison.png")

# ── Figure 3a: Divergence histogram ─────────────────────────────────────────
fig, ax = plt.subplots(figsize=(7, 5))
ax.hist(cs2["divergence"], bins=50, color="slategrey", edgecolor="white", alpha=0.8)
ax.axvline(0, color="red", ls="--")
ax.axvline(cs2["divergence"].mean(), color="orange", ls="-", lw=2,
           label=f"Mean={cs2['divergence'].mean():.3f}")
ax.set_xlabel("Divergence (Actual R3.0 − Predicted from R2.0 model)")
ax.set_ylabel("Count")
ax.set_title("Distribution of Cross-Era Rating Divergence")
ax.legend()
plt.tight_layout()
plt.savefig("figures/fig3a_divergence_hist.png", dpi=200)
plt.close()
print("  Saved: figures/fig3a_divergence_hist.png")

# ── Figure 3b: Swing % vs Divergence scatter ─────────────────────────────────
swing_div = cs2[["swing_pct", "divergence"]].dropna()
fig, ax = plt.subplots(figsize=(7, 5))
ax.scatter(swing_div["swing_pct"], swing_div["divergence"], alpha=0.3, s=15, c="darkorange")
m, b = np.polyfit(swing_div["swing_pct"], swing_div["divergence"], 1)
xline = np.linspace(swing_div["swing_pct"].min(), swing_div["swing_pct"].max(), 100)
r_val = swing_div.corr().iloc[0, 1]
ax.plot(xline, m * xline + b, "k-", lw=1.5,
        label=f"slope={m:.3f}, r={r_val:.3f}")
ax.set_xlabel("Swing %")
ax.set_ylabel("Divergence")
ax.set_title("Swing % vs Cross-Era Divergence")
ax.legend()
plt.tight_layout()
plt.savefig("figures/fig3b_swing_vs_divergence.png", dpi=200)
plt.close()
print("  Saved: figures/fig3b_swing_vs_divergence.png")

# ── Figure 4: Per-player divergence bar chart (cross-era only) ──────────────
fig, ax = plt.subplots(figsize=(14, 8))
player_div_sorted = player_div.sort_values("mean_divergence")
colors = ["#c0392b" if v < 0 else "#27ae60" for v in player_div_sorted["mean_divergence"]]
ax.barh(player_div_sorted.index, player_div_sorted["mean_divergence"], color=colors)
ax.set_xlabel("Mean Divergence (Actual R3.0 − Predicted from R2.0)")
ax.set_title("Per-Player Mean Rating Divergence: CS:GO Model → CS2 Actual")
ax.axvline(0, color="black", lw=0.8)
plt.tight_layout()
plt.savefig("figures/fig4_player_divergence.png", dpi=200)
plt.close()
print("  Saved: figures/fig4_player_divergence.png")

# ── Figure 5: Residual distribution (Rating 3.0 full model) ────────────────
player_resid_sorted = player_resid.sort_values("mean_residual")
n_players = len(player_resid_sorted)
FIG_H = 14                 # fixed height — labels scale to fit
fig, ax = plt.subplots(figsize=(10, FIG_H))
colors = ["#c0392b" if v < 0 else "#2980b9" for v in player_resid_sorted["mean_residual"]]
ax.barh(player_resid_sorted.index, player_resid_sorted["mean_residual"],
        color=colors, height=0.7)
ax.set_xlabel("Mean Residual (Actual − Model Predicted)")
ax.set_title("Rating 3.0: Systematic Over/Under-Rating by Full OLS Model")
ax.axvline(0, color="black", lw=0.8)
# Font size: shrink proportionally so labels never overlap at fixed height
label_size = max(5, int(FIG_H * 72 / n_players * 0.6))
ax.tick_params(axis="y", labelsize=min(9, label_size))
plt.tight_layout()
plt.savefig("figures/fig5_residual_by_player.png", dpi=200)
plt.close()
print("  Saved: figures/fig5_residual_by_player.png")

print("\n✓ All figures saved to figures/")
print("Done.")

# ═══════════════════════════════════════════════════════════════════════════════
# Robustness Checks
# ═══════════════════════════════════════════════════════════════════════════════
print("\n" + "=" * 72)
print("Robustness Checks")
print("=" * 72)

# R6a: Min-maps filter (15+ maps played)
cs2_minmaps = cs2[cs2["maps_played"] >= 15].copy()
X_30f_mm = sm.add_constant(cs2_minmaps[iv_30_full])
model_30f_mm = sm.OLS(cs2_minmaps["rating"], X_30f_mm).fit()
print(f"\nR6a: Min 15 maps  N={len(cs2_minmaps)}  R²={model_30f_mm.rsquared:.4f}")
print(model_30f_mm.params[iv_30_full].to_string())

# R6b: Year-by-year Rating 3.0 models
for yr in sorted(cs2["year"].unique()):
    cs2_yr = cs2[cs2["year"] == yr].dropna(subset=iv_30_full)
    if len(cs2_yr) < 30:
        continue
    X_yr = sm.add_constant(cs2_yr[iv_30_full])
    m_yr = sm.OLS(cs2_yr["rating"], X_yr).fit()
    swing_coef = m_yr.params.get("swing_pct", float("nan"))
    print(f"R6b: {yr}  N={len(cs2_yr)}  R²={m_yr.rsquared:.4f}  swing_coef={swing_coef:.4f}")

# R6c: Exclude majors from cross-era divergence
cs2_nomajor = cs2[cs2["is_major"] == False].copy()
div_nomajor = cs2_nomajor["divergence"].dropna()
t_nm, p_nm = stats.ttest_1samp(div_nomajor, 0)
print(f"\nR6c: No-major divergence  mean={div_nomajor.mean():.4f}  t={t_nm:.3f}  p={p_nm:.6f}")

# R6d: AWPer residual correlation restricted to 10+ CS2 observations
player_stats_10 = cs2.groupby("handle").agg({
    "residual_30": "mean",
    "sniper_kills_pr": "mean",
}).dropna()
player_stats_10 = player_stats_10[cs2.groupby("handle")["residual_30"].count() >= 10]
r_awp, p_awp = stats.pearsonr(player_stats_10["residual_30"], player_stats_10["sniper_kills_pr"])
print(f"\nR6d: AWPer residual corr (10+ obs)  r={r_awp:.3f}  p={p_awp:.4f}  N={len(player_stats_10)}")