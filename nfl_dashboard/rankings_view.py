"""League exploration using the same pre-week data as the Matchup Desk."""

import pandas as pd
import streamlit as st

from .analysis import aggregate, recent_membership
from .logs_view import team_log_panel
from .research_view import form_change, recent_panel
from .strength import disagreement, strengths
from .teams import TEAMS
from .tendencies import opportunity
from .visuals import UNIT_LABELS, league_epa

RANKING_UNITS = {
    ("offense", "overall"): "Overall offense", ("defense", "overall"): "Overall defense",
    ("offense", "pass"): "Pass offense", ("offense", "rush"): "Rush offense",
    ("defense", "pass"): "Pass defense", ("defense", "rush"): "Rush defense",
}


def league_table(stats, recent, plays, unit, kind, window, adjusted_available):
    season = window == "Season"
    source = stats if season else recent
    group = source[source.unit.eq(unit) & source.type.eq(kind)]
    allowed = unit == "defense"
    suffix = " allowed" if allowed else ""
    columns = {"epa": f"EPA/play{suffix}", "success_rate": f"Success %{suffix}",
               "plays": "Plays", "games": "Games"}
    fields = ["team", *columns]
    if season:
        fields += ["strength_rank"]
        if kind != "overall":
            fields += ["explosive_rate", "adjusted_rank"]
    table = pd.DataFrame({"team": list(TEAMS), "Team": list(TEAMS.values())}).merge(group[fields], on="team", how="left")
    table = table.rename(columns=columns)
    table[columns["success_rate"]] *= 100
    table["EPA vs avg."] = (table[columns["epa"]] - league_epa(group)) * (-1 if allowed else 1)
    if season:
        table["Rank"] = table.pop("strength_rank").where(table.Games.notna() & (len(group) == len(TEAMS)))
        if kind != "overall":
            table[f"Explosive %{suffix}"] = 100 * table.pop("explosive_rate")
            table["Adjusted rank"] = table.pop("adjusted_rank").where(
                table.Games.ge(4) & (len(group) == len(TEAMS)) & adjusted_available)
        recent_group = recent[recent.unit.eq(unit) & recent.type.eq(kind)].set_index("team")
        table["Recent games"] = table.team.map(recent_group.games)
        recent_epa = table.team.map(recent_group.epa)
        recent_change = (recent_epa - table[columns["epa"]]) * (-1 if allowed else 1)
        table["Recent Δ EPA (↑ better)"] = recent_change.where(table["Recent games"].eq(3))
        table["Trend"] = [form_change(baseline, last, unit, games)[0] if pd.notna(baseline) else "No season sample"
                          for baseline, last, games in zip(table[columns["epa"]], recent_epa, table["Recent games"])]
        if not plays.empty:
            field = "defteam" if allowed else "posteam"
            for code, sample in plays.groupby(field):
                mask = table.team.eq(code)
                volume = opportunity(sample)
                table.loc[mask, "Run share %" + (" faced" if allowed else "")] = volume["Run share"] * 100
                for metric in ["Designed runs/game", "Dropbacks/game"]:
                    table.loc[mask, metric + (" faced" if allowed else "")] = volume[metric]
    return table.drop(columns="team")


def rankings_view(stats, recent, form, plays, schedule, cutoff, basis, adjusted_available, sides, load_team_box):
    st.subheader("League Rankings")
    if stats.empty:
        st.info("Rankings will appear once there are eligible games before the selected week.")
    else:
        league_rankings_table(stats, recent, plays, schedule, cutoff, basis, adjusted_available)
    with st.expander("Team profile", key="league_team_profile", on_change="rerun") as profile:
        if profile.open:
            team = st.selectbox("Profile team", list(TEAMS), format_func=TEAMS.get)
            team_log_panel([team], sides, load_team_box, plays, "profile")
            if not stats.empty:
                team_profile(stats, form, plays, schedule, cutoff, team, adjusted_available)


