import io
import json
import re
from datetime import datetime, timedelta

import pandas as pd
import requests
from bs4 import BeautifulSoup

from .analysis import prepare_schedule
from .storage import utcnow
from .teams import team_code

SCHEDULE_URL = "https://raw.githubusercontent.com/nflverse/nfldata/master/data/games.csv"
PBP_URL = "https://github.com/nflverse/nflverse-data/releases/download/pbp/play_by_play_{season}.parquet"
WEEKLY_URL = "https://github.com/nflverse/nflverse-data/releases/download/stats_{kind}/stats_{kind}_week_{season}.parquet"
INJURY_HISTORY_URL = "https://github.com/nflverse/nflverse-data/releases/download/injuries/injuries_{season}.parquet"
INJURY_URL = "https://www.nfl.com/injuries/"
PBP_COLUMNS = ["game_id", "posteam", "defteam", "epa", "yards_gained", "qb_dropback",
               "rush_attempt", "qb_kneel", "qb_spike", "play_type", "sack", "wp",
               "half_seconds_remaining", "qtr", "score_differential", "game_seconds_remaining",
               "down", "ydstogo", "yardline_100", "goal_to_go", "pass_attempt", "qb_scramble", "two_point_attempt"]
WEEKLY_ID = ["game_id", "season", "season_type", "week", "team", "opponent_team"]
TEAM_WEEKLY = ["passing_yards", "sack_yards_lost", "rushing_yards", "attempts", "carries",
               "sacks_suffered", "passing_interceptions", "targets"]
PLAYER_WEEKLY = ["player_id", "player_display_name", "position_group", "completions", "attempts",
                 "passing_yards", "passing_tds", "passing_interceptions", "sacks_suffered",
                 "carries", "rushing_yards", "rushing_tds", "targets", "receptions",
                 "receiving_yards", "receiving_tds"]


class FeedError(Exception):
    """A message safe to display without exposing request URLs or credentials."""


def get(url, params=None, timeout=45):
    try:
        response = requests.get(url, params=params, timeout=timeout,
                                headers={"User-Agent": "NFLMatchupResearch/1.0 (personal dashboard)"})
    except requests.RequestException:
        raise FeedError("Connection failed or timed out. Check your internet connection and try again.") from None
    if response.status_code in (401, 403):
        raise FeedError("Access denied. For odds, check the API key and your plan’s market access.")
    if response.status_code == 429:
        raise FeedError("The provider’s quota or rate limit was reached. Try later or check your allowance.")
    if response.status_code == 404:
        raise FeedError("The requested feed is not available yet (HTTP 404).")
    if not response.ok:
        raise FeedError(f"The provider returned HTTP {response.status_code}. Try again later.")
    return response


def records(frame):
    # pandas converts NaN/NaT to JSON null; SQLite payloads always contain strict JSON.
    return json.loads(frame.to_json(orient="records"))


def fetch_schedule(season):
    raw = pd.read_csv(io.StringIO(get(SCHEDULE_URL).text))
    df = raw.loc[raw.season.eq(season)].copy()
    if df.empty:
        raise FeedError(f"nflverse has not published a schedule for {season} yet.")
    prepared = prepare_schedule(records(df))
    if prepared.empty:
        raise FeedError("The schedule contains no usable regular-season games.")
    return records(df)


def fetch_pbp(season):
    df = pd.read_parquet(io.BytesIO(get(PBP_URL.format(season=season), timeout=120).content),
                         columns=PBP_COLUMNS + ["desc", "complete_pass", "passing_yards", "rushing_yards"])
    if df.empty or not set(PBP_COLUMNS).issubset(df.columns) or df.epa.notna().sum() == 0:
        raise FeedError("No usable play-by-play statistics have been published for this season.")
    df["game_end"] = df.pop("desc").fillna("").str.strip().str.upper().eq("END GAME")
    return records(df)


