"""Build roster-aware scouting cards from compact per-series VALORANT counts."""

import argparse
import json
import os
import tempfile
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from datetime import date
from itertools import product
from pathlib import Path

from .aggregate import SIDES, cell
from .config import data_directory, output_path
from .loader import Index, SNIPERS, epoch, time_bucket

WINDOWS = {"pre", "0-20s"}
CACHE_VERSION = 1
_WORKER_INDEX = None


def summarize_series(series_id, series):
    """Group round counts by team/map/side/agent and active agent holders.

    Each group stores its roster, denominator and round-deduplicated cell counts.
    The cache contains no round records, cast times or raw positions.
    """
    rounds, hits, defenders, sniper_hits = Counter(), defaultdict(Counter), Counter(), defaultdict(Counter)
    names = {}
    for game in series.games:
        for rnd in game.rounds.values():
            roster = defaultdict(set)
            for pid, (team, name, agent) in rnd.players.items():
                side = rnd.sides.get(team)
                if side in SIDES and agent != "unknown":
                    roster[team, game.name, side, agent].add(pid)
                    names[pid] = name
                if side == "defender" and rnd.opening.get(pid, frozenset()) & SNIPERS:
                    sniper_hits[team, game.name][pid] += 1
                    names[pid] = name
            for team, side in rnd.sides.items():
                if side == "defender":
                    defenders[team, game.name] += 1
            keys = {dims: (*dims, tuple(sorted(players))) for dims, players in roster.items()}
            rounds.update(keys.values())
            observed = defaultdict(set)
            if rnd.freeze_end is not None:
                for event in rnd.events:
                    if not event.ability or event.position is None or event.actor not in rnd.players:
                        continue
                    window = time_bucket(event.time - rnd.freeze_end)
                    if window in WINDOWS:
                        team, _, agent = rnd.players[event.actor]
                        key = keys.get((team, game.name, rnd.sides.get(team), agent))
                        if key:
                            observed[key].add((event.ability, window, *cell(event.position)))
            for key, values in observed.items():
                hits[key].update(values)

    return {
        "id": series_id, "start_time": series.start_time, "date": series.date,
        "names": names,
        "groups": [[*key, count, [list(cast) + [n] for cast, n in sorted(hits[key].items())]]
                   for key, count in sorted(rounds.items())],
        "snipers": [[*key, count, sorted(sniper_hits[key].items())]
                    for key, count in sorted(defenders.items())],
    }


def _init_worker(root):
    global _WORKER_INDEX
    _WORKER_INDEX = Index(root)


def _scan_series(series_id):
    series = _WORKER_INDEX.load(series_id)
    return summarize_series(series_id, series) if series.games else None


def scan_corpus(root, workers=None):
    """Scan every indexed VALORANT series in stable series-ID order."""
    root = data_directory(root)
    index = Index(root)
    with ProcessPoolExecutor(max_workers=workers or min(os.process_cpu_count() or 1, 8),
                             initializer=_init_worker, initargs=(root,)) as pool:
        return [summary for summary in pool.map(_scan_series, sorted(index.series), chunksize=1)
                if summary is not None]


def write_json(path, payload):
    path = output_path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=path.parent) as directory:
        staging = Path(directory) / path.name
        with staging.open("w", encoding="utf-8") as stream:
            json.dump(payload, stream, separators=(",", ":"), allow_nan=False)
            stream.write("\n")
        staging.replace(path)


def load_corpus(root=None, cache=None, workers=None):
    """Reuse a local aggregate cache, or populate it after a complete scan."""
    root = data_directory(root)
    path = output_path(cache) if cache else None
    if path and path.is_file():
        with path.open(encoding="utf-8") as stream:
            payload = json.load(stream)
        if payload.get("version") != CACHE_VERSION or payload.get("source") != str(root):
            raise ValueError("Baseline cache source or format mismatch. Use a fresh cache path.")
        return payload["series"]
    series = scan_corpus(root, workers)
    if path:
        write_json(path, {"version": CACHE_VERSION, "source": str(root), "series": series})
    return series


def select_series(corpus, as_of=None, exclude=()):
    cutoff = date.fromisoformat(as_of).isoformat() if as_of is not None else None
    return [series for series in corpus if series["id"] not in exclude
            and (cutoff is None or (series["date"] and series["date"] <= cutoff))]


def classify_deviation(team_rate, league_rate, team_rounds, series_count, league_rounds, league_teams):
    if league_rounds < 100 or league_teams < 5:
        return "insufficient_league_sample"
    enough = team_rounds >= 15 and series_count >= 3
    # An alternative is the specific exception within near-universal league defaults.
    if enough and league_rate >= 0.80 and team_rate <= league_rate - 0.35:
        return "alternative_setup"
    if league_rate >= 0.50:
        return "league_default"
    if enough and team_rate >= 0.50:
        if league_rate <= 0.15:
            return "signature_tendency"
        if team_rate - league_rate >= 0.35:
            return "notable_elevated"
    return "standard"


def _add_hits(counter, rows):
    for ability, window, x, y, n in rows:
        counter[ability, window, x, y] += n


