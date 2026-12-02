# JetBrains Junie / Air Guidelines — Cloud9 x JetBrains 2026

Follow all compliance rules in `AGENTS.md` and the technical specification in `docs/SPEC-V2.1.md`:

1. **Zero Licensed GRID Data in Repo**: Never read, copy, stage, or commit any `.zst`, `.jsonl`, `meta/*.csv`, or derived reversible extracts into this repository. Keep the official starter dataset strictly outside the repo via `STL_DATA_DIR`.
2. **Aggregate-Only Public Demo**: Files under `web/` may contain only coarse 5m spatial aggregates, league baselines, round denominators, original vector map polygons, and summary ratios. Run `tests/test_compliance.py` before finishing any change touching `web/`.
3. **Zero Riot IP Artwork**: Never fetch or embed `valorant-api.com` images or Riot map/agent artwork. Use original occupancy-derived vector polygons and plain text labels.
4. **Python 3.14 Stdlib Only**: Keep `pipeline/` zero-dependency (Python 3.14 standard library only, including `compression.zstd`).
5. **Testing**: Use minimal synthetic fixtures for unit tests; run `python3.14 -m unittest discover -s tests -v` to verify every change.
