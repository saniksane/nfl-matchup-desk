"""Compact team and player research panels."""
from html import escape

import pandas as pd
import streamlit as st

from .game_logs import opportunity_leaders, opportunity_share, player_samples, prior_opponent_reference, team_game_epa, team_game_log
from .availability import player_designation
from .teams import TEAMS
from .tendencies import opportunity


def display(value, precision=0):
    return f"{value:.{precision}f}" if pd.notna(value) else "—"


def game_label(row):
    opponent = f"{row.venue} {row.opponent}" if row.venue != "neutral" else f"vs {row.opponent} (N)"
    return f"Wk {int(row.week)} · {opponent}"


def log_table(headers, rows):
    headings = "".join(f'<th scope="col">{escape(label)}</th>' for label in headers)
    body = "".join("<tr>" + "".join(f"<td>{escape(str(cell))}</td>" for cell in row) + "</tr>" for row in rows)
    st.html(f'<table class="desk-log"><thead><tr>{headings}</tr></thead><tbody>{body}</tbody></table>')


def coverage(state, label):
    if state["error"]:
        st.warning(f"{label} could not refresh. {state['error']}")
    last = state["last_success"]
    if last:
        updated = pd.Timestamp(last).tz_convert("America/Toronto")
        if pd.Timestamp.now(tz="UTC") - updated > pd.Timedelta(hours=6):
            st.caption(f"Cached {label.lower()} updated {updated:%b %d, %I:%M %p %Z}.")


def team_log_panel(teams, sides, load_team_box, plays, key):
    st.markdown("#### Team game logs")
    if not sides.team.isin(teams).any():
        st.info("No completed games before this week's cutoff.")
        return
    state, box = load_team_box()
    coverage(state, "Weekly team stats")
    st.caption("Completed season games before the selected week. Pass yards are net of sacks. "
               "Positive game EPA favors the team on both sides. A dash means unavailable.")
    for team in teams:
        st.markdown(f"**{TEAMS[team]}**")
        if sides.team.eq(team).any():
            team_log(team, sides, box, plays, f"{key}_{team}")
        else:
            st.caption("No completed games before the cutoff.")


def team_log(team, sides, box, plays, key):
    offense = team_game_log(sides, box, team).set_index("game_id")
    defense = team_game_log(sides, box, team, defense=True).set_index("game_id")
    game_epa = team_game_epa(plays, team)
    body = []
    for gid, row in offense.iterrows():
        allowed = defense.loc[gid]
        metrics = [display(side[field]) for side in (row, allowed)
                   for field in ("net_pass", "rushing_yards", "total_yards", "sacks_suffered")]
        epa = game_epa.get(gid, (float("nan"), float("nan")))
        epa_cells = [f"{value:+.1f}" if pd.notna(value) else "—" for value in epa]
        cells = [f"{row.result} {row.score}", *metrics, *epa_cells]
        body.append(f'<tr><th scope="row">{escape(game_label(row))}</th>' +
                    "".join(f"<td>{escape(cell)}</td>" for cell in cells) + "</tr>")
    st.html('<div class="desk-log-scroll" role="region" aria-label="Team season game log" tabindex="0">'
            '<table class="desk-log desk-team-log"><colgroup span="2"></colgroup><colgroup span="4"></colgroup>'
            '<colgroup span="4"></colgroup><colgroup span="2"></colgroup><thead><tr>'
            '<th rowspan="2" scope="col">Game</th><th rowspan="2" scope="col">Result</th>'
            '<th colspan="4" scope="colgroup">Offense</th><th colspan="4" scope="colgroup">Defense</th>'
            '<th colspan="2" scope="colgroup">Expected points added</th></tr><tr>'
            '<th scope="col">Pass</th><th scope="col">Rush</th><th scope="col">Total</th><th scope="col">Sacks taken</th>'
            '<th scope="col">Pass</th><th scope="col">Rush</th><th scope="col">Total</th><th scope="col">Sacks made</th>'
            '<th scope="col">Offense</th><th scope="col">Defense</th></tr></thead>'
            f'<tbody>{"".join(body)}</tbody></table></div>')
    with st.expander(f"{team} game detail & opponent comparison"):
        labels = {gid: game_label(row) for gid, row in offense.iterrows()}
        gid = st.selectbox("Game detail", list(labels), format_func=labels.get, key=f"{key}_detail")
        for column, log, is_defense in zip(st.columns(2), (offense, defense), (False, True)):
            with column:
                team_game_detail(sides, box, plays, gid, log.loc[gid], is_defense)


