"""Documented workload context for a possible change in availability."""
import unicodedata

import pandas as pd

from .game_logs import opportunity_share
from .teams import team_code


def player_designation(report, season, week, team, name):
    if not report or (report["season"], report["week"]) != (season, week):
        return None

    def normalized(value):
        return "".join(c for c in unicodedata.normalize("NFKD", value).casefold() if c.isalnum())

    matches = [row for row in report["rows"] if row["team"] == team and normalized(row["player"]) == normalized(name)]
    return matches[0]["designation"] if len(matches) == 1 else None


def workload_watch(report, archive, players, sides, team_box, teams, season, week):
    """Require two documented Out reports and an explicit current Questionable."""
    if not archive or players.empty or not report or (report["season"], report["week"]) != (season, week):
        return []
    history = pd.DataFrame(archive)
    history = history[history.season.eq(season) & history.season_type.eq("REG")].copy()
    history["team"] = history.team.map(team_code)
    latest = players.drop_duplicates(["team", "player_id"])
    notices = []
    for team in teams:
        missed = sides[sides.team.eq(team)].head(2)
        if len(missed) < 2 or not missed.game_id.isin(team_box.loc[team_box.team.eq(team), "game_id"]).all():
            continue
        for row in latest[latest.team.eq(team) & latest.position_group.isin(["RB", "WR", "TE"])].itertuples():
            name = row.player_display_name
            if pd.isna(name) or (player_designation(report, season, week, team, name) or "").casefold() != "questionable":
                continue
            if latest[latest.team.eq(team)].player_display_name.eq(name).sum() != 1:
                continue
            candidate = players[players.team.eq(team) & players.player_id.eq(row.player_id)]
            if candidate.game_id.isin(missed.game_id).any():
                continue
            prior_reports = history[history.team.eq(team) & history.gsis_id.eq(row.player_id) & history.week.isin(missed.week)]
            out = prior_reports.report_status.fillna("").str.casefold().eq("out")
            documented = out & prior_reports.report_primary_injury.fillna("").str.strip().ne("")
            if not out.all() or prior_reports.loc[documented, "week"].nunique() != 2:
                continue
            previous = candidate[candidate.kickoff.lt(missed.kickoff.min())].head(3)
            if len(previous) != 3:
                continue
            metric, threshold = ("carries", .25) if row.position_group == "RB" else ("targets", .18)
            share = opportunity_share(previous, team_box, metric)
            if share is not None and share >= threshold:
                notices.append({"name": name, "team": team, "metric": metric, "share": share,
                                "weeks": sorted(int(w) for w in missed.week)})
    return notices
