import hashlib
import math
import os
from pathlib import Path

import pandas as pd

from .feeds import FeedError, get
from .teams import team_code

API_URL = "https://api.the-odds-api.com/v4/sports/americanfootball_nfl/odds/"
BOOKS = {
    "pointsbetca": ("PointsBet", "Ontario"),
    "sportsinteraction_ca_on": ("Sports Interaction", "Ontario"),
    "betmgm_ca_on": ("BetMGM", "Ontario"),
    "betrivers_ca_on": ("BetRivers", "Ontario"),
    "betano_ca_on": ("Betano", "Ontario"),
    "proline_ca_on": ("PROLINE", "Ontario"),
    "fanduel": ("FanDuel", "US reference"),
    "draftkings": ("DraftKings", "US reference"),
}
ODDS_COLUMNS = ["book", "region", "market", "selection", "line", "decimal", "updated_at", "source"]


def load_api_key(root):
    key = os.environ.get("ODDS_API_KEY", "").strip()
    if key:
        return key
    env = Path(root) / ".env"
    if env.exists():
        for line in env.read_text(encoding="utf-8-sig").splitlines():
            if line.strip().startswith("ODDS_API_KEY="):
                return line.strip().split("=", 1)[1].strip().strip("\"'")
    return ""


def cache_name(key):
    return "odds_" + hashlib.sha256(key.encode()).hexdigest()[:16]


def fetch_odds(key):
    response = get(API_URL, params={"apiKey": key, "bookmakers": ",".join(BOOKS),
                                   "markets": "h2h,spreads,totals", "oddsFormat": "decimal",
                                   "dateFormat": "iso"})
    events = response.json()
    if not isinstance(events, list):
        raise FeedError("The odds response format changed. Previous prices were retained.")
    # Validate nested structures now, before replacing a usable cache.
    normalize_odds(events)
    return {"events": events, "quota": {"remaining": response.headers.get("x-requests-remaining", "Unknown"),
                                        "used": response.headers.get("x-requests-used", "Unknown"),
                                        "last_cost": response.headers.get("x-requests-last", "Unknown")}}


def normalize_odds(events, now=None):
    now = pd.Timestamp(now or pd.Timestamp.now(tz="UTC"))
    rows = []
    for event in events:
        home, away = team_code(event["home_team"]), team_code(event["away_team"])
        kickoff = pd.to_datetime(event["commence_time"], utc=True, errors="coerce")
        if not home or not away or pd.isna(kickoff) or kickoff <= now:
            continue  # This tool only uses pregame markets.
        for book in event.get("bookmakers", []):
            if book["key"] not in BOOKS:
                continue
            name, region = BOOKS[book["key"]]
            for market in book.get("markets", []):
                if market["key"] not in {"h2h", "spreads", "totals"}:
                    continue
                for outcome in market.get("outcomes", []):
                    kind = market["key"]
                    selection = outcome["name"] if kind == "totals" else team_code(outcome["name"])
                    price = float(outcome["price"])
                    point = outcome.get("point") if kind != "h2h" else None
                    if not math.isfinite(price) or price <= 1 or not selection:
                        continue
                    if kind == "totals" and selection not in {"Over", "Under"}:
                        continue
                    if kind != "h2h" and (point is None or not math.isfinite(float(point))):
                        continue
                    if kind != "totals" and selection not in {home, away}:
                        continue
                    rows.append({"home": home, "away": away, "kickoff": kickoff.isoformat(),
                                 "book": name, "region": region, "market": kind,
                                 "selection": selection, "line": float(point) if point is not None else None,
                                 "decimal": price, "updated_at": market.get("last_update", book.get("last_update")),
                                 "source": "API"})
    return rows


def game_odds(events, game, now=None):
    rows = normalize_odds(events, now=now)
    # Match on canonical teams AND date to avoid attaching a different meeting's prices.
    return [r for r in rows if r["home"] == game.home_team and r["away"] == game.away_team
            and pd.Timestamp(r["kickoff"]).tz_convert("America/Toronto").date()
            == game.kickoff.tz_convert("America/Toronto").date()]


def validate_manual(book, market, selection, line, decimal):
    if not book.strip() or len(book.strip()) > 100:
        raise ValueError("Enter a sportsbook name of 1–100 characters.")
    if market not in {"h2h", "spreads", "totals"}:
        raise ValueError("Choose moneyline, spread, or total.")
    if market == "totals" and selection not in {"Over", "Under"}:
        raise ValueError("A total must select Over or Under.")
    if market != "totals" and team_code(selection) is None:
        raise ValueError("Select a recognized NFL team.")
    if not math.isfinite(float(decimal)) or decimal <= 1:
        raise ValueError("Decimal odds must be greater than 1.")
    if market == "h2h" and line is not None:
        raise ValueError("Moneylines do not have a points line.")
    if market != "h2h" and (line is None or not math.isfinite(float(line))):
        raise ValueError("Enter a finite points line.")
    if market == "totals" and line < 0:
        raise ValueError("A total cannot be negative.")


def comparison(rows, now=None, upcoming=True):
    """Keep saved observations and compare only recent pregame Ontario prices."""
    if not rows:
        return pd.DataFrame(columns=ODDS_COLUMNS + ["observation_status", "best_ontario"])
    now = pd.Timestamp.now(tz="UTC") if now is None else pd.to_datetime(now, utc=True)
    df = pd.DataFrame(rows)
    df["updated_at"] = pd.to_datetime(df.updated_at, format="mixed", utc=True, errors="coerce")
    df = df.sort_values("updated_at", na_position="first").drop_duplicates(
        ["book", "region", "source", "market", "selection", "line"], keep="last").copy()
    age = now - df.updated_at
    recent = age.between(pd.Timedelta(0), pd.Timedelta(minutes=15))
    df["observation_status"] = "Unknown time"
    df.loc[age.gt(pd.Timedelta(minutes=15)), "observation_status"] = "Stale"
    df.loc[recent, "observation_status"] = "Recently observed"
    df.loc[recent & df.source.eq("Manual"), "observation_status"] = "Recently saved"
    if not upcoming:
        df["observation_status"] = "Historical"
    df["best_ontario"] = False
    on = df.region.eq("Ontario") & recent & upcoming
    df.loc[on, "best_ontario"] = df.loc[on, "decimal"].eq(
        df[on].groupby(["market", "selection", "line"], dropna=False).decimal.transform("max"))
    return df[ODDS_COLUMNS + ["observation_status", "best_ontario"]].sort_values(
        ["best_ontario", "market", "selection", "line", "decimal"], ascending=[False, True, True, True, False])


def american(decimal):
    return round((decimal - 1) * 100) if decimal >= 2 else round(-100 / (decimal - 1))
