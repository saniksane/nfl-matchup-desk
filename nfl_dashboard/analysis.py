from datetime import datetime
from zoneinfo import ZoneInfo

import pandas as pd

from .teams import TEAMS, team_code

TORONTO = ZoneInfo("America/Toronto")
METRICS = ["team", "unit", "type", "plays", "games", "epa", "success_rate", "yards",
           "epa_rank", "success_rank", "yards_rank"]


def football_season(now=None):
    now = now or datetime.now(TORONTO)
    return now.year if now.month >= 3 else now.year - 1


def prepare_schedule(records):
    df = pd.DataFrame(records).copy()
    if df.empty:
        return df
    required = {"game_id", "season", "week", "gameday", "gametime", "home_team", "away_team",
                "home_score", "away_score", "game_type"}
    if not required.issubset(df.columns):
        raise ValueError("Schedule columns changed; cached schedule was retained.")
    df = df[df.game_type.eq("REG")].copy()
    for col in ["season", "week", "home_score", "away_score"]:
        df[col] = pd.to_numeric(df[col], errors="coerce")
    for col in ["home_team", "away_team"]:
        df[col] = df[col].map(team_code)
    df["time_known"] = df.gametime.fillna("").str.match(r"^\d{2}:\d{2}$")
    clock = df.gametime.where(df.time_known, "23:59")
    local = pd.to_datetime(df.gameday.astype(str) + " " + clock, errors="coerce")
    df["kickoff"] = local.dt.tz_localize(TORONTO, ambiguous="NaT", nonexistent="shift_forward").dt.tz_convert("UTC")
    df["completed"] = df.home_score.notna() & df.away_score.notna()
    return df.dropna(subset=["home_team", "away_team", "kickoff", "week"]).sort_values("kickoff")


def current_week(schedule, now=None):
    if schedule.empty:
        return 1
    now = pd.Timestamp(now or datetime.now(TORONTO))
    upcoming = schedule[~schedule.completed & schedule.kickoff.gt(now)]
    if not upcoming.empty:
        return int(upcoming.iloc[0].week)
    underway = schedule[~schedule.completed & schedule.kickoff.le(now)
                        & schedule.kickoff.ge(now - pd.Timedelta(hours=8))]
    if not underway.empty:
        return int(underway.iloc[-1].week)
    return int(schedule.iloc[-1].week)


def week_cutoff(schedule, week):
    return schedule.loc[schedule.week.eq(week), "kickoff"].min()


def eligible_plays(records, schedule, cutoff):
    df = pd.DataFrame(records).copy()
    if df.empty:
        return df
    required = {"game_id", "posteam", "defteam", "epa", "yards_gained", "qb_dropback",
                "rush_attempt", "qb_kneel", "qb_spike", "play_type"}
    if not required.issubset(df.columns):
        raise ValueError("Play-by-play columns changed; a compatible feed is required.")
    complete = schedule[schedule.completed & schedule.kickoff.lt(cutoff)]
    game_ids = complete.game_id
    if "game_end" in df:
        # Scores in the schedule alone do not establish complete play coverage.
        game_ids = game_ids[game_ids.isin(df.loc[df.game_end.eq(True), "game_id"])]
    df = df[df.game_id.isin(game_ids)].copy()
    for col in ["posteam", "defteam"]:
        df[col] = df[col].map(team_code)
    for col in ["epa", "yards_gained", "qb_dropback", "rush_attempt", "qb_kneel", "qb_spike"]:
        df[col] = pd.to_numeric(df[col], errors="coerce")
    valid = (~df.qb_kneel.eq(1) & ~df.qb_spike.eq(1) & ~df.play_type.eq("no_play")
             & df.epa.notna() & df.posteam.notna() & df.defteam.notna())
    for flag in ["no_play", "two_point_attempt"]:
        if flag in df:
            valid &= ~pd.to_numeric(df[flag], errors="coerce").eq(1)
    df = df[valid & (df.qb_dropback.eq(1) | df.rush_attempt.eq(1))].copy()
    df["type"] = "rush"
    df.loc[df.qb_dropback.eq(1), "type"] = "pass"
    df["success"] = df.epa.gt(0).astype(float)
    return df


def recent_membership(schedule, cutoff, key):
    games = schedule[schedule.completed & schedule.kickoff.lt(cutoff)].sort_values("kickoff")
    # Keep zero-play/missing-PBP games in the selection; never substitute older ones.
    memberships = []
    for team in TEAMS:
        ids = games.loc[games.home_team.eq(team) | games.away_team.eq(team), "game_id"].tail(3)
        memberships.extend((team, game_id) for game_id in ids)
    return pd.DataFrame(memberships, columns=[key, "game_id"])


def aggregate(plays, schedule, cutoff, recent=False, overall=False):
    if plays.empty:
        return pd.DataFrame(columns=METRICS)
    if overall:
        plays = plays.assign(type="overall")
    frames = []
    for unit, key in [("offense", "posteam"), ("defense", "defteam")]:
        selected = plays
        if recent:
            selected = plays.merge(recent_membership(schedule, cutoff, key), on=[key, "game_id"])
        part = selected.groupby([key, "type"]).agg(
            plays=("epa", "size"), games=("game_id", "nunique"), epa=("epa", "mean"),
            success_rate=("success", "mean"), yards=("yards_gained", "mean")
        ).reset_index().rename(columns={key: "team"})
        part["unit"] = unit
        for metric, rank_name in [("epa", "epa_rank"), ("success_rate", "success_rank"), ("yards", "yards_rank")]:
            # Defensive numbers measure what was allowed: lower is better.
            part[rank_name] = part.groupby("type")[metric].rank(ascending=unit == "defense", method="min")
        frames.append(part)
    return pd.concat(frames, ignore_index=True)[METRICS]


def rest_days(schedule, team, game):
    previous = schedule[schedule.completed & schedule.kickoff.lt(game.kickoff)
                        & (schedule.home_team.eq(team) | schedule.away_team.eq(team))]
    if previous.empty:
        return None
    return (game.kickoff.tz_convert(TORONTO).date() - previous.iloc[-1].kickoff.tz_convert(TORONTO).date()).days