def fetch_weekly(kind, season):
    fields = {"team": TEAM_WEEKLY, "player": PLAYER_WEEKLY}[kind]
    raw = get(WEEKLY_URL.format(kind=kind, season=season), timeout=60)
    frame = pd.read_parquet(io.BytesIO(raw.content))
    columns = WEEKLY_ID + fields
    if frame.empty or not set(columns).issubset(frame):
        raise FeedError(f"The weekly {kind} statistics feed has no usable rows or changed format.")
    if kind == "team" and "fumbles_lost_total" in frame:
        columns.append("fumbles_lost_total")
    selected = frame.loc[frame.season.eq(season) & frame.season_type.eq("REG"), columns]
    if selected.empty:
        raise FeedError(f"Weekly {kind} statistics are not available for this regular season yet.")
    return records(selected)


def fetch_injury_history(season):
    columns = ["season", "season_type", "team", "week", "gsis_id", "report_status", "report_primary_injury"]
    response = get(INJURY_HISTORY_URL.format(season=season), timeout=45)
    frame = pd.read_parquet(io.BytesIO(response.content), columns=columns)
    selected = frame[frame.season.eq(season) & frame.season_type.eq("REG")]
    if selected.empty:
        raise FeedError("No archived regular-season injury reports are available.")
    return records(selected)


def parse_injuries(html):
    soup = BeautifulSoup(html, "html.parser")
    title = soup.title.get_text(" ", strip=True) if soup.title else ""
    identity = re.search(r"Week\s+(\d+).*?(20\d{2})\s+Season", title, re.I)
    if not identity:
        raise FeedError("The injury page’s season/week could not be verified; previous report was retained.")
    season, week = int(identity[2]), int(identity[1])
    date_meta = soup.find("meta", attrs={"property": "article:modified_time"})
    report_date = date_meta.get("content") if date_meta else None
    result, covered = [], set()
    for table in soup.find_all("table"):
        headers = [th.get_text(" ", strip=True).lower() for th in table.select("thead th")]
        if not {"player", "position", "practice status", "game status"}.issubset(headers):
            continue
        heading = table.find_previous(class_="nfl-t-stats__title")
        team = team_code(heading.get_text(" ", strip=True)) if heading else None
        if not team:
            raise FeedError("An injury table’s team could not be identified; previous report was retained.")
        covered.add(team)
        for tr in table.select("tbody tr"):
            cells = [td.get_text(" ", strip=True) for td in tr.find_all("td")]
            if not cells:
                continue
            if len(cells) != len(headers):
                raise FeedError("The injury table structure changed; previous report was retained.")
            values = dict(zip(headers, cells))
            if not values.get("player"):
                continue
            result.append({"team": team, "player": values["player"], "position": values["position"],
                           "injury": values.get("injuries", ""), "practice": values["practice status"],
                           "designation": values["game status"] or "Not designated",
                           "report_date": report_date})
    if not covered or not result:
        raise FeedError("No recognizable player injury tables were found; previous report was retained.")
    return {"season": season, "week": week, "report_date": report_date,
            "covered_teams": sorted(covered), "rows": result}


def fetch_injuries():
    response = get(INJURY_URL)
    captured_at = utcnow().isoformat()
    return parse_injuries(response.text) | {"captured_at": captured_at}


class FeedService:
    def __init__(self, store):
        self.store = store

    def refresh(self, name, loader, ttl=timedelta(hours=6), force=False, now=None):
        now = now or utcnow()
        state = self.store.feed(name)
        success = datetime.fromisoformat(state["last_success"]) if state["last_success"] else None
        attempt = datetime.fromisoformat(state["last_attempt"]) if state["last_attempt"] else None
        # Keep failed requests from repeating on every Streamlit widget interaction.
        if not force and ((attempt and state["error"] and now - attempt < timedelta(minutes=5))
                          or (success and now - success < ttl)):
            return state
        try:
            payload = loader()
            self.store.success(name, payload, now)
        except FeedError as exc:
            self.store.failure(name, str(exc), now)
        except Exception:
            self.store.failure(name, "The feed could not be parsed. Cached data was retained; the source format may have changed.", now)
        return self.store.feed(name)