def league_rankings_table(stats, recent, plays, schedule, cutoff, basis, adjusted_available):
    first, second = st.columns(2)
    unit, kind = first.selectbox("Unit", list(RANKING_UNITS), format_func=RANKING_UNITS.get)
    window = second.radio("Period", ["Season", "Last 3 games"], horizontal=True)
    if kind == "overall":
        stats = strengths(aggregate(plays, schedule, cutoff, overall=True))
        recent = aggregate(plays, schedule, cutoff, recent=True, overall=True)
        basis = "epa"
        st.caption("Overall EPA pools eligible passing and rushing plays. Each play counts equally.")
    st.caption(f"{'EPA' if basis == 'epa' else 'Experimental blend'} · 32 teams · Rank 1 = strongest")
    table = league_table(stats, recent, plays, unit, kind, window, adjusted_available)
    suffix = " allowed" if unit == "defense" else ""
    epa_col, success_col = f"EPA/play{suffix}", f"Success %{suffix}"
    default = [epa_col, "EPA vs avg.", "Games"]
    if window == "Season":
        default = ["Rank", epa_col, "Trend", "Recent Δ EPA (↑ better)", "EPA vs avg.", "Games"]
    available = [col for col in table if col != "Team" and table[col].notna().any()]
    order = "Rank" if "Rank" in available else epa_col if epa_col in available else "Team"
    controls = st.columns([2, 2, 2])
    query = controls[0].text_input("Find a team", placeholder="Name or abbreviation")
    sort = controls[1].selectbox("Sort by", [*available, "Team"], index=[*available, "Team"].index(order))
    natural_ascending = sort in {"Team", "Rank", "Adjusted rank"} or (
        unit == "defense" and sort in {epa_col, success_col, "Explosive % allowed"})
    direction = controls[2].radio("Order", ["Default", "Reverse"], horizontal=True)
    ascending = natural_ascending if direction == "Default" else not natural_ascending
    chart_slot = st.container()
    with st.expander("Choose table columns"):
        shown = st.multiselect("Metrics", [col for col in table if col != "Team"], default=default, key=f"ranking_columns_{unit}_{kind}_{window}")
    if query.strip():
        search = query.strip().casefold()
        matches = [name for code, name in TEAMS.items() if search in code.casefold() or search in name.casefold()]
        table = table[table.Team.isin(matches)]
    columns = (["Rank"] if "Rank" in shown else []) + ["Team"] + [c for c in shown if c != "Rank"]
    configs = {column: st.column_config.NumberColumn(format="%.3f" if "EPA" in column else "%.1f")
               for column in shown if column not in {"Rank", "Adjusted rank", "Plays", "Games", "Recent games", "Trend"}}
    configs["Team"] = st.column_config.TextColumn(width="medium")
    configs["EPA vs avg."] = st.column_config.NumberColumn(
        format="%+.3f", help="Difference from the play-weighted league mean, oriented so positive favors the unit.")
    st.dataframe(table.sort_values([sort, "Team"] if sort != "Team" else ["Team"],
                                   ascending=[ascending, True] if sort != "Team" else ascending)[columns],
                 hide_index=True, width="stretch", height=550, column_config=configs)
    trend = "Lower EPA and success allowed indicate stronger defense." if unit == "defense" else "Higher EPA and success indicate stronger offense."
    source = stats if window == "Season" else recent
    group = source[source.unit.eq(unit) & source.type.eq(kind)]
    if not group.empty:
        benchmark = league_epa(group)
        st.caption(f"{trend} League mean: {benchmark:+.3f} EPA/play. Positive EPA vs avg. favors the unit. "
                   "Ranks use full precision and exact ties share a rank.")
    with chart_slot.expander("Chart · How far apart are teams on EPA?"):
        chart = table[["Team", "EPA vs avg."]].dropna().rename(columns={"EPA vs avg.": "epa_gap"})
        if not chart.empty:
            chart["code"] = chart.Team.map({name: code for code, name in TEAMS.items()})
            st.vega_lite_chart(chart, {
                "mark": {"type": "bar", "cornerRadius": 2},
                "height": min(750, max(90, len(chart) * 21)),
                "encoding": {
                    "y": {"field": "code", "type": "nominal", "sort": "-x", "title": None,
                          "axis": {"labelOverlap": False}},
                    "x": {"field": "epa_gap", "type": "quantitative", "title": "EPA/play relative to league (positive favors unit)",
                          "axis": {"tickCount": 6}},
                    "color": {"condition": {"test": "datum.epa_gap >= 0", "value": "#69d5b2"}, "value": "#e6bc75"},
                    "tooltip": [{"field": "Team"}, {"field": "epa_gap", "title": "EPA vs avg.", "type": "quantitative", "format": "+.3f"}],
                },
            }, width="stretch")
    if window != "Season":
        st.caption("Recent results cover each team's last three completed games. Sort the observed values and check game counts for coverage.")
    elif group.games.lt(4).any() or len(group) < len(TEAMS):
        st.caption("Some teams have fewer than four covered games or no sample. League rank requires all 32 teams.")
    with st.expander("What these metrics mean"):
        st.write("EPA per play measures how much each snap changed the offense’s expected points. "
                 "Success is the percentage of plays with positive EPA. Adjusted rank accounts for opposing units and uses four or more games. "
                 "Volume faced describes what opposing offenses chose to run. Recent change requires three covered games. A positive change favors the unit, including on defense.")


def team_profile(stats, form, plays, schedule, cutoff, team, adjusted_available):
    ranks, context = [], []
    for (unit, kind), label in UNIT_LABELS.items():
        category = stats[stats.unit.eq(unit) & stats.type.eq(kind)]
        team_stats = category[category.team.eq(team)]
        if team_stats.empty:
            continue
        row = team_stats.iloc[0]
        if len(category) == len(TEAMS):
            ranks.append(f"{label} **#{int(row.strength_rank)}**")
        context.append({"Unit": label, "EPA/play": row.epa, "Success %": row.success_rate * 100,
                        "EPA rank": int(row.epa_rank) if len(category) == len(TEAMS) else None,
                        "Success rank": int(row.success_rank) if len(category) == len(TEAMS) else None,
                        "EPA vs. success": "Ranks diverge" if len(category) == len(TEAMS) and disagreement(row) else ""})
    if ranks:
        st.markdown(" · ".join(ranks))
    recent_panel(form, [team], adjusted_available, stats)
    own = plays[plays.posteam.eq(team)]
    if not own.empty:
        volume = opportunity(own)
        st.caption(f"Offensive usage · {volume['Designed runs/game']:.1f} designed runs and "
                   f"{volume['Dropbacks/game']:.1f} dropbacks per game · {volume['Run share']:.0%} run share")
    membership = recent_membership(schedule, cutoff, "posteam")
    games = schedule[schedule.game_id.isin(membership.loc[membership.posteam.eq(team), "game_id"])]
    if not games.empty:
        st.caption("Recent opponents · " + " · ".join(
            f"Wk {int(g.week)} {'vs ' + g.away_team if g.home_team == team else 'at ' + g.home_team}"
            for g in games.sort_values("kickoff", ascending=False).itertuples()))
    if context:
        with st.expander("EPA and success details"):
            st.dataframe(pd.DataFrame(context), hide_index=True, width="stretch",
                         column_config={"EPA/play": st.column_config.NumberColumn(format="%.2f"),
                                        "Success %": st.column_config.NumberColumn(format="%.1f")})
            st.caption("Lower EPA and success allowed indicate stronger defense.")
