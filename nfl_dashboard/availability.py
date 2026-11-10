"""Documented workload context for a possible change in availability."""
import unicodedata

import pandas as pd

from .game_logs import opportunity_share
from .teams import team_code


def injury_snapshot(state, season, week, kickoff, now):
    """Return a report only when its identity and timing support the view."""
    report = state["payload"]
    if not report or (report["season"], report["week"]) != (season, week):
        return None, "Not checked for this season/week. A matching official report is unavailable."
    fetched = pd.to_datetime(state["last_success"], utc=True, errors="coerce")
    source = pd.to_datetime(report.get("report_date"), utc=True, errors="coerce")
    if pd.isna(kickoff):
        return None, "Injury timing could not be verified because kickoff is unknown."
    if kickoff <= now:
        captured = pd.to_datetime(report.get("captured_at"), utc=True, errors="coerce")
        if pd.isna(captured) or captured >= kickoff or (pd.notna(source) and source >= kickoff):
            return None, "No verified pregame snapshot. The cached report may include information after kickoff."
        return report, "Pregame snapshot captured before kickoff."
    if (state["error"] or pd.isna(fetched) or fetched > now or now - fetched > pd.Timedelta(hours=6)
            or (pd.notna(source) and source > now)):
        return None, "A fresh official report is unavailable. Check the NFL report for current availability."
    return report, None


def normalized_name(value):
    return "".join(c for c in unicodedata.normalize("NFKD", value).casefold() if c.isalnum())


def player_designation(report, season, week, team, name):
    if not report or (report["season"], report["week"]) != (season, week):
        return None
    target = normalized_name(name)
    matches = [row for row in report["rows"] if row["team"] == team and normalized_name(row["player"]) == target]
    return matches[0]["designation"] if len(matches) == 1 else None


def key_availability(report, players, team_box, team):
    """Find designated players with an observable offensive role."""
    roles = {"QB": ("attempts", .50), "RB": ("carries", .25),
             "WR": ("targets", .18), "TE": ("targets", .18)}
    team_players = players[players.team.eq(team)]
    latest = team_players.drop_duplicates("player_id")
    names = latest.player_display_name.dropna().map(normalized_name).value_counts()
    results = []
    for row in latest.itertuples():
        name = row.player_display_name
        if pd.isna(name) or names.get(normalized_name(name)) != 1:
            continue
        designation = player_designation(report, report["season"], report["week"], team, name)
        if (designation or "").casefold() not in {"out", "doubtful", "questionable"}:
            continue
        field, threshold = roles[row.position_group]
        recent = team_players[team_players.player_id.eq(row.player_id)].head(3)
        share = opportunity_share(recent, team_box, field)
        if len(recent) >= 2 and share is not None and share >= threshold:
            results.append((name, row.position_group, designation, field, share, len(recent)))
    severity = {"out": 0, "doubtful": 1, "questionable": 2}
    return sorted(results, key=lambda row: (row[1] != "QB", severity[row[2].casefold()], -row[4]))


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