def team_game_detail(sides, box, plays, gid, row, defense):
    st.markdown(f"**{'Defense' if defense else 'Offense'}**")
    action = "generated" if defense else "taken"
    attempts = "Attempts faced" if defense else "Attempts"
    st.write(f"**{attempts}** · {display(row.attempts)} passes · {display(row.carries)} rushes")
    st.write(f"**Sacks {action}** · {display(row.sacks_suffered)} for {display(-row.sack_yards_lost)} lost yards")
    st.write(f"**Efficiency** · {display(row.yards_per_carry, 1)} yards/carry · "
             f"{display(row.net_per_pass_play, 1)} net yards per pass attempt or sack")
    st.write(f"**Turnovers {'gained' if defense else 'lost'}** · {display(row.turnovers)}")
    fields = {"complete_pass", "passing_yards", "rushing_yards", "qb_scramble"}
    if fields.issubset(plays.columns):
        sample = plays[plays.game_id.eq(gid) & plays.posteam.eq(row.stat_team)]
        if not sample.empty:
            long_pass = sample.loc[sample.complete_pass.eq(1), "passing_yards"].max()
            long_run = sample.loc[sample.type.eq("rush") & sample.qb_scramble.eq(0), "rushing_yards"].max()
            scramble = sample.loc[sample.qb_scramble.eq(1), "rushing_yards"].max()
            st.write(f"**Longest gains** · {display(long_pass)} completed pass · "
                     f"{display(long_run)} designed run · {display(scramble)} QB scramble")
            st.caption("Longest gains use the EPA-eligible play feed.")
    average, counts = prior_opponent_reference(sides, box, row.opponent, row.kickoff, defense)
    st.markdown(f"**Against {row.opponent}’s pregame {'production' if defense else 'yards allowed'}**")
    compared = []
    for name, field in [("Pass", "net_pass"), ("Rush", "rushing_yards"), ("Total", "total_yards")]:
        if pd.notna(row[field]) and pd.notna(average[field]):
            delta = row[field] - average[field]
            compared.append((name, display(row[field]), display(average[field], 1), f"{delta:+.1f}", int(counts[field])))
    if compared:
        log_table(["Yards", "Actual", "Prior avg", "Change", "Games"], compared)
    else:
        st.caption("Comparison needs actual yardage and at least three covered opponent games before that kickoff.")


PLAYER_METRICS = {
    "QB": {"passing_yards": "Pass yds", "attempts": "Attempts", "passing_tds": "Pass TD"},
    "RB": {"rushing_yards": "Rush yds", "carries": "Carries", "rushing_tds": "Rush TD"},
    "WR": {"receiving_yards": "Rec yds", "targets": "Targets", "receptions": "Catches", "receiving_tds": "Rec TD"},
    "TE": {"receiving_yards": "Rec yds", "targets": "Targets", "receptions": "Catches", "receiving_tds": "Rec TD"},
}
RB_SUMMARY = {"carries": "Carries", "rushing_yards": "Rush yds", "targets": "Targets", "receiving_yards": "Rec yds"}