def ability_cards(series_list, team_id, map_name=None, side=None):
    """Compare the target's current agent holders with the untrimmed league."""
    target = defaultdict(list)
    map_series = defaultdict(set)
    league_round_counts = defaultdict(Counter)
    league_hits = defaultdict(Counter)
    names = {}
    for series in series_list:
        for team, map_, side_, agent, players, rounds, hits in series["groups"]:
            if team == team_id:
                map_series[map_].add(series["id"])
            if (map_name and map_ != map_name) or (side and side_ != side):
                continue
            key = map_, side_, agent
            if team == team_id:
                target[key].append((series, players, rounds, hits))
                names.update(series["names"])
            else:
                league_round_counts[key][team] += rounds
                _add_hits(league_hits[key], hits)

    cards = []
    for (map_, side_, agent), groups in sorted(target.items()):
        latest = max((group[0] for group in groups),
                     key=lambda series: (epoch(series["start_time"]) if series["start_time"]
                                         else float("-inf"), series["id"]))["id"]
        current = {pid for series, players, _, _ in groups if series["id"] == latest for pid in players}
        roster_series = set()
        team_rounds = 0
        team_hits = Counter()
        for series, players, rounds, hits in groups:
            if current.intersection(players):
                roster_series.add(series["id"])
                team_rounds += rounds
                _add_hits(team_hits, hits)
        series_count = len(roster_series)
        total_map_series = len(map_series[map_])
        key = map_, side_, agent
        counts = league_round_counts[key]
        league_rounds = counts.total()
        league_teams = sum(n >= 10 for n in counts.values())
        other_hits = league_hits[key]
        for ability, window, x, y in sorted(team_hits.keys() | other_hits.keys()):
            hit_rounds = team_hits[ability, window, x, y]
            team_rate = hit_rounds / team_rounds
            pooled = sum(other_hits[ability, window, x + dx, y + dy]
                         for dx, dy in product((-1, 0, 1), repeat=2))
            league_rate = min(pooled / league_rounds, 1.0) if league_rounds else 0.0
            classification = classify_deviation(team_rate, league_rate, team_rounds, series_count,
                                                league_rounds, league_teams)
            if not hit_rounds and classification != "alternative_setup":
                continue
            cards.append(dict(team_id=team_id, map_name=map_, side=side_, agent=agent,
                              players=[names[pid] for pid in sorted(current)],
                              ability=ability, time_window=window, cell=(x, y),
                              hit_rounds=hit_rounds, team_rounds=team_rounds, team_rate=team_rate,
                              series_count=series_count, roster_series_count=series_count,
                              total_map_series_count=total_map_series, league_rate=league_rate,
                              league_rounds=league_rounds, league_teams=league_teams,
                              classification=classification))
    return cards


def _quantile(sorted_rates, q):
    index = (len(sorted_rates) - 1) * q
    low = int(index)
    high = min(low + 1, len(sorted_rates) - 1)
    return sorted_rates[low] + (sorted_rates[high] - sorted_rates[low]) * (index - low)


def sniper_profiles(series_list, team_id, map_name=None):
    """Compare each team's most frequent defender sniper holder over all defender rounds."""
    rounds, hits, names = Counter(), defaultdict(Counter), {}
    for series in series_list:
        for team, map_, total, holders in series["snipers"]:
            if map_name and map_ != map_name:
                continue
            rounds[team, map_] += total
            hits[team, map_].update(dict(holders))
            names.update(series["names"])
    league = defaultdict(list)
    targets = {}
    for (team, map_), total in sorted(rounds.items()):
        if total < 20:
            continue
        holder_counts = hits[team, map_]
        pid = min(holder_counts, key=lambda p: (-holder_counts[p], p), default=None)
        count = holder_counts[pid]
        rate = count / total
        if team == team_id:
            targets[map_] = dict(team_id=team_id, map_name=map_, player=names.get(pid),
                                 team_rate=rate, team_rounds=total, opening_rounds=count)
        else:
            league[map_].append(rate)
    for map_, profile in targets.items():
        rates = sorted(league[map_])
        profile.update(league_teams=len(rates), median=None, p75=None, p90=None, percentile=None)
        if rates:
            profile.update(median=_quantile(rates, 0.50), p75=_quantile(rates, 0.75),
                           p90=_quantile(rates, 0.90),
                           percentile=100 * sum(rate <= profile["team_rate"] for rate in rates) / len(rates))
    return list(targets.values())


def build_baseline(corpus, team_id, *, map_name=None, side=None, as_of=None):
    selected = select_series(corpus, as_of)
    return dict(team_id=team_id, as_of=as_of, cards=ability_cards(selected, team_id, map_name, side),
                sniper_profiles=sniper_profiles(selected, team_id, map_name) if side != "attacker" else [])


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--team-id", required=True)
    parser.add_argument("--map", dest="map_name")
    parser.add_argument("--side", choices=sorted(SIDES))
    parser.add_argument("--as-of")
    parser.add_argument("--data-dir")
    parser.add_argument("--baseline-cache")
    parser.add_argument("--workers", type=int)
    parser.add_argument("--out", required=True)
    args = parser.parse_args(argv)
    try:
        output = output_path(args.out)
        select_series([], args.as_of)
        if args.baseline_cache and output_path(args.baseline_cache) == output:
            raise ValueError("Use distinct paths for the output and baseline cache.")
        corpus = load_corpus(args.data_dir, args.baseline_cache, args.workers)
        write_json(output, build_baseline(corpus, args.team_id, map_name=args.map_name,
                                         side=args.side, as_of=args.as_of))
    except (OSError, ValueError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
