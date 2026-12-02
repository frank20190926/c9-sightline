"""Check rolling forecasts against the batch baseline on synthetic counts."""

import unittest

from pipeline.baseline import ability_cards
from pipeline.rolling_eval import evaluate_rolling, held_out_briefs

MAP = "haven"
SIDE = "defender"


def group(team, hits=(), *, holder=None, agent="viper", rounds=20, side=SIDE):
    return [team, MAP, side, agent, [holder or team], rounds,
            [[ability, "pre", x, y, count] for ability, x, y, count in hits]]


def series(day, label, groups, hour=12):
    return dict(id=label, date=f"2026-07-{day:02}" if day else None,
                start_time=f"2026-07-{day:02}T{hour:02}:00:00Z" if day else None,
                groups=groups, names={player: player for row in groups for player in row[4]})


TARGET = [("signature", 0, 0, 14), ("elevated", 0, 0, 16),
          ("default", 0, 0, 14), ("standard", 0, 0, 10)]
LEAGUE = [("signature", 1, 1, 2), ("elevated", 1, 0, 6),
          ("default", -1, -1, 16), ("standard", 0, 0, 7)]


def training():
    return [
        series(day, f"train-{day}", [group("target", TARGET),
                                     group("target", TARGET, agent="omen"),
                                     group("target", TARGET, holder="former"),
                                     *(group(f"league-{i}", LEAGUE) for i in range(5)),
                                     group("small", rounds=2)])
        for day in (1, 2, 3)
    ]


class RollingEvalTests(unittest.TestCase):
    def test_same_day_future_and_missing_dates_do_not_change_predictions(self):
        history = training()
        held_out = series(4, "held-out", [group("target")], hour=20)
        expected = list(held_out_briefs(history + [held_out]))
        self.assertEqual(len(expected), 1)
        self.assertEqual(len(expected[0][-1]), 4)
        distractions = [
            series(4, "earlier-same-day", [group("target", holder="new"),
                                          group("league-0", TARGET)], hour=8),
            series(5, "future", [group("target", holder="new")]),
            series(None, "undated", [group("target", TARGET)]),
        ]
        actual = [brief for brief in held_out_briefs(distractions + [held_out] + history)
                  if brief[1] == "held-out"]
        self.assertEqual(actual, expected)

    def test_same_day_series_and_other_sides_do_not_count_as_prior_series(self):
        corpus = [
            series(1, "first", [group("target")]),
            series(2, "second", [group("target")]),
            series(2, "other-side", [group("target", side="attacker")]),
            series(3, "third", [group("target")]),
            series(3, "fourth", [group("target")]),
        ]
        self.assertEqual(evaluate_rolling(corpus)["evaluated_team_maps"], 0)
        corpus.append(series(4, "fifth", [group("target")]))
        self.assertEqual(evaluate_rolling(corpus)["evaluated_team_maps"], 1)

    def test_incremental_cards_match_batch_with_roster_changes(self):
        corpus = training() + [
            series(4, "change", [group("target", TARGET, holder="new"),
                                 group("target", TARGET)]),
            series(5, "keep-new", [group("target", TARGET, holder="new")]),
            series(6, "new-again", [group("target", TARGET, holder="new")]),
            series(7, "rotate-back", [group("target", TARGET)]),
            series(8, "last", [group("target", TARGET)]),
        ]
        for match_date, series_id, team, map_name, side, actual in held_out_briefs(corpus):
            with self.subTest(series_id=series_id):
                prior = [match for match in corpus if match["date"] < match_date]
                held_out = next(match for match in corpus if match["id"] == series_id)
                fielded = {row[3] for row in held_out["groups"] if row[:3] == [team, map_name, side]}
                expected = {
                    (card["agent"], card["ability"], card["time_window"], card["cell"]): card
                    for card in ability_cards(prior, team, map_name, side)
                    if card["agent"] in fielded and card["team_rate"] >= .5
                    and card["team_rounds"] >= 15 and card["series_count"] >= 3
                    and card["classification"] != "insufficient_league_sample"
                }
                self.assertEqual(len(actual), len(expected))
                for card in actual:
                    key = card["agent"], card["ability"], card["time_window"], card["cell"]
                    for field in ("hit_rounds", "team_rounds", "team_rate", "series_count",
                                  "league_rounds", "league_teams", "league_rate", "classification"):
                        self.assertEqual(card[field], expected[key][field], field)

    def test_outcome_thresholds_lift_and_noise_reduction(self):
        corpus = training() + [series(4, "held-out", [group(
            "target", [("signature", 0, 0, 10), ("signature", 1, 1, 15),
                       ("elevated", 0, 0, 5), ("default", 0, 0, 4)])])]
        cards = {card["ability"]: card for *_, predictions in held_out_briefs(corpus)
                 for card in predictions}
        signature = cards["signature"]
        self.assertEqual((signature["eval_hits"], signature["eval_hits_3x3"],
                          signature["eval_rounds"], signature["status"]), (10, 20, 20, "confirmed"))
        self.assertEqual(cards["elevated"]["status"], "partial")
        self.assertEqual(cards["default"]["status"], "adapted")
        summary = evaluate_rolling(corpus)
        self.assertEqual(summary["evaluated_team_maps"], 1)
        focus = summary["by_tier"]["focus_combined"]
        self.assertEqual(focus["confirmed_count"], 1)
        self.assertEqual(focus["confirmed_rate"], .5)
        self.assertEqual(focus["adapted_rate"], 0)
        self.assertEqual(focus["partial_or_confirmed_rate"], 1)
        # The six rounds from the small team affect the pooled denominator
        # without counting towards the five-team eligibility floor.
        self.assertAlmostEqual(focus["mean_realized_lift"], .375 - 60 / 306)
        self.assertEqual(summary["by_tier"]["league_default"]["adapted_count"], 1)
        self.assertEqual(summary["noise_reduction"], dict(
            avg_naive_habits_per_brief=4, avg_focus_signals_per_brief=2, noise_filtered_share=.5))
