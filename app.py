from datetime import datetime, timedelta
from functools import lru_cache
from pathlib import Path

import pandas as pd
import streamlit as st

from nfl_dashboard.analysis import (
    TORONTO, aggregate, current_week, eligible_plays, football_season,
    prepare_schedule, rest_days, week_cutoff,
)
from nfl_dashboard.availability import injury_snapshot, key_availability, normalized_name, workload_watch
from nfl_dashboard.feeds import FeedService, fetch_injuries, fetch_injury_history, fetch_pbp, fetch_schedule, fetch_weekly
from nfl_dashboard.game_logs import offensive_player_lines, schedule_sides, team_box_scores
from nfl_dashboard.logs_view import coverage, opportunity_earners, player_view, team_log_panel
from nfl_dashboard.odds import american, cache_name, comparison, fetch_odds, game_odds, load_api_key
from nfl_dashboard.storage import Store
from nfl_dashboard.teams import TEAMS
from nfl_dashboard.strength import strengths, diagnostics, matchup_summary
from nfl_dashboard.tendencies import efficiency_context, recent_comparison
from nfl_dashboard.rankings_view import rankings_view
from nfl_dashboard.research_view import form_change, matchup_insights, opportunity_summary, recent_panel, utilization_panel
from nfl_dashboard.visuals import injury_cards, install_styles, matchup_cards, sorted_injuries, unit_context

ROOT = Path(__file__).resolve().parent


@st.cache_resource
def storage(public=False):
    filename = "public-cache.sqlite3" if public else "dashboard.sqlite3"
    return Store(ROOT / "data" / filename)


def local_time(value):
    if not value or pd.isna(value):
        return "Never"
    return pd.Timestamp(value).tz_convert(TORONTO).strftime("%b %d, %I:%M %p %Z")


def status(label, state, minutes):
    st.caption(f"{label} · last successful fetch: {local_time(state['last_success'])}")
    if state["error"]:
        st.warning(f"{label}: {state['error']} Last attempt: {local_time(state['last_attempt'])}.")
    if state["last_success"] and pd.Timestamp.now(tz="UTC") - pd.Timestamp(state["last_success"]) > pd.Timedelta(minutes=minutes):
        st.caption(f"Cached data is over {minutes} minutes old.")


@st.cache_data(show_spinner=False, max_entries=12)
def calculate(pbp, schedule_records, cutoff):
    schedule = prepare_schedule(schedule_records)
    plays = eligible_plays(pbp, schedule, cutoff)
    stats = efficiency_context(plays, diagnostics(plays, aggregate(plays, schedule, cutoff)))
    recent = aggregate(plays, schedule, cutoff, recent=True)
    return stats, recent, recent_comparison(plays, schedule, cutoff, stats, recent), plays


@st.cache_data(show_spinner=False, max_entries=8)
def weekly_box_scores(records, sides):
    return team_box_scores(records, sides)


@st.cache_data(show_spinner=False, max_entries=8)
def weekly_player_lines(records, sides):
    return offensive_player_lines(records, sides)


def metrics_table(stats, offense, defense, show_ranks=True, show_adjusted=False, recent=None):
    rows = []
    for kind in ["pass", "rush"]:
        for team, unit in [(offense, "offense"), (defense, "defense")]:
            match = stats[stats.team.eq(team) & stats.unit.eq(unit) & stats.type.eq(kind)]
            if match.empty:
                rows.append({"Team / unit": f"{team} {kind} {unit}", "EPA/play": None})
                continue
            r = match.iloc[0]
            row = {"Team / unit": f"{team} {kind} {unit}", "EPA/play": round(r.epa, 3),
                   "Success %": round(100 * r.success_rate, 1), "Yards/play": round(r.yards, 2),
                   "Plays": int(r.plays), "Games": int(r.games)}
            if recent is not None:
                sample = recent[recent.team.eq(team) & recent.unit.eq(unit) & recent.type.eq(kind)]
                last = sample.iloc[0] if not sample.empty else None
                trend, change = form_change(r.epa, last.epa if last is not None else None,
                                            unit, last.games if last is not None else 0)
                row.update({"Trend": trend, "Recent Δ EPA (↑ better)": change})
            if show_ranks and stats[stats.unit.eq(unit) & stats.type.eq(kind)].team.nunique() == 32:
                row.update({"EPA rank": int(r.epa_rank), "Success rank": int(r.success_rank)})
                if show_adjusted and r.games >= 4:
                    row.update({"Adjusted rank": int(r.adjusted_rank), "Adjusted effect (↑ better)": round(r.adjusted_effect, 3)})
            rows.append(row)
    table = pd.DataFrame(rows)
    if "Trend" in table:
        front = ["Team / unit", "EPA/play", "Trend", "Recent Δ EPA (↑ better)"]
        table = table[front + [column for column in table if column not in front]]
    st.dataframe(table, hide_index=True, width="stretch")


