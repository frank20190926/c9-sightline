"""Synthetic and on-disk checks for the public scouting bundle."""

import json
from pathlib import Path
import unittest

from pipeline.export_demo import build_demo_bundle
from pipeline.map_geometry import project_cell_center
from tests.test_compliance import scan_directory_compliance, scan_json_compliance

ROOT = Path(__file__).resolve().parents[1]
BUNDLE = ROOT / "web/data/demo_bundle.json"


def synthetic_inputs():
    haven_wall = ["toxic-screen", "pre", 2, -17, 14]
    haven_default = ["poison-cloud", "pre", 1, -21, 15]
    lotus_wall = ["toxic-screen", "pre", 3, 5, 16]
    pearl_wall = ["toxic-screen", "pre", 8, 1, 16]
    targets = [
        ["52324", "haven", "defender", "viper", ["synthetic-fq"], 20,
         [haven_wall, haven_default]],
        ["3429", "lotus", "attacker", "viper", ["synthetic-c9"], 20, [lotus_wall]],
        ["3429", "pearl", "defender", "viper", ["synthetic-c9"], 20, [pearl_wall]],
    ]
    league = [
        [f"league-{index}", map_name, side, agent, [f"holder-{index}"], 20,
         [haven_default] if map_name == "haven" else []]
        for index in range(5)
        for _, map_name, side, agent, *_ in targets
    ]
    names = {"synthetic-fq": "Example FQ", "synthetic-c9": "Example C9"}
    names.update({f"holder-{index}": f"Example holder {index}" for index in range(5)})
    corpus = [
        {"id": f"training-{day}", "date": f"2026-07-{day:02}",
         "start_time": f"2026-07-{day:02}T14:00:00Z",
         "groups": targets + league, "names": names, "snipers": []}
        for day in (1, 2, 3)
    ]
    corpus.append({
        "id": "2972883", "date": "2026-07-20", "start_time": "2026-07-20T14:00:00Z",
        "groups": [["52324", "haven", "defender", "viper", ["synthetic-fq"], 12,
                    [["toxic-screen", "pre", 2, -17, 11]]]],
        "names": names, "snipers": [],
    })
    geometry = {"polygons": [[[.1, .1], [.9, .1], [.5, .9], [.1, .1]]],
                "labels": [{"text": "Example zone", "position": [.5, .5]}]}
    return corpus, {name: geometry for name in ("haven", "lotus", "pearl")}


class DemoBundleTests(unittest.TestCase):
    def test_synthetic_bundle(self):
        corpus, maps = synthetic_inputs()
        bundle = build_demo_bundle(corpus, maps)
        self.assertEqual(set(bundle), {"meta", "maps", "briefs", "self_scout_highlight"})
        self.assertEqual(bundle["maps"], maps)
        self.assertEqual(bundle["meta"]["corpus_stats"]["valid_series_count"], 4)
        self.assertEqual(len(bundle["meta"]["methodology"]), 4)
        rolling = bundle["meta"]["rolling_backtest"]
        self.assertEqual(rolling["evaluated_team_maps"], 1)
        self.assertEqual(rolling["by_tier"]["focus_combined"]["confirmed_count"], 1)
        self.assertEqual(rolling["by_tier"]["league_default"]["adapted_count"], 1)
        haven, lotus, pearl = bundle["briefs"]
        self.assertEqual([brief["map_name"] for brief in (haven, lotus, pearl)], list(maps))
        buckets = {card["prep_bucket"] for brief in bundle["briefs"] for card in brief["cards"]}
        self.assertEqual(buckets, {"prep_focus", "dont_over_prep", "self_scout"})
        wall = next(card for card in haven["cards"] if card["ability"] == "toxic-screen")
        self.assertEqual((wall["hit_rounds"], wall["team_rounds"]), (42, 60))
        self.assertEqual((wall["eval_hits"], wall["eval_rounds"], wall["eval_status"]),
                         (11, 12, "confirmed"))
        highlight = bundle["self_scout_highlight"]
        self.assertEqual(highlight["brief_id"], lotus["id"])
        self.assertIn(highlight["card_id"], {card["id"] for card in lotus["cards"]})
        for brief in bundle["briefs"]:
            for card in brief["cards"]:
                coords = project_cell_center(brief["map_name"], *card["cell"])
                self.assertEqual((card["u"], card["v"]), tuple(round(value, 5) for value in coords))
                for field in ("u", "v", "eval_u", "eval_v"):
                    if card.get(field) is not None:
                        self.assertGreaterEqual(card[field], 0)
                        self.assertLessEqual(card[field], 1)
        self.assertEqual(scan_json_compliance(bundle), [])

    @unittest.skipUnless(BUNDLE.is_file(), "real demo bundle has not been generated")
    def test_real_bundle(self):
        self.assertLess(BUNDLE.stat().st_size, 250_000)
        bundle = json.loads(BUNDLE.read_text(encoding="utf-8"))
        self.assertEqual(len(bundle["briefs"]), 3)
        rolling = bundle["meta"]["rolling_backtest"]
        self.assertGreater(rolling["evaluated_team_maps"], 1000)
        tiers = rolling["by_tier"]
        self.assertEqual(tiers["focus_combined"]["predictions"],
                         tiers["signature_tendency"]["predictions"] + tiers["notable_elevated"]["predictions"])
        self.assertGreater(tiers["focus_combined"]["mean_realized_lift"], 0)
        haven, lotus, pearl = bundle["briefs"]
        self.assertEqual([brief["id"] for brief in (haven, lotus, pearl)],
                         ["flyquest-red-haven-def", "c9gc-lotus-self-scout", "c9gc-pearl-sniper"])
        for brief in bundle["briefs"]:
            self.assertTrue(brief["cards"])
            self.assertIsNotNone(brief["sniper_card"])
        focus = {card["ability"]: card for card in haven["cards"]
                 if card["prep_bucket"] == "prep_focus"}
        for ability, player, hits, status in (
            ("toxic-screen", "melya", 11, "confirmed"),
            ("alarmbot", "Jazzyk1ns", 8, "confirmed"),
            ("poison-cloud", "melya", 0, "adapted"),
        ):
            with self.subTest(ability=ability):
                card = focus[ability]
                self.assertEqual((card["player"], card["eval_hits"], card["eval_rounds"],
                                  card["eval_status"]), (player, hits, 12, status))
        self.assertLess(focus["toxic-screen"]["aim_ray_uv"]["dv"], 0)
        self.assertEqual(focus["poison-cloud"]["eval_top_cell"], [-2, -17])
        walls = {card["side"]: card for card in lotus["cards"]
                 if card["player"] == "sarie" and card["ability"] == "toxic-screen"
                 and card["cell"] in ([3, 5], [11, -2])}
        attack, defense = walls["attacker"], walls["defender"]
        self.assertEqual((attack["hit_rounds"], attack["team_rounds"], attack["prep_bucket"]),
                         (67, 76, "self_scout"))
        self.assertEqual((defense["hit_rounds"], defense["team_rounds"], defense["classification"],
                          defense["prep_bucket"]), (71, 71, "league_default", "dont_over_prep"))
        self.assertEqual(pearl["sniper_card"]["player"], "marceline")
        self.assertEqual(scan_json_compliance(bundle), [])
        self.assertEqual(scan_directory_compliance(ROOT), [])
