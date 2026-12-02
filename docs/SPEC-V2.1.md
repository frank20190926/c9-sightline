# C9 Sightline — V2.1 Engineering Spec

> **Purpose**: Authoritative technical specification for implementing the V2.1 League-Baseline Tactical Scouting Engine, Backtest Verifier, Original Vector Map Generator, and Public-Demo Compliance Gate (Category 1).
>
> **Compliance**: Must obey [AGENTS.md](../AGENTS.md) at all times. Zero raw GRID files, zero event-level triplets `(timestamp, player, coordinates)`, and zero scraped Riot/third-party artwork in git or public web bundles.

---

## 1. Verified Storyline & Ground-Truth Numbers (2026-12-02)

Cross-checked deterministically on the local GRID starter corpus (`$STL_DATA_DIR`, stored outside this repository) and verified against VLR.gg (`https://www.vlr.gg/715216`, *Game Changers 2026: NA Stage 2, Swiss R2, 2026-07-20, Patch 12.11, C9 pick Haven, FlyQuest RED 13–9*) and official in-game coordinate axes.

### 1.1 Opponent Spotlight: FlyQuest Red (`team_id=52324`) vs Cloud9 GC (`team_id=3429`) — Haven Defense
Pre-match cutoff **`2026-07-19`** (prior roster-matched series with Viper + Killjoy: `2934512`, `2934536`, `2934538`, `2934566`, `2934574`) revealed against **`2026-07-20`** (`series_id=2972883`, Haven 9–13 loss on Cloud9 GC's map pick):

| Signal | Player & Agent | 5m Cell | Official Map Callout | Pre-Match Rate vs League Baseline | 2026-07-20 Outcome | `in_grid=false` Delta |
|---|---|---|---|---|---|---|
| **Signature Setup 1** | `melya` (Viper `toxic-screen`) | `(2, -17)`, median aim `358.9°` (`+X`) | **B Front / Mid Entrance → cutting across A Sewer toward A Site** | Pre-match 58/64 (91%, 5/5 series); all 6 Viper series 69/76 (91%) vs **29% league** | **11/12 rounds hit** | `0` missing |
| **Signature Setup 2** | `Jazzyk1ns` (Killjoy `alarmbot`) | `(4, -18)` | **B Site Right Front Door (B–A Sewer choke)** | All 6 series 51/76 (67%) vs **12% league** | **8/12 rounds hit** (+3 adjacent B cells) | `1` in Defender Spawn `(6, -27)` |
| **Live Adaptation / Counter-Read** | `melya` (Viper `poison-cloud`) | `(1, -21)` → shifted to `(-5..-2, -17)` | **B Back / C Link** → shifted 15–30m to **C Front / C Garage Window** | Pre-match 47/64 (73%, 5/5 series) vs **5% league** | **0/12 at `(1, -21)`** (complete adaptation vs C9 GC) | `0` missing |

### 1.2 Cloud9 GC Self-Scout (`team_id=3429`) — Lotus Attack
| Signal | Player & Agent | 5m Cell | Official Map Callout | Rate vs League Baseline | `in_grid=false` Delta |
|---|---|---|---|---|---|
| **Self-Scout Vulnerability** | `sarie` (Viper `toxic-screen`) | `(3, 5)` | **A Lobby Approach (Attacker Spawn–A Lobby corner)** | **67/76 (88%, 7/7 series)** vs **16% league** | `0` missing |

### 1.3 Removed V2.0 False Positives (Replaced by League-Default Gray-Out)
- `sarie` Lotus Defender Viper `toxic-screen` (`71/71`): **93.6% league default** (97% with 3×3 neighbors) → classified `league_default` and hidden when **"Hide League Defaults & Routine Noise"** is toggled ON.
- `neT` Bind Defender Viper `toxic-screen` (`24/24`): **83% league default**.
- `sarie` Haven Attacker Cypher `trapwire` (`33/43`): **91.6% league pre-freeze default** (56% same zone).
- `marceline` Pearl Defender sniper `8:1` FK/FD (2 maps) and `yunie` Vyse Lotus "adaptation" (unstable across series): removed.

---

## 2. Core Python Engine Specification (`pipeline/`)

Build all modules below using Python 3.14 standard library only (zero third-party runtime dependencies).

### 2.1 Buy-Phase Off-Grid Attribution (`pipeline/loader.py`)
- Extend `read_supplement()` and `read_series()` to retain `in_grid == False` ability casts instead of discarding them.
- Attribution rule: match each `in_grid == False` record (`game_id`, `player_id`, `occurred_at`) to the earliest completed round in the same `game_id` where `freeze_end - 60s <= t_cast <= freeze_end + 5s`, provided `player_id` is active in that round.
- Unmatched `in_grid == False` records are counted explicitly in `audit["off_grid_unattributed"]` and never silently dropped.
- Preserve `in_grid=False` flag on `Event` and count `audit["off_grid_attributed"]`.

### 2.2 League Baseline & Deviation Engine (`pipeline/baseline.py`)
- **Corpus Scan**: Stream all valid VALORANT series in `STL_DATA_DIR` (using `ProcessPoolExecutor` for fast multi-core local runs; ~2–3 min for 857 series).
- **Roster-Cutoff Filtering**: When profiling a target team on `(map, side, agent)`, support an optional `--as-of YYYY-MM-DD` cutoff and automatic current-roster window (matching the team's active agent/player lineup from the latest series on or before the cutoff, so stale pre-roster-change games are not mixed into current scouting denominators).
- **Denominator (`team_rounds`)**: Completed valid rounds for `(team_id, map, side)` where `agent` is fielded by `team_id` (within the selected date/roster window).
- **Numerator (`hit_rounds`)**: Distinct rounds with ≥1 cast of `ability` by that `agent` in `(time_window, cell)` (deduplicated per round).
- **League Baseline (`league_rate`)**: Computed across **all other teams (`t != team_id`)** on the same `(map, side, agent, ability, time_window)` pooled over the **3×3 cell neighborhood** `(cx + dx, cy + dy)` for `dx, dy in (-1, 0, 1)`, divided by total league rounds for `(map, side, agent)` across other teams.
  - Eligibility floor: require `league_rounds >= 100` and `league_teams >= 5` (teams with ≥10 rounds) before assigning a baseline classification; otherwise tag `insufficient_league_sample`.
- **Three-Tier Classification**:
  - `league_default`: `league_rate >= 0.50` (grayed out by default; hidden by the **"Hide League Defaults & Routine Noise"** toggle).
  - `signature_tendency`: `team_rate >= 0.50`, `league_rate <= 0.15`, `team_rounds >= 15`, `series_count >= 3` (highlighted in **"Prep Focus"**).
  - `alternative_setup`: `league_rate >= 0.80` and `team_rate <= league_rate - 0.35` (team conspicuously avoids a near-universal league default).
  - `notable_elevated`: `team_rate >= 0.50`, `0.15 < league_rate < 0.50`, `lift = team_rate - league_rate >= 0.35`, `team_rounds >= 15`, `series_count >= 3` (e.g., `melya` Haven wall `91% vs 29%`, `+62pp` lift).

### 2.3 Pre-Match Backtest Verifier (`pipeline/backtest.py`)
- Accepts `--team-id 52324 --map haven --side defender --cutoff-date 2026-07-19 --eval-series 2972883`.
- Builds pre-match brief strictly from series with `date <= cutoff_date` (zero leakage from `eval_series`).
- Evaluates each pre-match `signature_tendency` / `notable_elevated` card against `eval_series`, outputting aggregate-only verification counts:
  - `eval_hits` / `eval_rounds` (e.g., `11/12`, `8/12`, `0/12`)
  - `status`: `confirmed` (`eval_rate >= 0.50`), `partial` (`0.25 <= eval_rate < 0.50`), or `adapted` (`eval_rate < 0.25`, with aggregate distance shift in meters between pre-match centroid and eval centroid).

### 2.4 Original Zero-IP Vector Map Generator (`pipeline/map_geometry.py`)
- Generates clean, original SVG/JSON map outlines strictly from league-wide walkable occupancy grids (no Riot images, no `valorant-api.com` artwork).
- **Outlier Rejection**: Filter out off-map staging/spawn-room coordinates (e.g., Haven `X = -102`) by retaining only the largest 4-connected occupancy component with cell visit count ≥ threshold.
- **Coordinate Projection**: Align every map to canonical in-game minimap orientation (`u = y * xMul + xAdd`, `v = x * yMul + yAdd` in `[0, 1] × [0, 1]`):
  - **Haven**: Defender Spawn left (`u≈0.14`), Attacker Spawn right (`u≈0.90`), A Site top (`v≈0.17`), B Site center (`v≈0.50`), C Site bottom (`v≈0.82`).
  - **Lotus**: Defender Spawn top (`v≈0.22`), Attacker Spawn bottom (`v≈0.82`), C Site left (`u≈0.15`), B Site center (`u≈0.50`), A Site right (`u≈0.86`).
  - **Pearl**: Defender Spawn top (`v≈0.05`), Attacker Spawn bottom (`v≈0.96`), B Site left (`u≈0.26`), A Site right (`u≈0.92`).
- **Semantic Regions**:
  - Walkable footprint polygon(s) extracted via marching-squares / boundary tracing + Douglas–Peucker simplification.
  - Bomb sites (`A`, `B`, `C`) derived automatically from aggregate `player-completed-plantBomb` cell clusters.
  - Attacker / Defender spawn zones derived automatically from pre-freeze-end position clusters.
  - Hand-curated text callout labels for the 3 featured maps (`Haven`, `Lotus`, `Pearl`), plain text agent names only.

### 2.5 Public Demo Exporter & Automated Compliance Gate (`pipeline/export_demo.py` & `tests/test_compliance.py`)
- Outputs a compact static bundle (`web/data/demo_bundle.json`) for the featured matchups (FlyQuest Red Haven pre-match + 07-20 backtest, Cloud9 GC Lotus self-scout, plus league-baseline sniper card).
- **Automated Compliance Test (`tests/test_compliance.py`)** runs as a hard CI / pre-build gate and **fails** if any file under `web/` contains:
  - Prohibited keys: `occurred_at`, `occurredAt`, `timestamp`, `grid_event_id`, `sequenceNumber`, `player_id`, `frame_before`, `frame_after`, `interpolated`, `velocity`.
  - Event-level triplets `(timestamp/iso-date, player, raw_x/y)` or arrays resembling raw event streams.
  - Restricted file extensions (`.zst`, `.jsonl`, `.parquet`, `.sqlite`, `.db`) or references to `valorant-api.com` / Riot image URLs.

---

## 3. Coach One-Page Brief UI (`web/`)

Three "10-second wow" moments (designed for non-gamer executives and esports coaches alike):
1. **"Hide League Defaults & Routine Noise" Master Toggle**: Instant visual denoising on the original vector map—dozens of muted gray league-default dots fade away, leaving only 2–3 glowing team-signature markers with hard labels (`91% vs 29% league`, `67% vs 12% league`).
2. **`2026-07-19` Pre-Match Backtest Reveal**: Toggle between *Pre-Match Brief (Jul 19)* and *Reveal Jul 20 Result (C9 GC 9–13 Haven)*—showing `melya` wall `11/12 HIT`, `Jazzyk1ns` alarmbot `8/12 HIT`, and `melya` poison cloud `0/12 ADAPTED (shifted 15–30m to C Front)`.
3. **Three-Column Coach Brief**:
   - **Prep Focus**: High-lift team-specific tendencies + priority VOD check hints.
   - **Don't Over-Prep**: League-wide defaults (`>=50%` league) & unstable setups.
   - **Our Own Tells (Self-Scout)**: Cloud9 GC `sarie` Lotus A-Lobby attack wall (`88% vs 16% league`) + 1 Sniper Profile card with league percentile context.
   - Four-tier data honesty notes (e.g., Omen smoke origin-only, 1 Hz vs 5 Hz cadence, cast-origin vs landing-location caveat) live cleanly in tooltips and a dedicated Methodology drawer.

---

## 4. PyCharm Professional Workspace Setup

1. Open the repository root in **PyCharm Professional** with a Python 3.14 interpreter (`python3.14`).
2. Add shared `.idea/runConfigurations/` XML files (committed cleanly via `.gitignore` allowlist):
   - `Run All Tests (Unit + Compliance)` (`python3.14 -m unittest discover -s tests -v`)
   - `Verify FlyQuest Red Backtest (Local GRID)` (runs `pipeline.backtest` against `STL_DATA_DIR`)
3. Core modules and verification milestones implemented under `AGENTS.md`:
   - **Task 1**: Implement `in_grid=false` buy-phase attribution in `pipeline/loader.py` + synthetic tests.
   - **Task 2**: Implement `pipeline/baseline.py` & `pipeline/backtest.py` (league-baseline filtering vs. focus signals) + synthetic tests.
   - **Task 3**: Implement `pipeline/map_geometry.py` (original vector outline generator with outlier filtering) + `tests/test_compliance.py` hard gate.
   - **Task 4**: Build `web/` static coach brief UI consuming `web/data/demo_bundle.json`, verified by independent screenshot review.