def player_view(state, players, sides, load_team_box, report_for, upcoming, stats, plays, complete):
    st.subheader("Player Research")
    coverage(state, "Weekly player stats")
    if players.empty:
        st.info("No recorded offensive player lines before the selected week.")
        return
    st.session_state["player_team"] = st.session_state.get("player_team_choice", "ARI")
    team = st.selectbox("Player team", list(TEAMS), format_func=TEAMS.get, key="player_team",
                        on_change=remember_player_team)
    st.session_state["player_team_choice"] = team
    eligible = players[players.team.eq(team)]
    if eligible.empty:
        st.info("No covered offensive player lines for this team before the selected week.")
        return
    workload = eligible.groupby("player_id").opportunities.sum().sort_values(ascending=False, kind="stable")
    latest = eligible.drop_duplicates("player_id").set_index("player_id")
    labels = {pid: f"{r.player_display_name if pd.notna(r.player_display_name) else pid} · {r.position_group}"
              for pid, r in latest.iterrows()}
    chosen = st.session_state.get(f"player_choice_{team}")
    widget = f"player_{team}"
    st.session_state[widget] = chosen if chosen in labels else workload.index[0]
    pid = st.selectbox("Offensive player", list(workload.index), format_func=labels.get, key=widget,
                       on_change=remember_player, args=(team,))
    player = eligible[eligible.player_id.eq(pid)]
    profile = latest.loc[pid]
    position = profile.position_group
    name = profile.player_display_name
    team_games = sides[sides.team.eq(team)]
    recent, recent_team, without_line = player_samples(player, team_games)
    scheduled = upcoming[upcoming.home_team.eq(team) | upcoming.away_team.eq(team)]
    game = next(scheduled.itertuples(), None)
    report = report_for(game) if game else None
    designation = player_designation(report, game.season, game.week, team, name) if report and pd.notna(name) else None
    name = name if pd.notna(name) else pid
    st.markdown(f"### {name}")
    st.caption(f"{TEAMS[team]} · {position} · Offensive line in {len(player)} of {len(team_games)} season team games" +
               (f" · NFL game designation: {designation}" if designation else ""))
    weeks = ", ".join(str(int(w)) for w in without_line.week)
    window = "Last team game" if len(recent_team) == 1 else f"Last {len(recent_team)} team games"
    st.caption(f"{window} · {len(recent_team) - len(without_line)} with a line" +
               (f" · No line in week(s) {weeks}. Participation is unknown." if weeks else "."))
    st.caption("Cards compare season and recent games with a recorded offensive line." +
               (" The recent sample has fewer than three games." if len(recent) < 3 else ""))
    metrics = PLAYER_METRICS[position]
    efficiency = {"QB": ("completions", "attempts", "Completion rate", True),
                  "RB": ("rushing_yards", "carries", "Yards per carry", False),
                  "WR": ("receptions", "targets", "Catch rate", True),
                  "TE": ("receptions", "targets", "Catch rate", True)}
    numerator, denominator, label, percent = efficiency[position]
    summary = RB_SUMMARY if position == "RB" else dict(list(metrics.items())[:2])
    averages = [(f"{label} / game", [display(sample[field].mean(skipna=False), 1) for sample in [player, recent]])
                for field, label in summary.items()]
    if position != "RB":
        averages.append((label, [ratio(sample, numerator, denominator, percent) for sample in [player, recent]]))
    cards = []
    for label, (season_value, recent_value) in averages:
        cards.append(f'<section class="desk-card"><div class="desk-label">{label}</div>'
                     f'<div class="desk-rank">{season_value}</div>'
                     f'<div class="desk-detail">Season · Last {len(recent)} with line: {recent_value}</div></section>')
    layout = " four" if position == "RB" else ""
    st.html(f'<div class="desk-player-summary{layout}">' + "".join(cards) + "</div>")
    prior = player.iloc[len(recent):]
    if len(recent) == 3 and len(prior) >= 3:
        role_fields = {"QB": ("attempts",), "RB": ("carries", "targets"), "WR": ("targets",), "TE": ("targets",)}
        changes = []
        for field in role_fields[position]:
            if recent[field].notna().all() and prior[field].notna().all():
                change = round(recent[field].mean() - prior[field].mean(), 1)
                changes.append(f"{change:+.1f} {field}/game" if change else f"{field} steady")
        if changes:
            st.caption("Recent usage vs. earlier games with a line · " + " · ".join(changes))
    if game:
        opponent_context(team, position, game, stats, plays, complete)
    st.markdown("#### Player game log")
    if position == "RB":
        if st.radio("Game log stats", ["Rushing", "Receiving"], horizontal=True, key="rb_player_log") == "Receiving":
            metrics = PLAYER_METRICS["WR"]
    elif position == "QB":
        if st.radio("Game log stats", ["Passing", "Rushing"], horizontal=True, key="qb_player_log") == "Rushing":
            metrics = PLAYER_METRICS["RB"]
        else:
            metrics = {"completions": "Cmp", **metrics}
    full = st.toggle("Full available season", key="player_full")
    shown = player if full else player.head(5)
    log_table(["Game / result", *metrics.values()],
              [[f"{game_label(r)} · {r.result} {r.score}", *[display(getattr(r, field)) for field in metrics]]
               for r in shown.itertuples()])
    if position == "QB":
        st.caption("Quarterback passing yards are gross. Sacks appear separately in usage details.")
    st.caption("Averages use games with a recorded offensive action for this team. Games without a line are omitted.")
    with st.expander("Usage & efficiency", key="player_usage", on_change="rerun") as panel:
        if panel.open:
            player_usage(position, player, recent, load_team_box)