def injury_panel(state, report, timing_note, teams, load_players, load_team_box):
    st.markdown("#### Game availability")
    st.caption("Game designation and practice participation are separate fields. Players without a game designation can still have a listed injury.")
    st.markdown("[Official NFL injury report](https://www.nfl.com/injuries/)")
    if not report:
        st.info(timing_note)
        return
    source_date = report.get("report_date") or "Not provided by source"
    captured_at = report.get("captured_at") or state["last_success"]
    st.caption(f"Week {report['week']} report · Source date: {source_date} · Fetched {local_time(captured_at)}")
    if timing_note:
        st.caption(timing_note)
    designations = {"out", "doubtful", "questionable"}
    workload = {}
    if any(r["team"] in teams and r["designation"].casefold() in designations for r in report["rows"]):
        player_state, players = load_players()
        team_state, box = load_team_box()
        coverage(player_state, "Weekly player stats")
        coverage(team_state, "Weekly team stats")
        for team in teams:
            workload[team] = {
                normalized_name(name): f"{share:.0%} of team {'pass attempts' if field == 'attempts' else field} · {games} recent games with a line"
                for name, _, _, field, share, games in key_availability(report, players, box, team)
            }
    for team in teams:
        st.markdown(f"**{TEAMS[team]}**")
        if team not in report["covered_teams"]:
            st.info(f"{team}: not checked; no recognizable team table in the report.")
            continue
        rows = sorted_injuries(r for r in report["rows"] if r["team"] == team)
        if not rows:
            st.info(f"{team}: no player rows found. Verify the source report.")
            continue
        concerns = []
        other = []
        for row in rows:
            if row["designation"].casefold() in designations:
                context = workload.get(team, {}).get(normalized_name(row["player"]))
                concerns.append({**row, "workload": context})
            else:
                other.append(row)
        if concerns:
            injury_cards(concerns)
        else:
            st.caption("No Out, Doubtful or Questionable designations in the available report.")
        if other:
            with st.expander(f"Other reported players · {team} · {len(other)}", expanded=not concerns):
                injury_cards(other)


