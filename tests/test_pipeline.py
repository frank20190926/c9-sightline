import argparse
import json
import os
import tempfile
import unittest
from compression import zstd
from datetime import datetime, timedelta, timezone
from pathlib import Path

from pipeline.aggregate import Group
from pipeline.config import PROJECT, data_directory, output_path
from pipeline.loader import Index, read_series, read_supplement, time_bucket


T0 = datetime(2026, 1, 1, tzinfo=timezone.utc)


def entity(kind, id_, **data):
    return dict(type=kind, id=id_, **data)


def envelope(time, kind, actor=None, target=None, state=None, full=False, id_=None):
    return {
        "occurredAt": (T0 + timedelta(seconds=time)).isoformat(),
        "events": [dict(id=id_ or kind, type=kind, actor=actor or entity("grid", "GRID"),
                        target=target or entity("series", "test"), seriesState=state or {},
                        includesFullState=full)],
    }


def game_events(gid, start=0):
    teams = [
        dict(id="79", side="defender", players=[
            dict(id="p", name="Player A", character={"name": "omen"},
                 inventory={"items": [{"id": "operator", "quantity": 0}]})]),
        dict(id="97", side="attacker", players=[
            dict(id="q", name="Player B", character={"name": "astra"}, inventory={"items": []})]),
    ]
    state = dict(valid=True, games=[dict(id=gid, map={"name": "ascent"}, teams=teams, finished=False)])
    return [
        envelope(start, "series-started-game", target=entity("game", gid), state=state, full=True),
        envelope(start + 1, "game-started-round", entity("game", gid), entity("round", "round-1")),
        envelope(start + 2, "player-used-ability", entity("player", "p"), entity("ability", "dark-cover")),
        envelope(start + 3, "round-ended-freezetime", entity("round", "round-1"),
                 state={"games": [{"id": gid, "teams": [{"id": "79", "players": [
                     {"id": "p", "inventory": {"items": [{"id": "operator", "quantity": 1}]}}
                 ]}]}]}),
        envelope(start + 5, "player-damaged-player",
                 entity("player", "p", state={"game": {"position": {"x": 200, "y": 800}}},
                        stateDelta={"game": {"damageDealtSources": [
                            {"source": {"name": "operator"}, "occurrenceCount": 1}]}}),
                 entity("player", "q", state={"game": {"position": {"x": 900, "y": 900}}})),
        envelope(start + 8, "player-killed-player",
                 entity("player", "p", state={"game": {"position": {"x": 201, "y": 801}}},
                        stateDelta={"game": {"weaponKills": {"operator": 1}}}),
                 entity("player", "q", state={"game": {"position": {"x": 920, "y": 950}}})),
        envelope(start + 24, "player-completed-plantBomb",
                 entity("player", "q", state={"game": {"position": {"x": 1500, "y": -200}}})),
        envelope(start + 29, "game-ended-round", entity("game", gid), entity("round", "round-1")),
        envelope(start + 30, "series-ended-game", target=entity("game", gid),
                 state={"valid": True, "games": [{"id": gid, "map": {"name": "ascent"},
                                                  "finished": True, "teams": teams}]}, full=True),
    ]


