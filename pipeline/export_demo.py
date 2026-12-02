"""Export the aggregate-only C9 Sightline public demo bundle."""

import argparse
from collections import Counter
import json
from math import cos, dist, radians, sin
from pathlib import Path
from tempfile import TemporaryDirectory

from .ability_catalog import classify
from .backtest import FOCUS, verify_backtest
from .baseline import CACHE_VERSION, ability_cards, select_series, sniper_profiles
from .config import PROJECT
from .map_geometry import project_aim_deg, project_cell_center
from .rolling_eval import evaluate_rolling

CUTOFF = "2026-07-19"
EVAL_SERIES = "2972883"
FLYQUEST = "52324"
CLOUD9 = "3429"
FEATURED_MAPS = ("haven", "lotus", "pearl")
CURATED_CALLOUTS = {
    ("haven", 2, -17): "B Front / Mid Entrance",
    ("haven", 4, -18): "B Site Right Front Door",
    ("haven", 1, -21): "B Back / C Link",
    ("haven", -2, -17): "C Front / Garage Window",
    ("lotus", 3, 5): "A Lobby Approach",
}
HINTS = {
    ("haven", "toxic-screen", (2, -17)): "Check B Front wall setups before barrier drop.",
    ("haven", "alarmbot", (4, -18)): "Check the B–A Sewer choke before entering B.",
    ("haven", "poison-cloud", (1, -21)): "Check B Back / C Link poison cloud timing before barrier drop.",
    ("lotus", "toxic-screen", (3, 5)): "Review alternate attack wall openings from A Lobby.",
}
COUNT_FIELDS = (
    "hit_rounds", "team_rounds", "series_count", "roster_series_count",
    "total_map_series_count", "league_rounds", "league_teams",
)
METHODOLOGY = [
    "Cast dots show 5 m origin cells. A direction ray shows aim only. Landing locations are unknown.",
    "Map-targeted Omen smokes and Astra utility show cast origin only.",
    "Position cadence is 5 Hz for 2026 Game Changers / Masters and 1 Hz for VCT Americas 2025.",
    "League rate pools the 3×3 neighborhood's cell counts across other teams, caps at 100%, and uses the same map, side, agent, ability and time window. Eligibility requires 100 rounds and 5 teams with at least 10 rounds each.",
]


def corpus_stats(corpus):
    team_groups = [
        {(team, map_name, side) for team, map_name, side, *_ in series["groups"]}
        for series in corpus
    ]
    team_ids = {team for groups in team_groups for team, _, _ in groups}
    counts = Counter()
    for team_id in sorted(team_ids):
        for card in ability_cards(corpus, team_id):
            if (card["team_rounds"] < 15 or card["team_rate"] < .50
                    or card["series_count"] < 3
                    or card["classification"] == "insufficient_league_sample"):
                continue
            counts["total"] += 1
            league_rate = card["league_rate"]
            if league_rate >= .50:
                counts["default"] += 1
            elif league_rate <= .15:
                counts["signature"] += 1
            elif card["team_rate"] - league_rate >= .35:
                counts["elevated"] += 1

    total = counts["total"]
    return {
        "valid_series_count": len(corpus),
        "valid_map_side_team_groups_count": sum(map(len, team_groups)),
        "total_naive_habits": total,
        "league_default_habits": counts["default"],
        "league_default_share": round(counts["default"] / total, 4) if total else 0,
        "signature_habits": counts["signature"],
        "signature_share": round(counts["signature"] / total, 4) if total else 0,
        "notable_elevated_habits": counts["elevated"],
    }


def locate(map_name, geometry, cell):
    u, v = project_cell_center(map_name, *cell)
    callout = CURATED_CALLOUTS.get((map_name, *cell))
    if callout is None:
        nearest = min(geometry["labels"], key=lambda label: dist((u, v), label["position"]),
                      default=None)
        callout = nearest["text"] if nearest else "Unlabeled zone"
    return round(u, 5), round(v, 5), callout


def card_key(card):
    return card["side"], card["agent"], card["ability"], card["time_window"], *card["cell"]


