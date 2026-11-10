"""Descriptive strength and diagnostics; no betting probabilities or fitted causal claims."""
import numpy as np
import pandas as pd


def standardized(values):
    spread = values.std(ddof=0)
    return (values - values.mean()) / spread if pd.notna(spread) and spread > 0 else values * 0


def percentiles(values):
    # Midranks: identical units are average, not all elite. Endpoints are not certainty.
    return 100 * (values.rank(method="average") - 0.5) / values.notna().sum()


def strengths(stats, basis="epa"):
    result = stats.copy()
    for column in ["epa_z", "success_z", "epa_percentile", "success_percentile", "strength", "blend_z", "strength_rank"]:
        result[column] = np.nan
    for (_, unit), indices in result.groupby(["type", "unit"]).groups.items():
        part = result.loc[indices]
        direction = 1 if unit == "offense" else -1
        epa = direction * part.epa
        success = direction * part.success_rate
        ez, sz = standardized(epa), standardized(success)
        blend = (2 * ez + sz) / 3
        for column, values in [("epa_z", ez), ("success_z", sz), ("blend_z", blend),
                               ("epa_percentile", percentiles(epa)), ("success_percentile", percentiles(success)),
                               ("strength", percentiles(blend if basis == "blend" else epa)),
                               ("strength_rank", (blend if basis == "blend" else epa).rank(ascending=False, method="min"))]:
            result.loc[indices, column] = values
    return result


def diagnostics(plays, stats):
    """Keep game situation and outliers visible instead of assuming why a split occurred."""
    result = stats.copy()
    extra = ["explosive_rate", "sack_rate", "rush_share", "neutral_rush_share", "neutral_plays", "neutral_epa", "neutral_success"]
    for col in extra:
        result[col] = np.nan
    if plays.empty:
        return result
    for unit, field in [("offense", "posteam"), ("defense", "defteam")]:
        for team, all_plays in plays.groupby(field):
            neutral_all = None
            if {"wp", "half_seconds_remaining"}.issubset(all_plays):
                neutral_all = all_plays[pd.to_numeric(all_plays.wp, errors="coerce").between(.2, .8)
                                       & pd.to_numeric(all_plays.half_seconds_remaining, errors="coerce").gt(120)]
            for kind, group in all_plays.groupby("type"):
                indices = result.index[result.team.eq(team) & result.unit.eq(unit) & result.type.eq(kind)]
                if len(indices) == 0:
                    continue
                values = {"explosive_rate": group.yards_gained.ge(20 if kind == "pass" else 10).where(group.yards_gained.notna()).mean(),
                          "rush_share": all_plays.type.eq("rush").mean()}
                if "sack" in group and kind == "pass":
                    values["sack_rate"] = pd.to_numeric(group.sack, errors="coerce").mean()
                if neutral_all is not None and not neutral_all.empty:
                    values["neutral_rush_share"] = neutral_all.type.eq("rush").mean()
                if {"wp", "half_seconds_remaining"}.issubset(group):
                    wp = pd.to_numeric(group.wp, errors="coerce")
                    seconds = pd.to_numeric(group.half_seconds_remaining, errors="coerce")
                    neutral = group[wp.between(.2, .8) & seconds.gt(120)]
                    values.update(neutral_plays=len(neutral), neutral_epa=neutral.epa.mean(),
                                  neutral_success=neutral.success.mean())
                for col, value in values.items():
                    result.loc[indices, col] = value
    return result


def disagreement(row):
    gap = row.success_percentile - row.epa_percentile
    if pd.isna(gap) or abs(gap) < 25:
        return None
    if gap > 0:
        return "Consistency looks stronger than EPA outcomes. Check explosive plays and game situations before calling this unit weak."
    return "EPA outcomes look stronger than consistency. A smaller number of valuable plays may be helping the average."


def matchup_summary(stats, offense, defense, kind):
    off = stats[stats.team.eq(offense) & stats.unit.eq("offense") & stats.type.eq(kind)]
    deff = stats[stats.team.eq(defense) & stats.unit.eq("defense") & stats.type.eq(kind)]
    if off.empty or deff.empty:
        return None
    o, d = off.iloc[0], deff.iloc[0]
    # Both must have full-league peers before making a comparative headline.
    complete = all(stats[stats.unit.eq(u) & stats.type.eq(kind)].team.nunique() == 32 for u in ["offense", "defense"])
    advantage = float(o.strength - d.strength)
    wording = "Offense has the stronger profile" if advantage >= 20 else "Defense has the stronger profile" if advantage <= -20 else "Closely matched profiles"
    cautions = []
    if min(o.games, d.games) < 4:
        cautions.append("Small sample")
    if disagreement(o) or disagreement(d):
        cautions.append("EPA / consistency disagree")
    return {"offense": offense, "defense": defense, "type": kind, "off": o, "def": d,
            "gap": advantage, "headline": wording if complete else "Incomplete league comparison",
            "complete": complete, "cautions": cautions}


def opponent_ratings(plays, prior_plays=150, outcome="epa"):
    """Experimental additive ridge fit, with 150 pseudo-plays of shrinkage per unit.

    Fit EPA = league intercept + offense effect + defense-allowed effect. Only supplied
    (past) plays enter the fit. This is not DVOA and is not the default displayed rating.
    """
    rows = []
    if prior_plays <= 0:
        raise ValueError("Ridge prior must be positive.")
    for kind, group in plays.groupby("type"):
        teams = sorted(set(group.posteam) | set(group.defteam))
        n = len(teams)
        ids = {team: i for i, team in enumerate(teams)}
        games = group.groupby(["game_id", "posteam", "defteam"])[outcome].agg(["mean", "size"]).reset_index()
        x = np.zeros((len(games), 1 + 2 * n))
        x[:, 0] = 1
        for i, g in enumerate(games.itertuples()):
            x[i, 1 + ids[g.posteam]] = 1
            x[i, 1 + n + ids[g.defteam]] = 1
        weights = games["size"].to_numpy()
        penalty = np.eye(1 + 2 * n) * prior_plays
        penalty[0, 0] = 0
        fit = np.linalg.solve(x.T @ (weights[:, None] * x) + penalty, x.T @ (weights * games["mean"].to_numpy()))
        for team in teams:
            for unit, index, sign in [("offense", 1 + ids[team], 1), ("defense", 1 + n + ids[team], -1)]:
                rows.append({"team": team, "unit": unit, "type": kind, "adjusted_effect": sign * fit[index],
                             "ridge_baseline": fit[0]})
    return pd.DataFrame(rows, columns=["team", "unit", "type", "adjusted_effect", "ridge_baseline"])