def odds_panel(store, events, game):
    st.markdown("#### Sportsbook context")
    now = pd.Timestamp.now(tz="UTC")
    upcoming = game.kickoff > now and not game.completed
    if not upcoming:
        st.info("This game has started or finished. Current pregame odds and new manual entries are disabled.")
    rows = game_odds(events, game) if upcoming else []
    manual = store.manual_odds(game.game_id)
    rows += [{**r, "region": "Ontario", "source": "Manual"} for r in manual]
    if rows:
        df = comparison(rows, now=now, upcoming=upcoming)
        df["American"] = df.decimal.map(american)
        df["updated_at"] = df.updated_at.map(lambda value: local_time(value) if pd.notna(value) else "Unknown")
        df["market"] = df.market.map({"h2h": "Moneyline", "spreads": "Spread", "totals": "Total"})
        df["observation_status"] = df.observation_status.where(~df.best_ontario, "Best recent ON · " + df.observation_status.str.lower())
        df = df.rename(columns={"book": "Book", "region": "Region", "market": "Market", "selection": "Selection",
                                "line": "Line", "decimal": "Decimal", "updated_at": "Updated",
                                "source": "Source", "observation_status": "Observation"})
        columns = ["Book", "Observation", "Market", "Selection", "Line", "Decimal", "American", "Region", "Updated", "Source"]
        st.dataframe(df[columns], hide_index=True, width="stretch")
        st.caption("Best recent ON compares observations within 15 minutes on identical selections and lines. Check the sportsbook for current availability.")
    else:
        st.info("No odds saved for this game. Matchup analysis works without an API key.")
    st.markdown("[Sportsbook Review](https://www.sportsbookreview.com/betting-odds/nfl-football/) · [Covers](https://www.covers.com/sport/football/nfl/odds)")
    if upcoming:
        with st.expander("Enter an Ontario price"):
            book = st.selectbox("Sportsbook", ["FanDuel", "DraftKings", "PointsBet", "Sports Interaction", "bet365", "Other"], key=f"book_{game.game_id}")
            if book == "Other":
                book = st.text_input("Sportsbook name", key=f"custom_{game.game_id}")
            market = st.selectbox("Market", ["h2h", "spreads", "totals"],
                                  format_func=lambda x: {"h2h": "Moneyline", "spreads": "Spread", "totals": "Total"}[x], key=f"market_{game.game_id}")
            selection = st.selectbox("Selection", ["Over", "Under"] if market == "totals" else [game.away_team, game.home_team], key=f"selection_{game.game_id}_{market}")
            with st.form(f"manual_{game.game_id}"):
                line = st.number_input("Points line (signed from the selected team's perspective)", value=0.0 if market != "totals" else 44.5,
                                       step=0.5, disabled=market == "h2h")
                fmt = st.radio("Price format", ["Decimal", "American"], horizontal=True)
                value = st.number_input("Price (decimal > 1, or American ≤ -100 / ≥ +100)", value=1.91, step=0.01, format="%.2f")
                if st.form_submit_button("Save price"):
                    try:
                        if fmt == "American":
                            if abs(value) < 100 or value != int(value):
                                raise ValueError("American odds must be whole numbers of at least +100 or at most -100.")
                            value = 1 + (value / 100 if value > 0 else 100 / abs(value))
                        store.add_odds(game.game_id, book, market, selection, None if market == "h2h" else line, value)
                        st.rerun()
                    except ValueError as exc:
                        st.error(str(exc))
    if manual:
        with st.expander("Remove a manual observation"):
            row_id = st.selectbox("Saved observation", [r["id"] for r in manual], key=f"delete_{game.game_id}",
                                  format_func=lambda x: next(f"{r['book']} · {r['selection']} {r['line'] if r['line'] is not None else ''} · {r['decimal']:.3f}" for r in manual if r["id"] == x))
            if st.button("Remove price", key=f"remove_{game.game_id}"):
                store.delete_odds(row_id, game.game_id)
                st.rerun()


def odds_sidebar(store, service):
    key = load_api_key(ROOT)
    odds_state = store.feed(cache_name(key)) if key else {"payload": None, "last_success": None, "last_attempt": None, "error": None}
    with st.sidebar:
        st.divider()
        st.subheader("Optional odds")
        st.caption("Ontario: available PointsBet, Sports Interaction and other supported feeds. FanDuel / DraftKings API feeds are US references. Enter unsupported Ontario offers manually.")
        if not key:
            st.info("No odds key configured. Copy .env.example to .env and add your key, then reload.")
        if st.button("Refresh pregame odds", disabled=not key, width="stretch"):
            with st.spinner("Fetching sportsbook prices…"):
                odds_state = service.refresh(cache_name(key), lambda: fetch_odds(key), ttl=timedelta(minutes=15))
        st.caption("Only fetched on request; a successful response is cached for 15 minutes. Free-plan coverage varies by book.")
        if odds_state["payload"]:
            q = odds_state["payload"]["quota"]
            st.caption(f"Credits remaining: {q['remaining']} · used: {q['used']} · last request: {q['last_cost']}")
        st.link_button("Get an optional API key", "https://the-odds-api.com/")
    return odds_state