def export_card(card, geometry, mode, evaluated):
    map_name = card["map_name"]
    side, agent, ability, window, cx, cy = card_key(card)
    u, v, callout = locate(map_name, geometry, card["cell"])
    catalog = classify(ability)
    focus = card["classification"] in FOCUS
    bucket = "dont_over_prep"
    if focus:
        bucket = "self_scout" if mode == "self_scout" else "prep_focus"
    vod_hint = HINTS.get((map_name, ability, card["cell"]))
    if vod_hint is None:
        phase = "before barrier drop" if window == "pre" else "in the opening 20 seconds"
        vod_hint = f"Review {callout} {phase}."
    result = {
        "id": f"{map_name}:{side}:{agent}:{ability}:{window}:{cx}:{cy}",
        "player": " / ".join(card["players"]),
        "side": side, "agent": agent, "ability": ability,
        "ability_label": ability.replace("-", " ").title(),
        "category": catalog.category, "aim_vector_mode": catalog.aim_vector_mode,
        "time_window": window, "cell": [cx, cy], "u": u, "v": v, "callout": callout,
        **{field: card[field] for field in COUNT_FIELDS},
        "team_rate": round(card["team_rate"], 4),
        "league_rate": round(card["league_rate"], 4),
        "lift": round(card["team_rate"] - card["league_rate"], 4),
        "classification": card["classification"], "prep_bucket": bucket,
        "vod_hint": vod_hint,
    }
    if evaluated is not None:
        top = evaluated["eval_top_cell"]
        eval_u, eval_v, eval_callout = (locate(map_name, geometry, top) if top is not None
                                       else (None, None, None))
        result.update(
            eval_hits=evaluated["eval_hits"], eval_rounds=evaluated["eval_rounds"],
            eval_rate=(round(evaluated["eval_rate"], 4)
                       if evaluated["eval_rate"] is not None else None),
            eval_status=evaluated["status"], eval_top_cell=list(top) if top is not None else None,
            eval_u=eval_u, eval_v=eval_v, eval_callout=eval_callout,
            shift_meters=(round(evaluated["shift_meters"], 2)
                          if evaluated["shift_meters"] is not None else None),
        )
        if ability == "toxic-screen" and (cx, cy) == (2, -17) and "melya" in card["players"]:
            angle = radians(project_aim_deg(map_name, 358.9))
            result["aim_ray_uv"] = {"du": round(cos(angle), 6), "dv": round(sin(angle), 6)}
    return result


def routine_dots(corpus, team_id, map_name, side, geometry, existing_ids, *, min_hits=4, limit=48):
    dots = []
    for card in ability_cards(corpus, team_id, map_name, side):
        if card["classification"] == "insufficient_league_sample" or card["hit_rounds"] < min_hits:
            continue
        side_, agent, ability, window, cx, cy = card_key(card)
        cid = f"{map_name}:{side_}:{agent}:{ability}:{window}:{cx}:{cy}"
        if cid in existing_ids:
            continue
        u, v, callout = locate(map_name, geometry, card["cell"])
        dots.append({
            "u": u, "v": v, "side": side_, "agent": agent,
            "ability_label": ability.replace("-", " ").title(),
            "callout": callout, "hit_rounds": card["hit_rounds"],
            "team_rounds": card["team_rounds"], "team_rate": round(card["team_rate"], 4),
            "league_rate": round(card["league_rate"], 4), "classification": card["classification"],
        })
    dots.sort(key=lambda d: (-d["hit_rounds"], -d["team_rate"], d["u"], d["v"]))
    return dots[:limit]


def brief_cards(corpus, team_id, map_name, side, geometry, mode, *, min_rate, evaluation=()):
    by_key = {card_key(card): card for card in evaluation}
    cards = []
    for card in ability_cards(corpus, team_id, map_name, side):
        if card["classification"] == "insufficient_league_sample" or card["team_rate"] < min_rate:
            continue
        cards.append(export_card(card, geometry, mode, by_key.get(card_key(card))))
    return sorted(cards, key=lambda card: (card["prep_bucket"] == "dont_over_prep",
                                           -card["lift"], card["id"]))


def sniper_card(corpus, team_id, map_name):
    profiles = sniper_profiles(corpus, team_id, map_name)
    if not profiles:
        return None
    profile = {key: value for key, value in profiles[0].items() if key not in {"team_id", "map_name"}}
    profile["map_series_count"] = sum(
        any((team, name) == (team_id, map_name) for team, name, *_ in series["snipers"])
        for series in corpus
    )
    return profile


