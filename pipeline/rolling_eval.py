"""Verify scouting cards against all eligible held-out VALORANT team-map sides."""

import argparse
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from itertools import groupby, product
import json
from pathlib import Path

from .backtest import FOCUS
from .baseline import CACHE_VERSION, _add_hits, classify_deviation, epoch, write_json
from .config import output_path

NEIGHBORS = tuple(product((-1, 0, 1), repeat=2))
TIERS = ("signature_tendency", "notable_elevated", "focus_combined",
         "league_default", "all_naive_habits")


@dataclass
class Counts:
    rounds: int = 0
    hits: Counter = field(default_factory=Counter)

    def add(self, rounds, hits):
        self.rounds += rounds
        _add_hits(self.hits, hits)


@dataclass
class RosterCounts(Counts):
    series: set = field(default_factory=set)


@dataclass
class AgentHistory:
    overall: Counts = field(default_factory=Counts)
    rosters: dict = field(default_factory=lambda: defaultdict(RosterCounts))
    latest: tuple | None = None
    current: set = field(default_factory=set)

    def add(self, order, players, rounds, hits):
        if self.latest is None or order > self.latest:
            self.latest = order
            self.current.clear()
        if order == self.latest:
            self.current.update(players)
        roster = self.rosters[frozenset(players)]
        roster.series.add(order[1])
        roster.add(rounds, hits)
        self.overall.add(rounds, hits)


def neighborhood_hits(hits, ability, window, x, y):
    return sum(hits[ability, window, x + dx, y + dy] for dx, dy in NEIGHBORS)


class RollingHistory:
    def __init__(self):
        self.team_map_sides = defaultdict(set)
        self.agents = defaultdict(dict)
        self.league = defaultdict(Counts)

    def add_series(self, series):
        series_id = series["id"]
        start = series["start_time"]
        order = (epoch(start) if start else float("-inf"), series_id)
        for team, map_name, side, agent, players, rounds, hits in series["groups"]:
            self.team_map_sides[team, map_name, side].add(series_id)
            key = map_name, side, agent
            teams = self.agents[key]
            if team not in teams:
                teams[team] = AgentHistory()
            teams[team].add(order, players, rounds, hits)
            self.league[key].add(rounds, hits)

    def eligible_cards(self, team, map_name, side, agent):
        """Yield the eligible subset of ability_cards for a fielded agent."""
        key = map_name, side, agent
        teams = self.agents.get(key, {})
        history = teams.get(team)
        if history is None:
            return
        league = self.league[key]
        league_rounds = league.rounds - history.overall.rounds
        league_teams = sum(other != team and item.overall.rounds >= 10
                           for other, item in teams.items())
        if league_rounds < 100 or league_teams < 5:
            return

        team_rounds = 0
        roster_series = set()
        team_hits = Counter()
        for players, counts in history.rosters.items():
            if not players.isdisjoint(history.current):
                team_rounds += counts.rounds
                roster_series.update(counts.series)
                team_hits.update(counts.hits)
        series_count = len(roster_series)
        if team_rounds < 15 or series_count < 3:
            return

        for cast, hit_rounds in team_hits.items():
            if 2 * hit_rounds < team_rounds:
                continue
            team_rate = hit_rounds / team_rounds
            pooled = (neighborhood_hits(league.hits, *cast)
                      - neighborhood_hits(history.overall.hits, *cast))
            league_rate = min(pooled / league_rounds, 1.0)
            classification = classify_deviation(team_rate, league_rate, team_rounds, series_count,
                                                league_rounds, league_teams)
            ability, window, x, y = cast
            yield dict(agent=agent, ability=ability, time_window=window, cell=(x, y), hit_rounds=hit_rounds,
                       team_rounds=team_rounds, team_rate=team_rate, series_count=series_count,
                       league_rounds=league_rounds, league_teams=league_teams,
                       league_rate=league_rate, classification=classification)


