"""Official-style weekly box scores, separate from the EPA eligibility rules."""

import pandas as pd

from .feeds import PLAYER_WEEKLY, TEAM_WEEKLY, WEEKLY_ID
from .teams import team_code


def schedule_sides(schedule, cutoff):
    """One row per team-game for completed games strictly before the cutoff."""
    past = schedule[schedule.completed & schedule.kickoff.lt(cutoff)]
    sides = []
    for side, opposite, venue in [("home", "away", "vs"), ("away", "home", "at")]:
        part = past[["game_id", "season", "week", "kickoff"]].copy()
        part["team"], part["opponent"] = past[f"{side}_team"], past[f"{opposite}_team"]
        part["venue"] = venue
        if "location" in past:
            part.loc[past.location.eq("Neutral"), "venue"] = "neutral"
        own, other = past[f"{side}_score"], past[f"{opposite}_score"]
        part["result"] = ["W" if a > b else "L" if a < b else "T" for a, b in zip(own, other)]
        part["score"] = [f"{int(a)}–{int(b)}" for a, b in zip(own, other)]
        sides.append(part)
    return pd.concat(sides, ignore_index=True).sort_values("kickoff", ascending=False)


def matched_weekly(records, sides, kind):
    fields = TEAM_WEEKLY if kind == "team" else PLAYER_WEEKLY
    frame = pd.DataFrame(records).reindex(columns=[*WEEKLY_ID, *fields, "fumbles_lost_total"])
    frame = frame[frame.season_type.eq("REG")].copy()
    frame["game_id"] = frame.game_id.astype("string")
    frame["team"] = frame.team.map(team_code).astype("string")
    frame["opponent"] = frame.opponent_team.map(team_code).astype("string")
    frame["season"] = pd.to_numeric(frame.season, errors="coerce")
    frame["week"] = pd.to_numeric(frame.week, errors="coerce")
    keys = ["game_id", "season", "week", "team", "opponent"]
    identity = ["game_id", "team"] + (["player_id"] if kind == "player" else [])
    frame = frame.drop_duplicates().drop_duplicates(subset=identity, keep=False)
    numeric = [field for field in fields if field not in {"player_id", "player_display_name", "position_group"}]
    if kind == "team":
        numeric.append("fumbles_lost_total")
    for column in numeric:
        frame[column] = pd.to_numeric(frame[column], errors="coerce")
    return sides.merge(frame.drop(columns=["season_type", "opponent_team"]), on=keys, how="inner")


def team_box_scores(records, sides):
    box = matched_weekly(records, sides, "team")
    # nflverse stores sack losses as signed (nonpositive) yardage.
    valid_sacks = box.sack_yards_lost.le(0) & box.sacks_suffered.ge(0)
    box["net_pass"] = (box.passing_yards + box.sack_yards_lost).where(valid_sacks)
    box["total_yards"] = box.net_pass + box.rushing_yards
    box["yards_per_carry"] = box.rushing_yards / box.carries.where(box.carries.gt(0))
    pass_plays = box.attempts + box.sacks_suffered
    box["net_per_pass_play"] = box.net_pass / pass_plays.where(pass_plays.gt(0))
    box["turnovers"] = box.passing_interceptions + box.fumbles_lost_total
    return box


def team_game_log(sides, box, team, defense=False):
    games = sides[sides.team.eq(team)].copy()
    games["stat_team"] = games.opponent if defense else games.team
    fields = ["game_id", "team", "net_pass", "rushing_yards", "total_yards", "attempts", "carries",
              "sacks_suffered", "sack_yards_lost", "yards_per_carry", "net_per_pass_play", "turnovers"]
    return games.merge(box[fields].rename(columns={"team": "stat_team"}), on=["game_id", "stat_team"], how="left")


def team_game_epa(plays, team):
    if plays.empty:
        return {}
    offense = plays.loc[plays.posteam.eq(team)].groupby("game_id").epa.sum(min_count=1)
    defense = -plays.loc[plays.defteam.eq(team)].groupby("game_id").epa.sum(min_count=1)
    return {gid: (off, deff) for gid, off, deff in pd.concat([offense, defense], axis=1).itertuples()}


def prior_opponent_reference(sides, box, opponent, kickoff, defense):
    # From the selected team's perspective. Its opponent's own production is the
    # reference on defense, and the opponent's yards allowed is the reference on offense.
    prior = team_game_log(sides[sides.kickoff.lt(kickoff)], box, opponent, defense=not defense)
    values = prior[["net_pass", "rushing_yards", "total_yards"]]
    return values.mean().where(values.count().ge(3)), values.count()


def offensive_player_lines(records, sides):
    frame = matched_weekly(records, sides, "player")
    frame["opportunities"] = frame[["attempts", "sacks_suffered", "carries", "targets"]].sum(axis=1, min_count=1)
    return frame[frame.player_id.notna() & frame.position_group.isin(["QB", "RB", "WR", "TE"])
                 & frame.opportunities.gt(0)].sort_values("kickoff", ascending=False)


def player_samples(player, team_games):
    """Keep player activity and the team schedule as separate denominators."""
    recent_games = team_games.head(3)
    return player.head(3), recent_games, recent_games[~recent_games.game_id.isin(player.game_id)]


def opportunity_leaders(players, team_games):
    recent = players[players.game_id.isin(team_games.head(3).game_id)]
    leaders = {}
    for field in ("carries", "targets"):
        totals = recent.groupby("player_id")[field].sum(min_count=1)
        leaders[field] = totals[totals.gt(0)].nlargest(2)
    return leaders


def opportunity_share(player, team_box, field):
    """Pooled share across the same games, withheld when denominator coverage is missing."""
    if player.empty:
        return None
    joined = player[["game_id", "team", field]].merge(
        team_box[["game_id", "team", field]], on=["game_id", "team"], how="left", suffixes=("", "_team"))
    denominator = joined[f"{field}_team"]
    if not (denominator.notna() & joined[field].between(0, denominator)).all() or denominator.sum() <= 0:
        return None
    return joined[field].sum() / denominator.sum()
