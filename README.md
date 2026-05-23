# NBA Distance-Adjusted Shot Value

Re-scores every NBA made field goal using a simple linear function of distance
from the basket, instead of the standard 2-or-3 system.

```
points(d) = 2 + d / 23.75
```

Where `d` is the shot distance in feet and `23.75` is the NBA top-of-arc
three-point distance. This gives:

| Shot                              | Distance     | Value  |
| --------------------------------- | ------------ | -----: |
| Dunk / layup                      | 0 ft         | 2.00   |
| Halfway to the arc                | ~11.9 ft     | 2.50   |
| Top of the arc                    | 23.75 ft     | 3.00   |
| Deep three                        | 28 ft        | 3.18   |
| Half-court heave                  | ~47 ft       | 3.98   |

Corner threes (22 ft) are worth ~2.93 — a feature, not a bug. The formula
rewards *distance*, not which side of a painted line you were on.

> **Note:** Free throws are not included. The NBA shot-chart API only returns
> field goals, so "PPG" here means *field-goal points per game*.

## Install

Requires Python 3.10+.

```bash
git clone https://github.com/tylerlacy/linear-nba.git
cd linear-nba
pip install -r requirements.txt
```

## Usage

The script has two subcommands.

### `player` — score a single player

```bash
python nba_shot_value.py player "Stephen Curry"
python nba_shot_value.py player "Kevin Durant" --season 2024-25
python nba_shot_value.py player "Luka Dončić" --season-type Playoffs
```

Output:

```
Player:           Stephen Curry
Season:           2025-26 (Regular Season)
Games (w/ FGA):   43
Made shots:       388
Standard points:  938
Custom points:    1010.62
Standard PPG:     21.81   (FG only, no FTs)
Custom PPG:       23.50   (FG only, no FTs)
Avg per make:     2.604
```

### `league` — rank every player and write a CSV

```bash
python nba_shot_value.py league                          # writes league_ppg.csv
python nba_shot_value.py league -o 2025-26.csv --min-games 40
python nba_shot_value.py league --season 2024-25
```

Defaults to the **most recent regular season** (auto-detected from today's date)
and writes a CSV sorted by `custom_ppg` descending. Columns:

```
rank, PLAYER_ID, PLAYER_NAME, games, made_shots,
standard_points, standard_ppg, custom_points, custom_ppg
```

Runtime is ~30–60 seconds (one request per team, with a polite delay between
calls). Bump `--request-delay` if you get rate-limited by stats.nba.com.

## Options

| Flag                      | Default       | Applies to       | Description                                |
| ------------------------- | ------------- | ---------------- | ------------------------------------------ |
| `--season`                | most recent   | both             | e.g. `2025-26`                             |
| `--season-type`           | Regular Season| `player`         | Regular Season, Playoffs, Pre Season, All Star |
| `--three-point-distance`  | 23.75         | both             | Reference distance in feet                 |
| `--output` / `-o`         | league_ppg.csv| `league`         | Output CSV path                            |
| `--min-games`             | 0             | `league`         | Filter out players below this game count   |
| `--request-delay`         | 0.6           | `league`         | Seconds to sleep between team requests     |

## Data source

All shot data comes from the public `stats.nba.com` endpoints via the
[`nba_api`](https://github.com/swar/nba_api) package
(`shotchartdetail` with `context_measure_simple="FGA"`).

## How it works

1. For each of the 30 teams, fetch every FGA in the season (one HTTP request
   per team rather than per player).
2. Filter to made shots (`SHOT_MADE_FLAG == 1`).
3. Apply `points(d) = 2 + d / 23.75` to each shot's `SHOT_DISTANCE` (in feet).
4. Count games per player as distinct `GAME_ID`s across all attempts (so a
   0-for-X game still counts).
5. Group by player, sum, and sort by custom PPG.

## License

MIT.