def verify_card(card, held_out):
    """Score exact hits and an upper bound on distinct 3×3 hit rounds.

    The cache deduplicates rounds within each cell. Summing across cells can
    count a round twice, so the neighborhood count is capped at total rounds.
    """
    cast = card["ability"], card["time_window"], *card["cell"]
    hits = held_out.hits[cast]
    rounds = held_out.rounds
    rate = hits / rounds
    status = "confirmed" if rate >= .50 else "partial" if rate >= .25 else "adapted"
    return dict(card, eval_hits=hits, eval_rounds=rounds, eval_rate=rate, status=status,
                eval_hits_3x3=min(neighborhood_hits(held_out.hits, *cast), rounds))


def held_out_briefs(corpus):
    history = RollingHistory()
    dated = sorted((series for series in corpus if series.get("date")),
                   key=lambda series: (series["date"], series["id"]))
    for match_date, matches in groupby(dated, key=lambda series: series["date"]):
        day = list(matches)
        for series in day:
            briefs = defaultdict(lambda: defaultdict(Counts))
            for team, map_name, side, agent, _, rounds, hits in series["groups"]:
                key = team, map_name, side
                if len(history.team_map_sides.get(key, ())) >= 3:
                    briefs[key][agent].add(rounds, hits)
            for (team, map_name, side), agents in briefs.items():
                cards = [
                    verify_card(card, counts)
                    for agent, counts in agents.items() if counts.rounds
                    for card in history.eligible_cards(team, map_name, side, agent)
                ]
                yield match_date, series["id"], team, map_name, side, cards
        for series in day:
            history.add_series(series)


def summarize_tier(cards):
    predictions = len(cards)
    confirmed = sum(card["status"] == "confirmed" for card in cards)
    adapted = sum(card["status"] == "adapted" for card in cards)
    denominator = predictions or 1
    pre_rate = sum(card["team_rate"] for card in cards) / denominator
    next_rate = sum(card["eval_rate"] for card in cards) / denominator
    league_rate = sum(card["league_rate"] for card in cards) / denominator
    return dict(predictions=predictions, confirmed_count=confirmed,
                confirmed_rate=confirmed / denominator,
                partial_or_confirmed_rate=(predictions - adapted) / denominator,
                adapted_count=adapted, adapted_rate=adapted / denominator,
                mean_pre_rate=pre_rate, mean_next_match_rate=next_rate,
                mean_league_rate=league_rate, mean_realized_lift=next_rate - league_rate)


def evaluate_rolling(corpus):
    """Return aggregate-only metrics across eligible briefs, including empty briefs."""
    tiers = {tier: [] for tier in TIERS}
    teams, dates = set(), set()
    evaluated = 0
    for match_date, _, team, _, _, cards in held_out_briefs(corpus):
        evaluated += 1
        teams.add(team)
        dates.add(match_date)
        for card in cards:
            classification = card["classification"]
            if classification in tiers:
                tiers[classification].append(card)
            if classification in FOCUS:
                tiers["focus_combined"].append(card)
            tiers["all_naive_habits"].append(card)
    naive = len(tiers["all_naive_habits"])
    focus = len(tiers["focus_combined"])
    return dict(
        evaluated_team_maps=evaluated,
        unique_teams_evaluated=len(teams),
        unique_dates_evaluated=len(dates),
        by_tier={tier: summarize_tier(cards) for tier, cards in tiers.items()},
        noise_reduction=dict(avg_naive_habits_per_brief=naive / (evaluated or 1),
                             avg_focus_signals_per_brief=focus / (evaluated or 1),
                             noise_filtered_share=(naive - focus) / (naive or 1)),
    )


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline-cache", type=Path, required=True)
    parser.add_argument("--out", required=True)
    args = parser.parse_args(argv)
    try:
        output = output_path(args.out)
        if output == args.baseline_cache.resolve():
            raise ValueError("Use distinct paths for the output and baseline cache.")
        with args.baseline_cache.open(encoding="utf-8") as stream:
            baseline = json.load(stream)
        if baseline.get("version") != CACHE_VERSION:
            raise ValueError("Unsupported baseline cache version.")
        summary = evaluate_rolling(baseline["series"])
        write_json(output, summary)
        print(json.dumps(summary, indent=2, allow_nan=False))
    except (KeyError, OSError, ValueError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
