"""
Custom NBA shot-value calculator.

Pulls shot-chart data from the public stats.nba.com endpoints (via nba_api)
and re-scores every made shot with a linear distance-based formula:

    points(d) = 2 + d / D3

where d is the shot distance in feet and D3 is the NBA top-of-arc
three-point distance (23.75 ft). This gives:

    d = 0           -> 2.0   (dunk / at the rim)
    d = D3 / 2      -> 2.5   (halfway to the arc)
    d = D3          -> 3.0   (standard three)
    d > D3          -> > 3.0 (the deeper the shot, the more it is worth)

Note: NBA corner threes are only 22 ft from the hoop, so a made corner three
is worth slightly less than 3.0 under this formula. That is intentional --
the algorithm is purely a function of distance from the basket.
"""

from __future__ import annotations

import argparse
import sys
import time
from dataclasses import dataclass
from datetime import date

import pandas as pd
from nba_api.stats.endpoints import shotchartdetail
from nba_api.stats.static import players, teams

# NBA top-of-arc three-point distance in feet.
THREE_POINT_DISTANCE_FT = 23.75


@dataclass
class ShotValueResult:
    made_shots: int
    games: int                     # distinct games with at least one FGA
    standard_points: int           # what the league actually credited (2s and 3s)
    custom_points: float           # sum under the linear formula
    df: pd.DataFrame               # per-shot rows (makes only) with 'custom_points'

    @property
    def standard_ppg(self) -> float:
        return self.standard_points / self.games if self.games else 0.0

    @property
    def custom_ppg(self) -> float:
        return self.custom_points / self.games if self.games else 0.0


def custom_shot_value(distance_ft: float,
                      three_point_distance: float = THREE_POINT_DISTANCE_FT) -> float:
    """Return the custom point value for a shot at `distance_ft` from the hoop."""
    if distance_ft < 0:
        distance_ft = 0.0
    return 2.0 + distance_ft / three_point_distance


def _resolve_player_id(name: str) -> int:
    matches = players.find_players_by_full_name(name)
    if not matches:
        raise ValueError(f"No player found matching {name!r}")
    # Prefer an exact (case-insensitive) full-name match if available.
    exact = [p for p in matches if p["full_name"].lower() == name.lower()]
    pick = exact[0] if exact else matches[0]
    return int(pick["id"])


def _resolve_team_id_for_player(player_id: int, season: str) -> int:
    """shotchartdetail requires a team_id; 0 means 'all teams the player played for'."""
    # 0 works for league-wide / all-teams queries on this endpoint.
    return 0


def fetch_shots(player_name: str,
                season: str = "2023-24",
                season_type: str = "Regular Season") -> pd.DataFrame:
    """Pull every field-goal attempt for a player/season from stats.nba.com."""
    player_id = _resolve_player_id(player_name)
    team_id = _resolve_team_id_for_player(player_id, season)

    resp = shotchartdetail.ShotChartDetail(
        team_id=team_id,
        player_id=player_id,
        season_nullable=season,
        season_type_all_star=season_type,
        context_measure_simple="FGA",  # return all field-goal attempts
    )
    return resp.get_data_frames()[0]


def score_shots(shots: pd.DataFrame,
                three_point_distance: float = THREE_POINT_DISTANCE_FT) -> ShotValueResult:
    """Apply the custom scoring formula to a frame of shot attempts."""
    if shots.empty:
        return ShotValueResult(0, 0, 0, 0.0, shots)

    games = int(shots["GAME_ID"].nunique())

    # Keep only makes; SHOT_MADE_FLAG is 1 for makes, 0 for misses.
    made = shots[shots["SHOT_MADE_FLAG"] == 1].copy()
    if made.empty:
        return ShotValueResult(0, games, 0, 0.0, made)

    # SHOT_DISTANCE is already in feet for this endpoint.
    distances = made["SHOT_DISTANCE"].astype(float)
    made["custom_points"] = distances.apply(
        lambda d: custom_shot_value(d, three_point_distance)
    )

    # SHOT_TYPE is e.g. "2PT Field Goal" / "3PT Field Goal".
    standard = made["SHOT_TYPE"].map({"2PT Field Goal": 2, "3PT Field Goal": 3}).fillna(2)

    return ShotValueResult(
        made_shots=len(made),
        games=games,
        standard_points=int(standard.sum()),
        custom_points=float(made["custom_points"].sum()),
        df=made,
    )


def most_recent_regular_season(today: date | None = None) -> str:
    """Return the most recent NBA regular season as 'YYYY-YY'.

    NBA seasons start in October. From Oct-Dec we use the current calendar
    year as the start; from Jan-Sep we use the previous calendar year.
    """
    today = today or date.today()
    start_year = today.year if today.month >= 10 else today.year - 1
    return f"{start_year}-{(start_year + 1) % 100:02d}"


def fetch_league_shots(season: str,
                       season_type: str = "Regular Season",
                       request_delay: float = 0.6,
                       progress: bool = True) -> pd.DataFrame:
    """Fetch every FGA in the league for a season by looping over teams."""
    all_teams = teams.get_teams()
    frames: list[pd.DataFrame] = []
    for i, t in enumerate(all_teams, 1):
        resp = shotchartdetail.ShotChartDetail(
            team_id=t["id"],
            player_id=0,                  # 0 = all players on this team
            season_nullable=season,
            season_type_all_star=season_type,
            context_measure_simple="FGA",
        )
        df = resp.get_data_frames()[0]
        frames.append(df)
        if progress:
            print(f"[{i:>2}/{len(all_teams)}] {t['full_name']:<25} "
                  f"{len(df):>5} shots", file=sys.stderr)
        if request_delay and i < len(all_teams):
            time.sleep(request_delay)
    if not frames:
        return pd.DataFrame()
    return pd.concat(frames, ignore_index=True)