def main(public=False):
    st.set_page_config(page_title="NFL Matchup Desk", page_icon="🏈", layout="wide")
    install_styles()
    store = storage(public)
    service = FeedService(store)
    st.title("NFL Matchup Desk")
    destination = st.radio("Research view", ["Matchup Desk", "League Rankings", "Player Research"], horizontal=True,
                           label_visibility="collapsed", key="destination")
    with st.sidebar:
        st.header("NFL research" if public else "Your research desk")
        season = st.number_input("Season", min_value=1999, max_value=football_season() + 1, value=football_season(), step=1)
        refresh = not public and st.button("Refresh stats & injuries", width="stretch")
        research_controls = st.container()
    with st.spinner("Checking schedules, statistics, and injury reports…"):
        schedule_state = service.refresh(f"schedule_{season}", lambda: fetch_schedule(season), force=refresh)
        pbp_state = service.refresh(f"pbp_{season}", lambda: fetch_pbp(season), force=refresh)
        injury_state = service.refresh("injuries", fetch_injuries, force=refresh)
    feeds = [("Schedule · nflverse", schedule_state, 360), ("Play-by-play · nflverse", pbp_state, 360),
             ("Injuries · NFL.com", injury_state, 360)]
    if not public:
        odds_state = odds_sidebar(store, service)
        feeds.append(("Odds · The Odds API", odds_state, 15))
    with st.sidebar.expander("Data status & sources", expanded=not bool(schedule_state["payload"])):
        for label, state, minutes in feeds:
            status(label, state, minutes)
        st.markdown("[nflverse update schedule](https://nflreadr.nflverse.com/articles/nflverse_data_schedule.html) · [NFL team stats](https://www.nfl.com/stats/team-stats/)")
        if not public:
            st.markdown("[Odds coverage](https://the-odds-api.com/sports-odds-data/bookmaker-apis.html)")
    if any(state["error"] for _, state, _ in feeds):
        st.warning("One or more feeds could not refresh. See Data status for the last successful update.")
    now = pd.Timestamp.now(tz="UTC")
    stale = [label for label, state in [("schedule", schedule_state), ("play-by-play", pbp_state), ("injuries", injury_state)]
             if state["last_success"] and now - pd.Timestamp(state["last_success"]) > pd.Timedelta(hours=6)]
    if stale:
        st.warning("Cached data is over six hours old for " + ", ".join(stale) + ".")
    if not schedule_state["payload"]:
        st.info(f"No schedule is available for {season}. Try again later or select an earlier season.")
        return
    schedule = prepare_schedule(schedule_state["payload"])
    weeks = sorted(schedule.week.astype(int).unique().tolist())
    with research_controls:
        week = st.selectbox("NFL week", weeks, index=weeks.index(current_week(schedule)))
        team = st.selectbox("Team filter", ["All teams"] + list(TEAMS), format_func=lambda t: TEAMS.get(t, t),
                            help="Applies to the matchup slate and shortlist.")
        basis = st.selectbox("Strength display", ["epa", "blend"], format_func=lambda b: "EPA baseline" if b == "epa" else "EPA + consistency · experimental")
    cutoff = week_cutoff(schedule, week)
    games = schedule[schedule.week.eq(week)]
    st.caption(f"{season} · Week {week} · Stats through {local_time(cutoff.isoformat())}, before the first kickoff. Week {week} results are excluded.")
    sides = schedule_sides(schedule, cutoff)

    @lru_cache(maxsize=1)
    def load_team_box():
        state = service.refresh(f"weekly_team_{season}", lambda: fetch_weekly("team", season), force=refresh)
        return state, weekly_box_scores(state["payload"] or [], sides)

    @lru_cache(maxsize=1)
    def load_players():
        state = service.refresh(f"weekly_player_{season}", lambda: fetch_weekly("player", season), force=refresh)
        return state, weekly_player_lines(state["payload"] or [], sides)

    stats, recent, form, plays = calculate(pbp_state["payload"] or [], schedule_state["payload"], cutoff)
    stats = strengths(stats, basis)
    has_coverage_fields = {"game_end", "two_point_attempt"}.issubset(plays.columns)
    if not plays.empty and not has_coverage_fields:
        st.info("Older play-by-play cache: refresh stats to enable the updated play filters, coverage check and all matchup context.")
    complete_ids = set(schedule.loc[schedule.completed & schedule.kickoff.lt(cutoff), "game_id"])
    missing = complete_ids - (set(plays.game_id) if not plays.empty else set())
    if stats.empty:
        st.info("No eligible statistics are available before this week. You can still browse scheduled games.")
    if missing:
        st.warning(f"Play-by-play is missing or incomplete for {len(missing)} completed game(s) before this week. Statistics and ranks are incomplete; refresh after nflverse updates.")
    adjusted = not missing and has_coverage_fields

    def snapshot(game):
        return injury_snapshot(injury_state, int(game.season), int(game.week),
                               game.kickoff if game.time_known else pd.NaT, now)

    if destination == "Player Research":
        st.button("Back to matchup", on_click=back_to_matchup)
        player_state, players = load_players()
        upcoming = schedule[~schedule.completed & schedule.time_known & schedule.kickoff.gt(now) & schedule.week.ge(week)]
        player_view(player_state, players, sides, load_team_box, lambda game: snapshot(game)[0],
                    upcoming, stats, plays, not missing)
        return
    if destination == "League Rankings":
        rankings_view(stats, recent, form, plays, schedule, cutoff, basis, adjusted, sides, load_team_box)
        return
    if team != "All teams":
        games = games[games.home_team.eq(team) | games.away_team.eq(team)]
    all_signals = []
    for game in games.itertuples():
        for off, deff in [(game.away_team, game.home_team), (game.home_team, game.away_team)]:
            for kind in ["pass", "rush"]:
                summary = matchup_summary(stats, off, deff, kind)
                if (not missing and summary and summary["complete"] and min(summary["off"].games, summary["def"].games) >= 4
                        and summary["gap"] >= 20 and summary["off"].strength >= 60 and summary["def"].strength <= 40):
                    all_signals.append({**summary, "game_id": game.game_id})
    all_signals.sort(key=lambda s: s["gap"], reverse=True)
    with st.expander(f"Week shortlist · {len(all_signals)} profiles"):
        a, b, c = st.columns(3)
        a.metric("Games this week", len(games))
        b.metric("Matchup signals", len(all_signals))
        c.metric("Teams with statistics", stats.team.nunique() if not stats.empty else 0)
        if not all_signals:
            st.caption("No clear strong-offense / weaker-defense profiles in the available data. Explore any matchup below.")
        else:
            st.caption(f"Showing {min(3, len(all_signals))} of {len(all_signals)} qualifying profiles, ordered by percentile gap.")
        for col, signal in zip(st.columns(min(3, len(all_signals))) if all_signals else [], all_signals[:3]):
            with col.container(border=True):
                st.caption("PASSING" if signal["type"] == "pass" else "RUSHING")
                st.markdown(f"### {signal['offense']} vs {signal['defense']}")
                st.write(f"Offense {signal['off'].strength:.0f} / defense {signal['def'].strength:.0f} league percentile")
                st.caption(" · ".join(signal["cautions"]) or "Compare injuries and the available price before drawing conclusions.")
                if st.button("Explore matchup", key=f"explore_{signal['game_id']}_{signal['offense']}_{signal['type']}"):
                    st.session_state["selected_matchup"] = signal["game_id"]
        st.caption("These profiles compare league standing. The percentile gap is not a projected score margin.")
    if games.empty:
        st.info("No scheduled matchup for this team in the selected week.")
        return
    ids = games.game_id.tolist()
    if st.session_state.get("selected_matchup") not in ids:
        upcoming = games[~games.completed & games.kickoff.gt(pd.Timestamp.now(tz="UTC"))]
        st.session_state["selected_matchup"] = ids[0] if upcoming.empty else upcoming.iloc[0].game_id
    labels = {g.game_id: f"{g.away_team} at {g.home_team} | {local_time(g.kickoff.isoformat()) if g.time_known else 'Kickoff TBD'}" for g in games.itertuples()}
    def remember_game():
        st.session_state["selected_matchup"] = st.session_state["_matchup_picker"]

    st.session_state["_matchup_picker"] = st.session_state["selected_matchup"]
    selected_id = st.selectbox("Explore a game", ids, format_func=labels.get, key="_matchup_picker",
                               on_change=remember_game)
    game = next(g for g in games.itertuples() if g.game_id == selected_id)
    teams = (game.away_team, game.home_team)
    report, timing_note = snapshot(game)
    state = "Final" if game.completed else ("Started / awaiting result" if game.kickoff <= now else "Upcoming")
    neutral = getattr(game, "location", "Home") == "Neutral"
    joiner = "vs." if neutral else "at"
    st.subheader(f"{TEAMS[teams[0]]} {joiner} {TEAMS[teams[1]]}")
    timing = local_time(game.kickoff.isoformat()) if game.time_known else "Kickoff TBD"
    rest = [(team, rest_days(schedule, team, game)) for team in teams]
    rest_text = " / ".join(f"{team} {days} days" for team, days in rest if days is not None)
    st.caption(f"{state} · {timing}" + (" · Neutral site" if neutral else "") +
               (f" · Rest: {rest_text}" if rest_text else ""))
    labels = ["Overview", "Game logs", "Form & opportunity", "Injuries"]
    if not public:
        labels.append("Odds & notes")
    overview, logs, trends, injuries, *additional = st.tabs([*labels, "Details"])
    with overview:
        st.caption("Rank 1 is strongest. Cards compare league standing. " +
                   ("Experimental blended display." if basis == "blend" else "Rankings use EPA per play."))
        comparisons = matchup_cards(stats, teams, complete_coverage=not missing, show_adjusted=adjusted)
        opportunity_summary(plays, teams)
        matchup_insights(comparisons, form, teams, adjusted)
        opportunity_earners(teams, sides, load_players, open_player_research)
    with logs:
        team_log_panel(teams, sides, load_team_box, plays, "matchup")
    with trends:
        recent_panel(form, teams, adjusted, stats, ranks_complete=not missing)
        with st.expander("Play-calling and historical volume"):
            utilization_panel(plays, schedule, cutoff, game, adjusted)
        for col, code in zip(st.columns(2), teams):
            col.button(f"Research {code} players", key=f"open_players_{code}", on_click=open_player_research, args=(code,))
    with injuries:
        injury_panel(injury_state, report, timing_note, teams, load_players, load_team_box)
        if (game.time_known and game.kickoff > now and not game.completed and report
                and any(r["team"] in teams and r["designation"].casefold() == "questionable" for r in report["rows"])):
            with st.expander("Workload to monitor", key="workload_watch", on_change="rerun") as panel:
                if panel.open:
                    archive = service.refresh(f"injury_history_{season}", lambda: fetch_injury_history(season), force=refresh)
                    player_state, players = load_players()
                    team_state, box = load_team_box()
                    for feed, label in [(archive, "Injury archive"), (player_state, "Weekly player stats"), (team_state, "Weekly team stats")]:
                        coverage(feed, label)
                    notices = workload_watch(report, archive["payload"], players, sides, box, teams, season, week)
                    for notice in notices:
                        weeks = " and ".join(str(w) for w in notice["weeks"])
                        st.write(f"**{notice['name']} · {notice['team']}** is Questionable. The injury archive lists "
                                 f"the player as Out in weeks {weeks}. Earlier share: {notice['share']:.0%} of team "
                                 f"{notice['metric']} across three recorded games.")
                    if notices:
                        st.caption("Check final availability. The earlier share describes past usage.")
                    else:
                        st.caption("No documented case met the availability and prior workload requirements.")
    if not public:
        with additional[0]:
            with st.form(f"notes_{game.game_id}"):
                note = st.text_area("Your matchup notes", value=store.note(game.game_id))
                if st.form_submit_button("Save notes"):
                    store.save_note(game.game_id, note)
                    st.success("Notes saved on this computer.")
            events = odds_state["payload"]["events"] if odds_state["payload"] else []
            odds_panel(store, events, game)
    with additional[-1]:
        detail_panel(stats, recent, game, not missing, has_coverage_fields)