def remember_player_team():
    st.session_state["player_team_choice"] = st.session_state["player_team"]


def remember_player(team):
    st.session_state[f"player_choice_{team}"] = st.session_state[f"player_{team}"]


def opponent_context(team, position, game, stats, plays, complete):
    opponent = game.away_team if team == game.home_team else game.home_team
    st.markdown(f"#### Upcoming opponent · {TEAMS[opponent]} · Week {game.week}")
    types = ("rush", "pass") if position == "RB" else ("pass",)
    volume = opportunity(plays[plays.defteam.eq(opponent)]) if not plays.empty else {}
    for kind in types:
        group = stats[stats.unit.eq("defense") & stats.type.eq(kind)]
        row = group[group.team.eq(opponent)]
        if row.empty:
            st.caption(f"No {kind} defense sample before the selected cutoff.")
            continue
        row = row.iloc[0]
        rank = f" #{int(row.epa_rank)}" if complete and len(group) == len(TEAMS) else ""
        field = "Designed runs/game" if kind == "rush" else "Dropbacks/game"
        st.write(f"**{kind.title()} defense{rank}** · {row.epa:+.3f} EPA allowed/play · "
                 f"{volume[field]:.1f} {field.lower()} faced across {volume['Games']} games")
    st.caption("Defense efficiency and the volume it faced describe different parts of the matchup. Stats use the selected pre-week cutoff.")


def opportunity_earners(teams, sides, load_players, open_player):
    with st.expander("Who gets the carries and targets?", key="opportunity_earners", on_change="rerun") as panel:
        if not panel.open:
            return
        state, players = load_players()
        coverage(state, "Weekly player stats")
        for column, team in zip(st.columns(2), teams):
            with column:
                team_games = sides[sides.team.eq(team)].head(3)
                sample = players[players.team.eq(team)]
                covered = team_games.game_id.isin(sample.game_id).sum()
                st.markdown(f"**{TEAMS[team]}**")
                st.caption(f"Recorded totals · {covered} of the last {len(team_games)} team games covered")
                labels = sample.drop_duplicates("player_id").set_index("player_id").player_display_name
                for field, leaders in opportunity_leaders(sample, team_games).items():
                    for pid, total in leaders.items():
                        name = labels.loc[pid] if pd.notna(labels.loc[pid]) else pid
                        st.button(f"{name} · {total:.0f} {field}", key=f"earner_{team}_{field}_{pid}",
                                  on_click=open_player, args=(team, pid))
                if not covered:
                    st.caption("No covered player games before this week.")


def player_usage(position, player, recent, load_team_box):
    if position == "QB":
        metrics = {"completions": "Completions", "passing_interceptions": "Interceptions",
                   "sacks_suffered": "Sacks taken", "carries": "Rush attempts", "rushing_yards": "Rush yards"}
    elif position == "RB":
        metrics = {"receptions": "Catches", "rushing_tds": "Rushing TD", "receiving_tds": "Receiving TD"}
    else:
        metrics = {"targets": "Targets", "receptions": "Catches", "receiving_tds": "Receiving TD"}
    rows = [(label, display(player[field].mean(skipna=False), 1), display(recent[field].mean(skipna=False), 1))
            for field, label in metrics.items()]
    if position == "RB":
        rows.append(("Yards per carry", *[ratio(sample, "rushing_yards", "carries", False) for sample in [player, recent]]))
    if position != "QB":
        state, box = load_team_box()
        coverage(state, "Weekly team stats")
        for field, label in ([("carries", "Team carry share")] if position == "RB" else []) + [("targets", "Team target share")]:
            shares = [opportunity_share(sample, box, field) for sample in [player, recent]]
            rows.append((label, *[f"{share:.0%}" if share is not None else "—" for share in shares]))
    log_table(["Usage", "Season", f"Last {len(recent)}"], rows)
    st.caption("Counts are per game with a recorded line. Team shares pool opportunities across those same games.")


def ratio(sample, numerator, denominator, percent):
    top = sample[numerator].sum(min_count=len(sample))
    bottom = sample[denominator].sum(min_count=len(sample))
    if pd.isna(top) or pd.isna(bottom) or bottom <= 0:
        return "—"
    return f"{top / bottom:.0%}" if percent else display(top / bottom, 1)
