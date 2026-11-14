"""Progressive disclosure for season form, opponent quality and observed opportunity."""
import pandas as pd
import streamlit as st

from .analysis import recent_membership
from .tendencies import opportunity, situation_table, situations
from .visuals import UNIT_LABELS


def matchup_insights(comparisons, form, teams, complete):
    insights = []
    if complete:
        strong = [row for row in comparisons if row["off"].strength >= 60 and row["def"].strength <= 40
                  and min(row["off"].games, row["def"].games) >= 4]
        if strong:
            row = max(strong, key=lambda item: item["gap"])
            label = "passing" if row["type"] == "pass" else "rushing"
            insights.append(f"**{row['offense']} {label} stands out.** Its offense ranks #{int(row['off'].strength_rank)} "
                            f"against {row['defense']}’s #{int(row['def'].strength_rank)} defense.")
        sample = form[form.team.isin(teams) & form.games.ge(4) & form.games_recent.ge(3) & form.plays_recent.ge(45)].copy()
        if not sample.empty:
            sample["change"] = (sample.epa_recent - sample.epa).where(sample.unit.eq("offense"), sample.epa - sample.epa_recent)
            row = sample.loc[sample.change.abs().idxmax()]
            if abs(row.change) >= .12:
                trend = "better" if row.change > 0 else "worse"
                label = UNIT_LABELS[(row.unit, row.type)].lower()
                insights.append(f"**{row.team} {label} was {trend} recently** by {abs(row.change):.2f} EPA/play "
                                f"across {int(row.plays_recent)} plays. This is an observed three-game change.")
    if insights:
        st.markdown("#### What stands out")
        for insight in insights:
            st.markdown(f"- {insight}")


def opportunity_summary(plays, teams):
    if plays.empty:
        return
    st.markdown("#### Offensive volume")
    for col, (team, opponent) in zip(st.columns(2), (teams, teams[::-1])):
        with col:
            st.markdown(f"**{team} offense vs. {opponent} defense**")
            for label, sample in [(f"{team} used", plays[plays.posteam.eq(team)]),
                                  (f"{opponent} faced", plays[plays.defteam.eq(opponent)])]:
                volume = opportunity(sample)
                if volume["Games"]:
                    st.caption(f"{label} · {volume['Designed runs/game']:.1f} designed runs · "
                               f"{volume['Dropbacks/game']:.1f} dropbacks per game ({volume['Games']} games)")
                else:
                    st.caption(f"{label} · No covered games")
    st.caption("Season volume before the selected week. Dropbacks include sacks and scrambles.")


def form_change(season, recent, unit, games):
    if pd.isna(recent) or pd.isna(games) or games < 3:
        return "Fewer than 3 covered games", None
    delta = (recent - season) * (-1 if unit == "defense" else 1)
    rounded = round(delta, 2)
    label = "About the same" if rounded == 0 else ("Better recently" if rounded > 0 else "Worse recently")
    return label, 0.0 if rounded == 0 else rounded


def recent_panel(form, teams, complete, season_stats, ranks_complete=True):
    st.markdown("#### Season vs. last three games")
    chosen = form[form.team.isin(teams)]
    if chosen.empty:
        st.caption("No pre-week efficiency sample available.")
        return
    full_units = season_stats.groupby(["unit", "type"]).team.nunique().eq(32)
    ranks = season_stats.set_index(["team", "unit", "type"]).epa_rank
    rows = []
    for col, team in zip(st.columns(len(teams)), teams):
        with col:
            st.markdown(f"**{team}**")
            cards = []
            for r in chosen[chosen.team.eq(team)].sort_values(["unit", "type"], ascending=[False, True]).itertuples():
                label = UNIT_LABELS[(r.unit, r.type)]
                rank = ""
                if ranks_complete and full_units.get((r.unit, r.type), False):
                    rank = f" · Season #{int(ranks.loc[(r.team, r.unit, r.type)])}"
                direction, change = form_change(r.epa, r.epa_recent, r.unit, r.games_recent)
                sample = f"{int(r.games_recent)} G · {int(r.plays_recent)} plays" if pd.notna(r.games_recent) else "No recent sample"
                small = " · Small sample" if r.plays_recent < 45 or r.games < 4 else ""
                shown = "" if change is None else f" · {change:+.2f} EPA/play" if change else " · 0.00 EPA/play"
                cards.append(f'<section class="desk-form-row"><strong>{label}</strong>{rank}'
                             f'<br>{direction}{shown}<br><span class="desk-detail">{sample}{small}</span></section>')
                rows.append({"Team": team, "Unit": label, "Season EPA/play": r.epa,
                             "Recent EPA/play": r.epa_recent, "Trend": direction, "Recent Δ EPA (↑ better)": change,
                             "Recent games": r.games_recent, "Recent plays": r.plays_recent})
            if cards:
                st.html('<div class="desk-form">' + "".join(cards) + "</div>")
            else:
                st.caption("No covered season sample.")
    st.caption("Season ranks use raw EPA. Positive change favors the unit, including lower EPA allowed on defense. "
               "“About the same” means the change rounds to 0.00 EPA/play. Recent games are part of the season sample.")
    with st.expander("Raw season and recent values", expanded=True):
        format_epa = st.column_config.NumberColumn(format="%+.3f")
        st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch",
                     column_config={"Season EPA/play": format_epa, "Recent EPA/play": format_epa})
    if complete:
        adjusted = chosen.dropna(subset=["adjusted_change"])
        if not adjusted.empty:
            with st.expander("How opponent quality changes the recent comparison"):
                rows = [{"Team": r.team, "Unit": f"{r.type.title()} {r.unit}",
                         "Observed change": round((r.epa_recent - r.epa) * (1 if r.unit == "offense" else -1), 3),
                         "Opponent-adjusted change": round(r.adjusted_change * (1 if r.unit == "offense" else -1), 3)}
                        for r in adjusted.itertuples()]
                st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")
                st.caption("Uses the same pre-week fitted opponent effects for both windows. Shows units with three recent games, at least 45 recent plays, and at least four season games. Positive changes are better; the split describes the sample and can be noisy.")