def open_player_research(team, player_id=None):
    st.session_state["player_team_choice"] = team
    if player_id is not None:
        st.session_state[f"player_choice_{team}"] = player_id
    st.session_state["destination"] = "Player Research"


def back_to_matchup():
    st.session_state["destination"] = "Matchup Desk"


def detail_panel(stats, recent, game, complete, has_coverage_fields):
    with st.expander("Why EPA and success rate can tell different stories"):
        st.write("EPA measures how much a play changed the offense’s expected scoring value. Success rate is "
                 "the share of plays with positive EPA. A small gain and a touchdown can each count as one success, "
                 "but the touchdown can contribute much more EPA.")
        st.write("A defense can stop most runs yet give up enough on a few long gains to have worse EPA. "
                 "Lower EPA allowed and a lower opponent success rate are both better. Rank 1 is strongest.")
        left, right = st.columns(2)
        with left:
            unit_context(stats, game.away_team, complete)
        with right:
            unit_context(stats, game.home_team, complete)
        st.caption("Explosive gains are 20+ yards on a dropback or 10+ on a designed run. Competitive plays "
                   "use 20–80% pre-play win probability outside the last two minutes of each half.")
    with st.expander("Detailed statistics & recent form", expanded=True):
        season_tab, recent_tab = st.tabs(["Season baseline", "Last 3 completed games"])
        for tab, frame in [(season_tab, stats), (recent_tab, recent)]:
            with tab:
                st.caption("Lower raw EPA and success allowed are better on defense. Adjusted effect is a fitted "
                           "unit contribution relative to the model baseline, in EPA/play. Higher adjusted effect "
                           "is better on both sides. Trend compares three covered games with the season baseline.")
                for off, deff in [(game.away_team, game.home_team), (game.home_team, game.away_team)]:
                    st.markdown(f"**{off} offense → {deff} defense**")
                    metrics_table(frame, off, deff, show_ranks=complete and frame is stats,
                                  show_adjusted=frame is stats and has_coverage_fields,
                                  recent=recent if frame is stats else None)
                selected = frame[frame.team.isin([game.away_team, game.home_team])]
                if not selected.empty and selected.games.min() < 4:
                    st.warning("Small sample: fewer than four games in at least one category.")
    with st.expander("Methodology & limitations"):
        st.markdown("""
**Ranks compare units across the league.** EPA is the default strength measure.
The optional experimental blend uses two-thirds standardized EPA and one-third standardized
success rate within the same unit/category. Neither is a calibrated betting model.
Equal units share the midpoint of their tied league positions; identical leagues show 50.

**EPA/play** is the mean change in expected points. **Success** means EPA greater than zero.
Defense numbers measure what was allowed. Kneels, spikes, two-point tries, nullified plays, and missing-EPA
plays are excluded. Sacks and scrambles belong to passing; yards therefore differ from
standard gross passing/rushing totals. Opponent adjustment is separately labeled context.

Shortlist profiles require all 32 offenses and defenses, an offense at or above the 60th
percentile, a defense at or below the 40th, a gap of at least 20 percentile points, and four
games of coverage for both units.
These are navigation heuristics, not statistically validated betting thresholds.
A 25-point difference between EPA and success percentiles triggers a disagreement note.
Missing games and small samples reduce confidence; they are not evidence of a strong unit.

Competitive-game splits are descriptive sensitivity checks. Win probability is itself modeled,
and restricting to competitive situations changes the sample. More rushing may reflect
opponent choice, game state, or other factors; the dashboard does not infer why it happened.
Recent form uses each team's last three completed games before the selected week's first kickoff.
Injuries are current-week reports, not historical snapshots.
        """)


if __name__ == "__main__":
    main()
