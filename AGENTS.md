# AGENTS.md — Cloud9 x JetBrains 2026 Hackathon Project Rules

This repository contains the source code, tests, documentation, and compliant aggregate summaries for our **Sky's The Limit 2026 – Cloud9 x JetBrains Hackathon** (Category 1: VALORANT Tactical Scouting) submission.

## Hard Compliance Rules (GRID Hackathon Data License)

1. **NEVER commit licensed GRID data or reversible extracts.**
   - Do not stage, commit, upload, or mirror any `.zst`, `.jsonl`, `meta/*.csv`, `.parquet`, `.sqlite`, `.db`, `.duckdb`, or any copy of `stl-hackathon-2026-grid-starter/`.
   - Keep the official GRID starter repository strictly outside this project directory and access it only through `STL_DATA_DIR` (default `../stl-hackathon-2026-grid-starter`).
   - Write all local caches and intermediate outputs exclusively under the gitignored `data_local/` directory.
   - Before every commit, inspect `git diff --cached --name-only` and verify zero restricted files are staged. Never run `git add -A` or `git add .` blindly.

2. **Public demo artifacts must pass aggregate-only compliance checks.**
   - Static demo JSON committed for judge evaluation may contain only coarse spatial aggregates (e.g., 5m grid counts, league baselines, round denominators, and summary ratios).
   - Never embed event-level triplets `(timestamp, player, coordinates)` or raw match feeds in public web bundles.
   - Run the automated compliance test before updating any public demo artifact.

3. **AI coding agent & model data hygiene (License §3(c)).**
   - Do not paste raw GRID event logs or `meta/` dumps into external AI prompts.
   - Use minimal synthetic fixtures for unit tests and AI debugging sessions; run real corpus aggregation locally via deterministic Python scripts.
   - Ensure training/retention opt-out settings remain enabled on all AI tools used during development.

4. **Riot Games IP hygiene.**
   - Do not commit or display scraped Riot images or third-party unofficial API map/agent artwork (e.g., `valorant-api.com` images).
   - Generate original vector map outlines directly from aggregate walkable occupancy grids and use plain text labels for agent names and map callouts.

5. **Data contract reminders (from official GRID `AGENTS.md`).**
   - Filter out invalid sessions (`session_valid != True`, including invalidated series `2855902`).
   - Split multi-session files at each `grid-started-feed` (e.g., `2855006`, `2890336`).
   - Roll back abandoned/restarted maps on `series-!started-game` by `game_id`.
   - Preserve buy-phase casts (`in_grid: false` in `val-ability-supplements`) with explicit attribution rather than silently dropping them.
   - Fall back to the nearest valid frame (smaller `|offset_ms|`) whenever supplement `quality == "gap_exceeded"`.
   - Separate 5 Hz (2026 GC / Masters) and 1 Hz (VCT Americas 2025) sampling rates and join teams by `team_id`, never by team name string.
