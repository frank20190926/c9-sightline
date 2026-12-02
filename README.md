# C9 Sightline

A one-page VALORANT scouting brief that tells a coach which opponent habits are worth preparing for, and which ones every team does anyway.

Built for the Sky's The Limit 2026 Cloud9 x JetBrains hackathon, Category 1 (VALORANT tactical scouting), on the official GRID Game Changers and Masters data.

- Live demo: https://frank20190926.github.io/c9-sightline/
- Source: https://github.com/frank20190926/c9-sightline
- Workflow write-up for the JetBrains bonus prize: [AI_SHOWCASE.md](AI_SHOWCASE.md)

## The problem

Scouting tools list what a team does most often. Most of that list is not scouting. A Viper on Lotus defense throws her toxic screen from the same spot in 71 of 71 rounds, which looks like a hard read until you check the rest of the league: 93.6% of Lotus defender rounds with Viper across the corpus show the same cast in that exact 5 m cell, and 97% counting the neighboring 3×3 cells. The spot belongs to the map, so it says little about this team.

C9 Sightline compares every habit against the league on the same map, side, agent, ability and time window. A habit only reaches the coach's page if this team does it much more often than everyone else does.

## What it shows

Each brief has three columns.

- **Prep focus.** Habits where the team's rate is far above the league rate, with the hit count behind them (for example 67/76 rounds).
- **Don't over-prep.** League defaults and unstable setups, grayed out. A master toggle, "Hide League Defaults & Routine Noise", removes them from the map.
- **Our own tells.** The same analysis run on Cloud9 GC itself, so the team can see what opponents will see.

The map is drawn from original vector outlines. A direction ray shows aim only. Landing locations are not in the data, so the page never claims them.

## Results

### Rolling backtest over the whole corpus

Every prediction is built only from matches played before a given day, then checked against that team's next match on that map.

| Item | Value |
|---|---|
| Series scanned | 857 |
| Valid series | 817 (40 excluded as invalid or incomplete) |
| Teams scored | 98 |
| Match days | 239 |
| Held-out team-maps | 3,014 |
| Naive habits tested | 1,746 |

Of the 1,746 naive habits, 76.2% are filtered out: 533 fall below the prep bar and 797 are league defaults. 416 are kept as focus signals (136 Signature, 280 Notably elevated).

| Group | Habits | Next-match rate | League rate | Lift |
|---|---|---|---|---|
| Focus signals (kept) | 416 | 56.7% | 23.5% | +33.2 pp |
| League defaults (filtered) | 797 | 75.4% | 78.5% | −3.1 pp |
| All naive habits | 1,746 | 62.3% | 53.1% | +9.2 pp |

The lift column is the difference of the displayed values, so it matches the numbers in the UI. League defaults repeat at about the league rate, so they tell a coach nothing about this opponent. The kept signals repeat at more than twice the league rate.

### Featured case: FlyQuest Red on Haven defense

The brief is frozen on 2026-07-19. The result is evaluated on 2026-07-20, when FlyQuest Red beat Cloud9 GC 13 to 9 on Haven, a Cloud9 GC map pick.

| Habit | Before the match | League | Gap | Next match |
|---|---|---|---|---|
| melya, Viper toxic screen | 91% | 29% | +62 pp | 11 of 12 rounds hit |
| Jazzyk1ns, Killjoy alarmbot | 67% | 12% | +55 pp | 8 of 12 rounds hit |
| melya, Viper poison cloud | 73% | 5% | +68 pp | 0 of 12, adapted by about 25 m to C Front / Garage Window |

The third row is a miss, and it stays in the demo. The team changed its setup against Cloud9 GC, and the page marks it as adapted rather than hiding it.

### Self-scout: Cloud9 GC

sarie's Lotus attack toxic screen appears in 67 of 76 rounds (88%) against a 16% league rate, a gap of +72 pp. On Pearl defense, with 2 maps on file, nothing clears either prep bar, so the Prep focus column is left empty on purpose.

## How a habit is classified

A habit is a team casting an ability from a 5 m map cell in a time window, as a share of that team's rounds on the map and side with that agent.

1. The league rate pools the 3×3 neighborhood of cells across all other teams, using the same map, side, agent, ability and time window. It needs at least 100 league rounds and 5 teams with 10 or more rounds each.
2. `league_default`: league rate of 50% or more.
3. `signature_tendency`: team rate of 50% or more, league rate of 15% or less, at least 15 rounds and 3 series.
4. `notable_elevated`: team rate of 50% or more, league rate between 15% and 50%, lift of 35 pp or more, at least 15 rounds and 3 series.
5. A team-level cutoff date and a current-roster window keep old lineups out of the denominators.

Casts made during the buy phase are logged by the data as off-grid. The loader attributes them to the round when the cast falls between 60 seconds before and 5 seconds after that round's freeze end. Casts it cannot place are counted in the audit, not dropped.

Full details are in [docs/SPEC-V2.1.md](docs/SPEC-V2.1.md).

## Data and licensing

- The GRID starter data is licensed for the hackathon and is not in this repository. Point to your own copy with the `STL_DATA_DIR` environment variable.
- The public demo bundle (`web/data/demo_bundle.json`) holds only coarse 5 m aggregates, league baselines, round counts and ratios. It contains no event-level records and no Riot artwork.
- Map outlines are generated from aggregate walkable occupancy of the full corpus. Labels are plain text.
- `tests/test_compliance.py` fails the build if anything under `web/` contains raw-event keys, timestamps tied to players and coordinates, data-file extensions, or Riot image URLs.
- Contributor and AI-agent rules are in [AGENTS.md](AGENTS.md) and [.junie/guidelines.md](.junie/guidelines.md).

## Run it

The demo is static. No build step.

```bash
python3 -m http.server --directory web 8000
```

Then open http://localhost:8000.

Tests (34 unit and compliance tests):

```bash
python3.14 -m unittest discover -s tests -v
```

Reproducing the FlyQuest Red backtest from raw data needs your own copy of the GRID starter data:

```bash
export STL_DATA_DIR=/path/to/stl-hackathon-2026-grid-starter
python3.14 -m pipeline.backtest --team-id 52324 --map haven --side defender \
  --cutoff-date 2026-07-19 --eval-series 2972883 \
  --out data_local/backtest_flyquest_haven.json
```

Python 3.14 is required. The pipeline uses only the standard library, including `compression.zstd`, so there is nothing to install. Shared PyCharm run configurations for both commands are in `.idea/runConfigurations/`.

## Layout

| Path | Contents |
|---|---|
| `pipeline/` | Loader, league baseline, backtest, rolling evaluation, map geometry, demo exporter |
| `tests/` | Unit tests on synthetic fixtures, plus the compliance gate |
| `web/` | Static coach brief (HTML, CSS, JavaScript) and `data/demo_bundle.json` |
| `docs/` | Engineering spec |
| `data_local/` | Gitignored local caches |

## Known limits

- Cast dots show where an ability was thrown from. Where it landed is not in the data. Omen map-targeted smokes and Astra utility show origin only.
- Position data is 5 Hz for 2026 Game Changers and Masters and 1 Hz for VCT Americas 2025.
- The backtest scores one next match per team and map. Teams with few games on a map produce few predictions.
- Focus signals hold up on average, not every time. About 21% of them adapted in the next match.

## License

MIT. See [LICENSE](LICENSE).