def build_demo_bundle(corpus, maps):
    """Build the public bundle from per-series aggregate rows and vector maps."""
    featured = {name: maps[name] for name in FEATURED_MAPS}
    pre_match = select_series(corpus, CUTOFF, exclude={EVAL_SERIES})
    backtest = verify_backtest(corpus, FLYQUEST, "haven", "defender", CUTOFF, EVAL_SERIES)
    haven_cards = brief_cards(pre_match, FLYQUEST, "haven", "defender", featured["haven"],
                              "opponent_backtest", min_rate=.25, evaluation=backtest["cards"])
    haven = {
        "id": "flyquest-red-haven-def",
        "label": "FlyQuest Red · Haven Defense",
        "matchup_context": (
            "Pre-match brief as of 2026-07-19 · Held-out verification: 2026-07-20 "
            "vs Cloud9 GC (Haven 9-13, C9 map pick, Patch 12.11)"
        ),
        "team_name": "FlyQuest Red", "opponent_name": "Cloud9 GC",
        "map_name": "haven", "side": "defender", "mode": "opponent_backtest",
        "cutoff_date": CUTOFF, "eval_date": backtest["eval_date"],
        "eval_score": "FlyQuest Red 13–9 Cloud9 GC",
        "cards": haven_cards,
        "routine_dots": routine_dots(pre_match, FLYQUEST, "haven", "defender", featured["haven"],
                                     {c["id"] for c in haven_cards}, min_hits=4),
        "sniper_card": sniper_card(pre_match, FLYQUEST, "haven"),
    }
    lotus_cards = brief_cards(corpus, CLOUD9, "lotus", None, featured["lotus"],
                              "self_scout", min_rate=.25)
    lotus = {
        "id": "c9gc-lotus-self-scout",
        "label": "Cloud9 GC · Lotus Self-Scout",
        "matchup_context": (
            "Self-scout audit across Cloud9 GC's Lotus games — compare attack and defense "
            "Viper walls against the league."
        ),
        "team_name": "Cloud9 GC", "map_name": "lotus", "side": "both", "mode": "self_scout",
        "cards": lotus_cards,
        "routine_dots": routine_dots(corpus, CLOUD9, "lotus", None, featured["lotus"],
                                     {c["id"] for c in lotus_cards}, min_hits=4),
        "sniper_card": sniper_card(corpus, CLOUD9, "lotus"),
    }
    pearl_cards = brief_cards(corpus, CLOUD9, "pearl", "defender", featured["pearl"],
                              "opponent_scout", min_rate=.20)
    pearl = {
        "id": "c9gc-pearl-sniper",
        "label": "Cloud9 GC · Pearl Defense",
        "matchup_context": (
            "Multi-map coverage — Pearl vector outline, utility baseline denoising, "
            "and defender sniper profile with league context"
        ),
        "team_name": "Cloud9 GC", "map_name": "pearl", "side": "defender", "mode": "opponent_scout",
        "cards": pearl_cards,
        "routine_dots": routine_dots(corpus, CLOUD9, "pearl", "defender", featured["pearl"],
                                     {c["id"] for c in pearl_cards}, min_hits=2),
        "sniper_card": sniper_card(corpus, CLOUD9, "pearl"),
    }
    wall = next((card for card in lotus["cards"]
                 if card["side"] == "attacker" and card["ability"] == "toxic-screen"
                 and card["cell"] == [3, 5] and card["prep_bucket"] == "self_scout"), None)
    defense_wall = next((card for card in lotus["cards"]
                         if card["side"] == "defender" and card["ability"] == "toxic-screen"
                         and card["cell"] == [11, -2] and card["classification"] == "league_default"), None)
    highlight = None
    if wall is not None:
        highlight = {
            "brief_id": lotus["id"], "card_id": wall["id"], "map_name": "lotus", "side": "attacker",
            **{key: wall[key] for key in ("player", "agent", "ability", "ability_label", "callout",
                                         "hit_rounds", "team_rounds", "team_rate", "league_rate", "lift")},
        }
    if wall is not None and defense_wall is not None:
        lotus["matchup_context"] = (
            "Self-scout audit across Cloud9 GC's Lotus games — "
            f"attack tell ({wall['team_rate']:.0%} vs {wall['league_rate']:.0%} league) "
            f"and defense league default ({defense_wall['hit_rounds']}/{defense_wall['team_rounds']} "
            f"team rounds vs {defense_wall['league_rate']:.0%} league)."
        )

    return {
        "meta": {
            "title": "C9 Sightline",
            "subtitle": "League-Baseline Tactical Scouting Brief · Category 1 (VALORANT / Game Changers)",
            "corpus_stats": corpus_stats(corpus), "methodology": METHODOLOGY,
            "rolling_backtest": evaluate_rolling(corpus),
        },
        "maps": featured, "briefs": [haven, lotus, pearl], "self_scout_highlight": highlight,
    }


def main(argv=None):
    from tests.test_compliance import scan_json_compliance

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline-cache", type=Path, required=True)
    parser.add_argument("--maps-cache", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        output = args.out.resolve()
        public_data = PROJECT / "web" / "data"
        if not output.is_relative_to(public_data) or output.suffix != ".json":
            raise ValueError("--out must be a .json file within this project's web/data/")
        if output in {args.baseline_cache.resolve(), args.maps_cache.resolve()}:
            raise ValueError("Use distinct paths for the output and input caches.")
        baseline = json.loads(args.baseline_cache.read_text(encoding="utf-8"))
        if baseline.get("version") != CACHE_VERSION:
            raise ValueError("Unsupported baseline cache version.")
        maps = json.loads(args.maps_cache.read_text(encoding="utf-8"))
        bundle = build_demo_bundle(baseline["series"], maps)
        violations = scan_json_compliance(bundle)
        if violations:
            raise ValueError("Public demo compliance failed:\n" + "\n".join(violations))
        payload = json.dumps(bundle, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
        output.parent.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=output.parent) as directory:
            staged = Path(directory) / output.name
            staged.write_text(payload + "\n", encoding="utf-8")
            staged.replace(output)
        print(f"{output} ({output.stat().st_size:,} bytes)")
    except (KeyError, OSError, ValueError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