def rank_players(shots: pd.DataFrame,
                 three_point_distance: float = THREE_POINT_DISTANCE_FT,
                 min_games: int = 0) -> pd.DataFrame:
    """Aggregate league-wide shot data into a per-player ranking by custom PPG."""
    if shots.empty:
        return pd.DataFrame()

    # Games per player = distinct GAME_IDs across all attempts.
    games_per_player = shots.groupby("PLAYER_ID")["GAME_ID"].nunique()

    made = shots[shots["SHOT_MADE_FLAG"] == 1].copy()
    made["custom_points"] = made["SHOT_DISTANCE"].astype(float).apply(
        lambda d: custom_shot_value(d, three_point_distance)
    )
    made["standard_points"] = made["SHOT_TYPE"].map(
        {"2PT Field Goal": 2, "3PT Field Goal": 3}
    ).fillna(2).astype(int)

    grouped = (
        made.groupby(["PLAYER_ID", "PLAYER_NAME"], as_index=False)
            .agg(made_shots=("custom_points", "size"),
                 standard_points=("standard_points", "sum"),
                 custom_points=("custom_points", "sum"))
    )
    grouped["games"] = grouped["PLAYER_ID"].map(games_per_player).astype(int)
    grouped["standard_ppg"] = grouped["standard_points"] / grouped["games"]
    grouped["custom_ppg"] = grouped["custom_points"] / grouped["games"]

    if min_games > 0:
        grouped = grouped[grouped["games"] >= min_games]

    grouped = (grouped.sort_values("custom_ppg", ascending=False)
                      .reset_index(drop=True))
    grouped.insert(0, "rank", grouped.index + 1)

    # Round float columns for a tidy CSV.
    grouped["custom_points"] = grouped["custom_points"].round(3)
    grouped["standard_ppg"] = grouped["standard_ppg"].round(3)
    grouped["custom_ppg"] = grouped["custom_ppg"].round(3)
    return grouped[["rank", "PLAYER_ID", "PLAYER_NAME", "games", "made_shots",
                    "standard_points", "standard_ppg",
                    "custom_points", "custom_ppg"]]


def _add_common_args(p: argparse.ArgumentParser) -> None:
    p.add_argument(
        "--three-point-distance",
        type=float,
        default=THREE_POINT_DISTANCE_FT,
        help="Reference 3pt distance in feet (default: 23.75)",
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[1])
    sub = parser.add_subparsers(dest="command", required=True)

    p_player = sub.add_parser("player", help="Score a single player")
    p_player.add_argument("player", help='Player full name, e.g. "Stephen Curry"')
    p_player.add_argument("--season", default=most_recent_regular_season(),
                          help="Season, e.g. 2025-26 (default: most recent)")
    p_player.add_argument("--season-type", default="Regular Season",
                          choices=["Regular Season", "Playoffs",
                                   "Pre Season", "All Star"])
    _add_common_args(p_player)

    p_league = sub.add_parser(
        "league",
        help="Rank every player in the league by custom PPG and write a CSV "
             "(most recent regular season).",
    )
    p_league.add_argument("--output", "-o", default="league_ppg.csv",
                          help="Output CSV path (default: league_ppg.csv)")
    p_league.add_argument("--season", default=None,
                          help="Override season (default: most recent regular)")
    p_league.add_argument("--min-games", type=int, default=0,
                          help="Filter out players below this game count")
    p_league.add_argument("--request-delay", type=float, default=0.6,
                          help="Seconds to sleep between team requests")
    _add_common_args(p_league)

    args = parser.parse_args(argv)

    if args.command == "player":
        shots = fetch_shots(args.player, args.season, args.season_type)
        result = score_shots(shots, args.three_point_distance)
        print(f"Player:           {args.player}")
        print(f"Season:           {args.season} (Regular Season)"
              if args.season_type == "Regular Season"
              else f"Season:           {args.season} ({args.season_type})")
        print(f"Games (w/ FGA):   {result.games}")
        print(f"Made shots:       {result.made_shots}")
        print(f"Standard points:  {result.standard_points}")
        print(f"Custom points:    {result.custom_points:.2f}")
        if result.games:
            print(f"Standard PPG:     {result.standard_ppg:.2f}   (FG only, no FTs)")
            print(f"Custom PPG:       {result.custom_ppg:.2f}   (FG only, no FTs)")
        if result.made_shots:
            print(f"Avg per make:     {result.custom_points / result.made_shots:.3f}")
        return 0

    # league mode
    season = args.season or most_recent_regular_season()
    print(f"Fetching league-wide shots for {season} Regular Season ...",
          file=sys.stderr)
    shots = fetch_league_shots(season, "Regular Season",
                               request_delay=args.request_delay)
    ranked = rank_players(shots, args.three_point_distance, args.min_games)
    ranked.to_csv(args.output, index=False)
    print(f"Wrote {len(ranked)} players to {args.output}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