class SyntheticTests(unittest.TestCase):
    def test_invalid_session_and_second_session_reset(self):
        events = [envelope(0, "grid-started-feed"), *game_events("old"), envelope(40, "grid-ended-feed"),
                  envelope(41, "grid-started-feed"), *game_events("new", 41)]
        result = read_series(events, validity={1: False, 2: True})
        self.assertEqual(result.audit["invalid_sessions"], 1)
        self.assertEqual(result.audit["multi_session_files"], 1)
        self.assertEqual([game.id for game in result.games], ["new"])
        self.assertEqual(len(result.games[0].rounds), 1)

    def test_game_rollback_erases_previously_completed_events(self):
        events = [*game_events("abandoned"),
                  envelope(35, "series-!started-game", target=entity("game", "abandoned"),
                           state={"valid": True, "games": []}, full=True),
                  *game_events("replay", 36)]
        result = read_series(events)
        self.assertEqual(result.audit["rolled_back_games"], 1)
        self.assertEqual([game.id for game in result.games], ["replay"])
        self.assertEqual(len(result.games[0].rounds["round-1"].events), 4)

    def test_round_clock_inventory_weapon_and_plant_aggregation(self):
        game = read_series(game_events("valid")).games[0]
        rnd = game.rounds["round-1"]
        self.assertEqual(rnd.opening, {"p": {"operator"}, "q": set()})
        self.assertEqual(rnd.buy_phase_start, {"p": set(), "q": set()})
        self.assertEqual([time_bucket(rnd.elapsed(e.time)) for e in rnd.events],
                         ["pre", "0-20s", "0-20s", "20-40s"])
        self.assertEqual([time_bucket(i) for i in (None, -1, 0, 19.999, 20, 39.999, 40)],
                         ["unknown", "pre", "0-20s", "0-20s", "20-40s", "20-40s", "40s+"])
        defender, attacker = Group(), Group()
        defender.ingest("79", rnd, game, None)
        attacker.ingest("97", rnd, game, None)
        stats = defender.summarize({}, [])["sniper_profile"]
        self.assertEqual(stats["weapons"]["any_sniper"]["opening_rate"], 1)
        self.assertEqual(stats["weapons"]["operator"]["buy_phase_acquisition_proxy_rate"], 1)
        self.assertIsNone(stats["weapons"]["operator"]["confirmed_purchase_rate"])
        self.assertEqual(stats["players"][0]["counts"]["first_kills_with_operator"], 1)
        self.assertEqual({h["kind"] for h in stats["combat_hotspots"]}, {"kill", "damage"})
        self.assertEqual(stats["combat_hotspots"][0]["target_cell"], (1, 1))
        attack = attacker.summarize({}, [])
        self.assertEqual(attack["sniper_profile"]["players"][0]["counts"]["first_deaths"], 1)
        self.assertEqual(attack["plant_hotspots"][0]["cell"], (3, -1))

    def test_gap_cadence_grid_join_and_map_smokes(self):
        def record(gid, id_, before, after, grid=True):
            return dict(game_id=gid, grid_event_id=id_, in_grid=grid, player_id="p", slot="ABILITY_2",
                        frame_before=dict(offset_ms=before, position=dict(x=33, y=44), view=dict(x=1, y=0)),
                        frame_after=dict(offset_ms=after, position=dict(x=55, y=66), view=dict(x=0, y=1)),
                        interpolated=dict(position=dict(x=5000, y=5000), view=dict(x=1, y=1)),
                        quality="gap_exceeded" if id_ == "player-used-ability" else "ok")

        samples = [record("fast", "one", -30, 170), record("fast", "two", -120, 80),
                   record("fast", "player-used-ability", -980, 25), record("slow", "three", -500, 500),
                   record("slow", "no-grid", -450, 550, False)]
        local = PROJECT / "data_local"
        local.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=local) as directory:
            path = Path(directory) / "synthetic.zst"
            with zstd.open(path, "wt") as stream:
                for sample in samples:
                    stream.write(json.dumps(sample) + "\n")
            casts, rates = read_supplement(path)
        self.assertEqual(rates, {"fast": "5Hz", "slow": "1Hz"})
        self.assertNotIn("no-grid", casts)
        for ability in ("dark-cover", "sky-smoke", "stars", "nebula-dissipate", "ruse", "recon-bolt"):
            with self.subTest(ability=ability):
                events = game_events("fast")
                events[2]["events"][0]["target"]["id"] = ability
                game = read_series(events, casts, rates).games[0]
                cast = game.rounds["round-1"].events[0]
                self.assertTrue(cast.corrected and cast.in_grid and cast.joined)
                self.assertEqual(cast.position, (55, 66))
                self.assertEqual(cast.view, (0, 1) if ability == "recon-bolt" else None)
                self.assertEqual(cast.aim_vector_mode,
                                 "projectile_ray" if ability == "recon-bolt" else "map_or_astral")

    def test_output_path_is_confined_to_ignored_directory(self):
        self.assertEqual(output_path(PROJECT / "data_local/check.json"), PROJECT / "data_local/check.json")
        with self.assertRaises(ValueError):
            output_path(PROJECT / "data_local/../public.json")


class RealGridTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        root = data_directory()
        if not root.is_dir():
            if "STL_DATA_DIR" in os.environ:
                raise FileNotFoundError(root)
            raise unittest.SkipTest("External GRID dataset is unavailable")
        cls.index = Index(root)

    def test_invalid_feed_without_metadata_is_excluded(self):
        series = self.index.load("2855902")
        self.assertFalse(series.games)
        self.assertEqual(series.audit["invalid_series"], 1)
        self.assertEqual(series.audit["rolled_back_games"], 1)

    def test_two_invalid_real_sessions_are_separated(self):
        series = self.index.load("2890336")
        self.assertEqual(series.audit["sessions"], 2)
        self.assertEqual(series.audit["multi_session_files"], 1)
        self.assertEqual(series.audit["invalid_sessions"], 2)
        self.assertFalse(series.games)

    def test_cloud9_gc_5hz_rounds_and_score_match(self):
        sid = "2972936"
        series = self.index.load(sid)
        expected = {r["game_id"]: (r["map"], {r["team1_id"]: int(r["team1_score"]),
                                               r["team2_id"]: int(r["team2_score"])})
                    for r in self.index.games[sid] if r["session_valid"] == "True"}
        self.assertEqual(len(series.games), 3)
        self.assertEqual({game.id: (game.name, game.scores) for game in series.games}, expected)
        for game in series.games:
            self.assertEqual(game.rate, "5Hz")
            self.assertEqual(len(game.rounds), sum(game.scores.values()))
            self.assertTrue(all(round_.freeze_end is not None for round_ in game.rounds.values()))
            self.assertTrue(any(event.joined for round_ in game.rounds.values() for event in round_.events))
            self.assertTrue(any(round_.opening for round_ in game.rounds.values()))

    def test_valid_1hz_replay_keeps_only_real_games(self):
        sid = "2775953"
        series = self.index.load(sid)
        self.assertGreaterEqual(series.audit["rolled_back_games"], 1)
        self.assertEqual({game.id for game in series.games},
                         {row["game_id"] for row in self.index.games[sid] if row["session_valid"] == "True"})
        self.assertEqual({game.rate for game in series.games}, {"1Hz"})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--data-dir")
    args, remaining = parser.parse_known_args()
    if args.data_dir:
        os.environ["STL_DATA_DIR"] = args.data_dir
    unittest.main(argv=[__file__, *remaining])
