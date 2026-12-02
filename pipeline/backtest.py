"""Verify pre-match scouting cards against a held-out VALORANT series."""

import argparse
from collections import Counter, defaultdict
from datetime import date
from math import dist

from .aggregate import CELL_SIZE, SIDES
from .baseline import ability_cards, load_corpus, select_series, write_json
from .config import output_path

FOCUS = {"signature_tendency", "notable_elevated"}


def verify_backtest(corpus, team_id, map_name, side, cutoff_date, eval_series):
    cutoff = date.fromisoformat(cutoff_date).isoformat()
    evaluation = next((series for series in corpus if series["id"] == eval_series), None)
    if evaluation is None:
        raise ValueError("Evaluation series is absent from the valid VALORANT corpus.")
    if not evaluation["date"] or evaluation["date"] <= cutoff:
        raise ValueError("Evaluation series must be dated after the pre-match cutoff.")
    pre_match = select_series(corpus, cutoff, exclude={eval_series})
    assert all(series["id"] != eval_series and series["date"] <= cutoff for series in pre_match)

    eval_rounds, eval_cells = Counter(), defaultdict(Counter)
    for team, map_, side_, agent, _, rounds, hits in evaluation["groups"]:
        if (team, map_, side_) == (team_id, map_name, side):
            eval_rounds[agent] += rounds
            for ability, window, x, y, count in hits:
                eval_cells[agent, ability, window][x, y] += count

    cards = []
    for card in ability_cards(pre_match, team_id, map_name, side):
        if card["classification"] not in FOCUS:
            continue
        cells = eval_cells[card["agent"], card["ability"], card["time_window"]]
        # With several equally common cells, report the shortest supported shift.
        top = min(cells, key=lambda cell: (-cells[cell], dist(card["cell"], cell), cell), default=None)
        hits, rounds = cells[card["cell"]], eval_rounds[card["agent"]]
        rate = hits / rounds if rounds else None
        if rate is None:
            status = "not_fielded"
        elif rate >= 0.50:
            status = "confirmed"
        elif rate >= 0.25:
            status = "partial"
        else:
            status = "adapted"
        shift = (dist(card["cell"], top) * CELL_SIZE / 100
                 if status == "adapted" and top is not None else None)
        cards.append(dict(card, eval_hits=hits, eval_rounds=rounds, eval_rate=rate, status=status,
                          eval_top_cell=top, shift_meters=shift))

    return dict(team_id=team_id, map_name=map_name, side=side, cutoff_date=cutoff,
                eval_series=eval_series, eval_date=evaluation["date"],
                pre_match_series_count=len(pre_match), cards=cards)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--team-id", required=True)
    parser.add_argument("--map", dest="map_name", required=True)
    parser.add_argument("--side", choices=sorted(SIDES), required=True)
    parser.add_argument("--cutoff-date", required=True)
    parser.add_argument("--eval-series", required=True)
    parser.add_argument("--data-dir")
    parser.add_argument("--baseline-cache", default="data_local/baseline_corpus.json")
    parser.add_argument("--out", required=True)
    args = parser.parse_args(argv)
    try:
        output = output_path(args.out)
        date.fromisoformat(args.cutoff_date)
        if output_path(args.baseline_cache) == output:
            raise ValueError("Use distinct paths for the output and baseline cache.")
        corpus = load_corpus(args.data_dir, args.baseline_cache)
        write_json(output, verify_backtest(corpus, args.team_id, args.map_name, args.side,
                                           args.cutoff_date, args.eval_series))
    except (OSError, ValueError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
