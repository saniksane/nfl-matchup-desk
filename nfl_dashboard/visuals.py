"""Responsive matchup cards and descriptive league context."""
from html import escape

import pandas as pd
import streamlit as st

from .strength import disagreement, matchup_summary
from .teams import TEAMS


UNIT_LABELS = {("offense", "pass"): "Pass offense", ("offense", "rush"): "Run offense",
               ("defense", "pass"): "Pass defense", ("defense", "rush"): "Run defense"}


def standing(value):
    if value >= 75:
        return "Top quarter"
    if value <= 25:
        return "Bottom quarter"
    return "Above midpoint" if value > 50 else "Below midpoint" if value < 50 else "League midpoint"


def install_styles():
    st.markdown('''<style>
    .block-container {max-width:1180px;padding-top:2.8rem;}
    .st-key-destination label {border:1px solid #34455c;border-radius:8px;padding:6px 10px;}
    .st-key-destination label:has(input:checked) {background:#173d36;border-color:#438b79;}
    .desk-grid {display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px;}
    .desk-player-summary {display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:10px;}
    .desk-player-summary.four {grid-template-columns:repeat(4,minmax(0,1fr));}
    .desk-player-summary .desk-label {letter-spacing:normal;}
    .desk-form {display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,185px),1fr));gap:8px;}
    .desk-form-row {padding:.45rem .65rem;border:1px solid #343a46;border-radius:6px;font-size:.9rem;}
    .desk-log {width:100%;border-collapse:collapse;font-size:.88rem;font-variant-numeric:tabular-nums;}
    .desk-log th,.desk-log td {padding:.55rem .45rem;text-align:right;border-bottom:1px solid #34455c;}
    .desk-log th {color:#c6d8eb;background:#18263a;}
    .desk-log td:first-child,.desk-log th:first-child {text-align:left;}
    .desk-log tbody tr:nth-child(even) {background:#111d2e;}
    .desk-log-scroll {overflow-x:auto;border:1px solid #303b4d;}
    .desk-team-log {min-width:665px;white-space:nowrap;border-collapse:separate;border-spacing:0;}
    .desk-team-log :is(th,td) {padding:.26rem .42rem;line-height:1.3;border-right:1px solid #303b4d;border-bottom:1px solid #303b4d;}
    .desk-team-log tr > :last-child {border-right:0;}
    .desk-team-log tbody tr:last-child > * {border-bottom:0;}
    .desk-team-log thead th {background:#192231;}
    .desk-team-log thead th[scope="colgroup"] {text-align:center;}
    .desk-team-log tbody tr > * {background:#111926;}
    .desk-team-log tbody tr:nth-child(even) > * {background:#141d2a;}
    .desk-team-log tbody th {font-weight:550;}
    .desk-card {min-width:0;padding:14px 16px;border:1px solid #34455c;border-radius:12px;background:#111d2e;}
    .desk-card h3 {font-size:1.02rem;margin:0;padding:0;color:#f1f6fc;line-height:1.4;}
    .desk-label {font-size:.76rem;font-weight:700;letter-spacing:.07em;color:#adc2d9;}
    .desk-pair {display:grid;grid-template-columns:1fr 1fr;gap:12px;margin:.6rem 0;}
    .desk-rank {font-size:1.5rem;line-height:1.2;font-weight:720;color:#f1f6fc;}
    .desk-detail {font-size:.8rem;color:#bfcee0;line-height:1.45;}
    .desk-chip {display:inline-block;border-radius:6px;padding:3px 8px;background:#25364c;color:#e0eaf6;font-size:.75rem;font-weight:650;}
    .desk-chip.good {background:#173d36;color:#a0edd4;}
    .desk-chip.caution {background:#493624;color:#ffe0ac;}
    .desk-chip.out {background:#512939;color:#ffc0ca;}
    .desk-chip + .desk-detail {margin-top:.35rem;}
    .injury-grid {display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,245px),1fr));gap:8px;}
    @media(max-width:740px) {
        .desk-grid {grid-template-columns:minmax(0,1fr);}
        .block-container {padding-top:2.35rem;}
        .block-container h1 {font-size:1.75rem;}
        .block-container h2 {font-size:1.25rem;}
        .desk-player-summary .desk-card {padding:9px 8px;}
        .desk-player-summary.four {grid-template-columns:repeat(2,minmax(0,1fr));}
        .desk-log {font-size:.78rem;}
        .desk-log th,.desk-log td {padding:.45rem .22rem;}
        .desk-team-log :is(th,td) {padding:.24rem .28rem;}
        .desk-team-log :is(thead tr:first-child,tbody tr) th:first-child {position:sticky;left:0;}
    }
    </style>''', unsafe_allow_html=True)


def league_epa(group):
    total = group.plays.sum()
    return (group.epa * group.plays).sum() / total if total else float("nan")


def rank_cell(team, unit, row, baseline=float("nan")):
    rank = f"#{int(row.strength_rank)} <small>of 32</small>" if row is not None else "—"
    detail = f"{standing(row.strength)} · {int(row.games)} G" if row is not None else "Rank unavailable"
    epa = ""
    if row is not None and pd.notna(baseline):
        defense = unit == "DEFENSE"
        edge = (baseline - row.epa) if defense else (row.epa - baseline)
        comparison = "Near league avg." if abs(edge) < .005 else f"{abs(edge):.2f} {'better' if edge > 0 else 'worse'} than avg."
        label = "EPA allowed" if defense else "EPA"
        shown = f"{row.epa:+.2f}" if round(row.epa, 2) else "0.00"
        epa = f'<div class="desk-detail" title="League mean {baseline:+.2f} per play">{label}: {shown} · {comparison}</div>'
    return f'<div><div class="desk-label">{escape(team)} {unit}</div><div class="desk-rank">{rank}</div><div class="desk-detail">{detail}</div>{epa}</div>'


