"""Observed opportunity on the eligible EPA play set; no game-script predictions."""
import numpy as np
import pandas as pd


def numeric(frame, field):
    return pd.to_numeric(frame.get(field, pd.Series(np.nan, index=frame.index)), errors="coerce")


def situations(plays):
    """All predicates use pre-play fields; unknown state is excluded, never imputed."""
    score = numeric(plays, "score_differential")
    seconds = numeric(plays, "game_seconds_remaining")
    half = numeric(plays, "half_seconds_remaining")
    qtr = numeric(plays, "qtr")
    down = numeric(plays, "down")
    return {
        "All eligible plays": pd.Series(True, index=plays.index),
        "Neutral early downs": score.between(-7, 7) & half.gt(120) & qtr.between(1, 4) & down.isin([1, 2]),
        "First half": qtr.isin([1, 2]),
        "Second half": qtr.isin([3, 4]),
        "Leading, first half": score.gt(0) & qtr.isin([1, 2]),
        "Trailing, first half": score.lt(0) & qtr.isin([1, 2]),
        "Leading, final 5 minutes": score.gt(0) & seconds.between(0, 300) & qtr.eq(4),
        "Trailing, final 5 minutes": score.lt(0) & seconds.between(0, 300) & qtr.eq(4),
        "Third/fourth, 5+ to go": down.isin([3, 4]) & numeric(plays, "ydstogo").ge(5),
        "Red zone": numeric(plays, "yardline_100").between(1, 20),
        "Goal to go": numeric(plays, "goal_to_go").eq(1),
    }


def opportunity(plays):
    if plays.empty:
        return {"Games": 0, "Plays/game": np.nan, "Designed runs/game": np.nan,
                "Dropbacks/game": np.nan, "Throws/game": np.nan, "Run share": np.nan}
    games = plays.game_id.nunique()
    # nflverse pass_attempt includes sacks; remove sacks, preserve missing indicators.
    attempts, sacks = numeric(plays, "pass_attempt"), numeric(plays, "sack")
    throws = (attempts.eq(1) & sacks.eq(0)).sum() / games if (attempts.notna() & sacks.notna()).all() else np.nan
    return {"Games": games, "Plays/game": len(plays) / games,
            "Designed runs/game": plays.type.eq("rush").sum() / games,
            "Dropbacks/game": plays.type.eq("pass").sum() / games,
            "Throws/game": throws, "Run share": plays.type.eq("rush").mean()}


def situation_table(team_plays, league_plays, minimum=30):
    rows = []
    league_masks = situations(league_plays)
    for label, mask in situations(team_plays).items():
        sample = team_plays[mask]
        league = league_plays[league_masks[label]]
        enough = len(sample) >= minimum and len(league) >= minimum
        rate = sample.type.eq("pass").mean() if enough else np.nan
        baseline = league.type.eq("pass").mean() if enough else np.nan
        rows.append({"Situation": label, "Designed runs": int(sample.type.eq("rush").sum()),
                     "Dropbacks": int(sample.type.eq("pass").sum()), "Dropback %": 100 * rate,
                     "League %": 100 * baseline, "Difference (pp)": 100 * (rate - baseline),
                     "Sample": "Observed" if enough else f"Below {minimum} plays / unavailable"})
    return pd.DataFrame(rows)


def efficiency_context(plays, stats):
    """Ridge results are supporting descriptions, never the primary rank."""
    from .strength import opponent_ratings
    if plays.empty:
        return stats.assign(adjusted_effect=np.nan, adjusted_rank=np.nan)
    result = stats.merge(opponent_ratings(plays), on=["team", "unit", "type"], how="left")
    result["adjusted_rank"] = result.groupby(["unit", "type"]).adjusted_effect.rank(ascending=False, method="min")
    return result


def recent_comparison(plays, schedule, cutoff, season, recent):
    keys = ["team", "unit", "type"]
    result = season.merge(recent[keys + ["epa", "games", "plays"]], on=keys, suffixes=("", "_recent"), how="left")
    result["adjusted_change"] = np.nan
    if plays.empty:
        return result
    from .analysis import recent_membership

    for unit, field, opposing_unit, opponent, sign in [
        ("offense", "posteam", "defense", "defteam", -1),
        ("defense", "defteam", "offense", "posteam", 1),
    ]:
        effects = season.loc[season.unit.eq(opposing_unit), ["team", "type", "adjusted_effect"]]
        residuals = plays[[field, opponent, "game_id", "type", "epa"]].merge(
            effects.rename(columns={"team": opponent}), on=[opponent, "type"], how="left")
        residuals["neutral_epa"] = residuals.epa - sign * residuals.adjusted_effect
        baseline = residuals.groupby([field, "type"]).neutral_epa.mean()
        window = residuals.merge(recent_membership(schedule, cutoff, field), on=[field, "game_id"])
        delta = window.groupby([field, "type"]).neutral_epa.mean() - baseline
        indices = result.index[result.unit.eq(unit) & result.games_recent.ge(3) & result.plays_recent.ge(45) & result.games.ge(4)]
        result.loc[indices, "adjusted_change"] = delta.reindex(pd.MultiIndex.from_frame(result.loc[indices, ["team", "type"]])).to_numpy()
    return result
