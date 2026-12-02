import unittest
from collections import Counter
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

from pipeline.backtest import verify_backtest
from pipeline.baseline import build_baseline, summarize_series
from pipeline.loader import Event, read_series, read_supplement
try:
    from tests.test_pipeline import T0, envelope, game_events
except ImportError:
    from test_pipeline import T0, envelope, game_events


def fixture(sid, day, team, rounds, hits=(), player=None, sniper=None):
    player = player or team
    return {
        "id": sid, "date": f"2026-07-{day:02}", "start_time": f"2026-07-{day:02}T12:00:00Z",
        "names": {player: player},
        "groups": [[team, "haven", "defender", "viper", [player], rounds,
                    [[ability, "pre", x, y, count] for ability, x, y, count in hits]]],
        "snipers": [[team, "haven", rounds, [(player, sniper)] if sniper else []]],
    }


class BaselineBacktestTests(unittest.TestCase):
    def test_off_grid_attribution_and_rejections(self):
        def cast(game, seconds, player="p"):
            return dict(game_id=game, occurred_at=(T0 + timedelta(seconds=seconds)).isoformat(),
                        player_id=player, in_grid=False, ability="alarmbot", slot="ABILITY_2",
                        quality="gap_exceeded",
                        frame_before=dict(offset_ms=-80, position=dict(x=5, y=10)),
                        frame_after=dict(offset_ms=20, position=dict(x=15, y=20), view=dict(x=0, y=1)))

        samples = [cast("valid", -57), cast("valid", 8), cast("valid", -58), cast("valid", 9),
                   cast("valid", 2, "inactive"), cast("abandoned", 2)]
        with patch("pipeline.loader.json_lines", return_value=iter(samples)):
            casts, rates, off_grid = read_supplement(Path(__file__), include_off_grid=True)
        events = [*game_events("abandoned"),
                  envelope(0, "series-!started-game", target={"id": "abandoned"},
                           state={"valid": True, "games": []}, full=True),
                  *game_events("valid")]
        result = read_series(events, casts, rates, off_grid_casts=off_grid)
        self.assertEqual((result.audit["off_grid_attributed"], result.audit["off_grid_unattributed"]), (2, 4))
        self.assertEqual(result.date, "2026-01-01")
        self.assertEqual([game.id for game in result.games], ["valid"])
        added = [e for e in result.games[0].rounds["round-1"].events if not e.in_grid]
        self.assertTrue(all(e.joined and e.frame_position and e.corrected for e in added))
        self.assertEqual([(e.position, e.view, e.slot, e.quality) for e in added],
                         [((15, 20), (0, 1), "ABILITY_2", "gap_exceeded")] * 2)

    def test_off_grid_overlap_selects_earliest_completed_round(self):
        first = game_events("valid")
        second = game_events("valid", 30)
        for item in second[1:-1]:
            event, = item["events"]
            for entity in (event["actor"], event["target"]):
                if entity["id"] == "round-1":
                    entity["id"] = "round-2"
        cast = dict(occurred_at=T0.isoformat(), player_id="p", ability="alarmbot",
                    in_grid=False, quality="ok")
        result = read_series(first[:-1] + second[1:], off_grid_casts={"valid": [cast]})
        rounds = result.games[0].rounds
        self.assertEqual([sum(not event.in_grid for event in rnd.events) for rnd in rounds.values()],
                         [1, 0])

    def test_round_deduplication_and_time_window_boundaries(self):
        result = read_series(game_events("valid"))
        rnd = result.games[0].rounds["round-1"]
        for elapsed in (-0.001, -0.001, 0.0, 19.999, 20):
            rnd.events.append(Event("player-used-ability", "p", "test", rnd.freeze_end + elapsed,
                                    position=(-1, 501), ability="test"))
        groups = summarize_series("s", result)["groups"]
        defender = next(group for group in groups if group[2] == "defender")
        self.assertEqual(defender[-2:], [1, [["test", "0-20s", -1, 1, 1], ["test", "pre", -1, 1, 1]]])

    def test_neighborhood_excludes_target_and_classifies(self):
        target = [fixture(str(i), i, "target", 10, [("default", 0, 0, 9), ("signature", 0, 0, 9),
                                                   ("notable", 0, 0, 9), ("alternative", 0, 0, 1)])
                  for i in range(1, 4)]
        peers = [fixture(f"peer-{i}", 1, str(i), 20, [("default", 1, -1, 10),
                                                          ("signature", -1, 1, 3), ("signature", 2, 0, 20),
                                                          ("notable", 1, 0, 6), ("alternative", 1, 1, 16)])
                 for i in range(5)]
        cards = build_baseline(target + peers, "target")["cards"]
        by_ability = {c["ability"]: c for c in cards if c["cell"] == (0, 0)}
        expected = {"default": ("league_default", .50), "signature": ("signature_tendency", .15),
                    "notable": ("notable_elevated", .30), "alternative": ("alternative_setup", .80)}
        self.assertEqual({name: (c["classification"], c["league_rate"]) for name, c in by_ability.items()},
                         expected)
        self.assertEqual((by_ability["default"]["league_rounds"], by_ability["default"]["league_teams"]),
                         (100, 5))
        for smaller in (peers[:4] + [fixture("small", 1, "small", 19)],
                        peers[:4] + [fixture("large", 1, "0", 20), fixture("tiny", 1, "tiny", 9)]):
            cards = build_baseline(target + smaller, "target")["cards"]
            self.assertEqual({c["classification"] for c in cards}, {"insufficient_league_sample"})

    def test_as_of_roster_truncation_and_sniper_percentile(self):
        series = [fixture("old", 1, "target", 20, [("wall", 0, 0, 20)], player="old", sniper=5),
                  fixture("new", 2, "target", 20, [("wall", 0, 0, 10)], player="new", sniper=12),
                  fixture("later", 4, "target", 20, player="later", sniper=20),
                  fixture("peer1", 1, "a", 20, sniper=4),
                  fixture("peer2", 1, "b", 20, sniper=8),
                  fixture("peer3", 1, "c", 19, sniper=19)]
        another_agent = fixture("another-agent", 2, "target", 10)
        another_agent["groups"][0][3] = "omen"
        another_agent["snipers"] = []
        report = build_baseline([*series, another_agent], "target", as_of="2026-07-02")
        card, = report["cards"]
        self.assertEqual((card["players"], card["hit_rounds"], card["team_rounds"]), (["new"], 10, 20))
        self.assertEqual((card["roster_series_count"], card["total_map_series_count"]), (1, 3))
        sniper, = report["sniper_profiles"]
        self.assertEqual((sniper["player"], sniper["team_rate"], sniper["percentile"]), ("new", 0.3, 50))
        self.assertEqual(sniper["league_teams"], 2)
        for key, expected in (("median", .30), ("p75", .35), ("p90", .38)):
            self.assertAlmostEqual(sniper[key], expected)

    def test_backtest_holdout_confirmed_partial_adapted(self):
        prior = [fixture(str(i), i, "target", 5, [("wall", 0, 0, 5), ("cloud", 0, 0, 4),
                                                 ("bot", 0, 0, 4)]) for i in range(1, 4)]
        prior.extend(fixture(f"peer-{i}", 1, str(i), 20) for i in range(5))
        evaluation = fixture("eval", 20, "target", 12, [("wall", 0, 0, 6), ("cloud", -6, 0, 9),
                                                        ("cloud", 3, 4, 9),
                                                        ("bot", 0, 0, 3)])
        evaluation["groups"].extend(fixture("eval", 20, "0", 10, [("wall", 0, 0, 10)])["groups"])
        report = verify_backtest(prior + [evaluation], "target", "haven", "defender", "2026-07-19", "eval")
        self.assertEqual(report["pre_match_series_count"], 8)
        self.assertEqual(Counter(c["status"] for c in report["cards"]),
                         {"confirmed": 1, "partial": 1, "adapted": 1})
        for card in report["cards"]:
            self.assertEqual((card["team_rounds"], card["league_rounds"], card["league_rate"]), (15, 100, 0))
            self.assertEqual(card["eval_rounds"], 12)
        cloud = next(card for card in report["cards"] if card["ability"] == "cloud")
        self.assertEqual((cloud["eval_hits"], cloud["eval_top_cell"], cloud["shift_meters"]), (0, (3, 4), 25))
        with self.assertRaises(ValueError):
            verify_backtest(prior + [evaluation], "target", "haven", "defender", "2026-07-20", "eval")