def matchup_cards(stats, teams, complete_coverage, show_adjusted):
    cards, comparisons = [], []
    baselines = {key: league_epa(group) for key, group in stats.groupby(["unit", "type"])}
    for offense, defense in (teams, teams[::-1]):
        for kind, label in [("pass", "Passing"), ("rush", "Rushing")]:
            summary = matchup_summary(stats, offense, defense, kind)
            valid = summary is not None and summary["complete"]
            o, d = (summary["off"], summary["def"]) if valid else (None, None)
            badge, tone, notes = "Rank comparison unavailable", "", []
            if valid:
                comparisons.append(summary)
                if summary["gap"] >= 20:
                    badge, tone = "Offense has the stronger profile", "good"
                elif summary["gap"] <= -20:
                    badge, tone = "Defense has the stronger profile", "caution"
                else:
                    badge = "Balanced profiles"
                notes = list(summary["cautions"])
                if not complete_coverage:
                    notes.append("Partial league coverage")
                if kind == "pass" and show_adjusted and min(o.games, d.games) >= 4:
                    delta = o.adjusted_effect - d.adjusted_effect
                    direction = "near model average" if abs(delta) < .005 else f"{abs(delta):.2f} EPA/dropback {'above' if delta > 0 else 'below'} model average"
                    notes.append(f"Opponent-adjusted passing: {direction}")
            title = f"{TEAMS[offense]} vs {TEAMS[defense]}"
            cards.append(f'<section class="desk-card"><div class="desk-label">{label}</div><h3>{escape(title)}</h3>'
                         f'<div class="desk-pair">{rank_cell(offense, "OFFENSE", o, baselines.get(("offense", kind)))}'
                         f'{rank_cell(defense, "DEFENSE", d, baselines.get(("defense", kind)))}</div>'
                         f'<span class="desk-chip {tone}">{badge}</span><div class="desk-detail">{escape(" · ".join(notes))}</div></section>')
    st.html('<div class="desk-grid">' + "".join(cards) + "</div>")
    return comparisons


def sorted_injuries(rows):
    priority = {"out": 0, "doubtful": 1, "questionable": 2}
    return sorted(rows, key=lambda row: (priority.get(row["designation"].casefold(), 3),
                                         row["player"].casefold()))


def injury_cards(rows):
    cards = []
    for row in rows:
        status = row["designation"]
        tone = "out" if status.casefold() == "out" else "caution" if status.casefold() in {"doubtful", "questionable"} else ""
        player = escape(row["player"])
        detail = " · ".join(part for part in [row["position"], row["injury"]] if part)
        practice = row["practice"] or "Unspecified"
        workload = row.get("workload")
        context = f'<div class="desk-detail">{escape(workload)}</div>' if workload else ""
        cards.append(f'<section class="desk-card"><span class="desk-chip {tone}">{escape(status)}</span>'
                     f'<h3>{player}</h3><div class="desk-detail">{escape(detail)}</div>'
                     f'<div class="desk-detail">Practice: {escape(practice)}</div>{context}</section>')
    st.html('<div class="injury-grid">' + "".join(cards) + "</div>")


def unit_context(stats, team, complete):
    for r in stats[stats.team.eq(team)].itertuples():
        ranked = complete and stats[stats.unit.eq(r.unit) & stats.type.eq(r.type)].team.nunique() == 32
        note = disagreement(r) if ranked else None
        st.markdown(f"**{team} {r.type} {r.unit}**")
        if ranked:
            st.caption(f"EPA rank #{int(r.epa_rank)} · Success rate rank #{int(r.success_rank)}")
        if note:
            st.write(note)
        explosive = f"{r.explosive_rate:.1%}" if pd.notna(r.explosive_rate) else "Unavailable"
        suffix = "allowed" if r.unit == "defense" else "produced"
        st.write(f"Explosive plays {suffix}: **{explosive}**")
        if r.type == "rush" and pd.notna(r.rush_share):
            st.caption(f"Rushing share {'faced' if r.unit == 'defense' else 'used'}: {r.rush_share:.1%}. Volume is context, not an efficiency correction.")
        if r.type == "pass" and pd.notna(r.sack_rate):
            st.caption(f"Sacks {'created' if r.unit == 'defense' else 'taken'} per dropback: {r.sack_rate:.1%}")
        if pd.notna(r.neutral_plays) and r.neutral_plays >= 30:
            st.caption(f"Competitive-game sample: {int(r.neutral_plays)} plays · EPA {r.neutral_epa:+.3f} · positive-EPA plays {r.neutral_success:.1%}")
            if r.type == "rush" and pd.notna(r.neutral_rush_share):
                st.caption(f"Rushing share in competitive situations: {r.neutral_rush_share:.1%}")
        else:
            st.caption("Competitive-game comparison unavailable or below 30 plays. Refresh statistics if using an older cached feed.")