def utilization_panel(plays, schedule, cutoff, game, complete):
    if plays.empty:
        st.caption("No pre-week play-calling data available.")
        return
    pairs = [(game.away_team, game.home_team), (game.home_team, game.away_team)]
    membership = recent_membership(schedule, cutoff, "posteam")
    recent = plays.merge(membership, on=["posteam", "game_id"])
    rows = []
    league_neutral = plays[situations(plays)["Neutral early downs"]]
    league_dropback = league_neutral.type.eq("pass").mean()
    league_runs_faced = plays.type.eq("rush").sum() / plays.groupby("defteam").game_id.nunique().sum()
    for team, opponent in pairs:
        own_plays = plays[plays.posteam.eq(team)]
        own = opportunity(own_plays)
        last = opportunity(recent[recent.posteam.eq(team)])
        faced = opportunity(plays[plays.defteam.eq(opponent)])
        st.markdown(f"**{team} offense** · {own['Designed runs/game']:.1f} designed runs and {own['Dropbacks/game']:.1f} dropbacks per game"
                    if own["Games"] else f"**{team} offense** · No covered games")
        neutral = own_plays[situations(own_plays)["Neutral early downs"]]
        if complete and len(neutral) >= 30 and len(league_neutral) >= 30:
            share = neutral.type.eq("pass").mean()
            if abs(share - league_dropback) >= .07:
                st.caption(f"Neutral early downs · {share:.0%} dropbacks vs. {league_dropback:.0%} league-wide ({len(neutral)} plays).")
        if complete and last["Games"] == 3 and abs(last["Run share"] - own["Run share"]) >= .07:
            st.caption(f"Designed run share · {last['Run share']:.0%} in the last three games vs. {own['Run share']:.0%} for the season.")
        if complete and faced["Games"] >= 4 and faced["Designed runs/game"] >= league_runs_faced + 3:
            st.caption(f"{opponent} faced {faced['Designed runs/game']:.1f} designed runs per game vs. {league_runs_faced:.1f} league-wide.")
        for sample, data in [(f"{team} used", own), (f"{opponent} faced", faced)]:
            rows.append({"Matchup": f"{team} vs {opponent}", "Season": sample,
                         **{k: round(data[k], 1) for k in ["Designed runs/game", "Dropbacks/game"]}})
        if complete and min(own["Games"], faced["Games"]) >= 4:
            rows.append({"Matchup": f"{team} vs {opponent}", "Season": "Historical reference",
                         **{k: round((own[k] + faced[k]) / 2) for k in ["Designed runs/game", "Dropbacks/game"]}})
    st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")
    st.caption("The historical reference averages what the offense used and what the defense faced. In the 2025 test, average error was about six plays per category.")
    with st.expander("Play-calling by game situation and field position"):
        offense, defense = st.radio("Offense to examine", pairs, format_func=lambda pair: pair[0], horizontal=True)
        own, last, faced = plays[plays.posteam.eq(offense)], recent[recent.posteam.eq(offense)], plays[plays.defteam.eq(defense)]
        samples = [("Offense · season", own), ("Offense · last 3", last), ("Opponent faced · season", faced)]
        volume = pd.DataFrame([{"Sample": label, **opportunity(sample)} for label, sample in samples])
        volume["Run share %"] = volume.pop("Run share") * 100
        st.dataframe(volume.round(1), hide_index=True, width="stretch")
        st.caption("Dropbacks include throws, sacks and scrambles. Throws exclude sacks. Volume counts eligible scrimmage plays; these are research totals rather than official box-score totals.")
        if not {"qtr", "score_differential", "game_seconds_remaining", "down", "ydstogo", "yardline_100", "goal_to_go"}.issubset(plays):
            st.info("Pre-play situation fields are unavailable in this cache. Refresh stats to see the breakdown.")
            return
        label = st.radio("Situation sample", [name for name, _ in samples], horizontal=True)
        frame = situation_table(dict(samples)[label], plays)
        st.dataframe(frame.round(1), hide_index=True, width="stretch")
        st.caption("Uses the score, clock, down and distance before each snap. Neutral = first/second down, within seven points, outside either half’s final two minutes. Rates require 30 plays; league comparisons use the same situation and season cutoff. Red-zone and goal-to-go samples overlap. Missing fields in older caches require a stats refresh.")
