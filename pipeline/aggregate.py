"""Aggregate scouting records without exporting per-event GRID data."""

import argparse
import json
import math
import tempfile
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from .ability_catalog import AIM_MEANING
from .config import data_directory, output_path
from .loader import Index, SNIPERS, WEAPONS, time_bucket

C9 = frozenset({"79", "3429"})
CELL_SIZE = 500
SIDES = {"attacker", "defender"}


def cell(position):
    if position is not None:
        return tuple(math.floor(value / CELL_SIZE) for value in position)


def fraction(n, total):
    return round(n / total, 4) if total else None


@dataclass
class Samples:
    rounds: set = field(default_factory=set)
    round_precision: dict = field(default_factory=dict)
    precision: Counter = field(default_factory=Counter)
    sin: float = 0
    cos: float = 0
    vectors: int = 0

    def add(self, round_number, precision, view=None):
        self.rounds.add(round_number)
        self.round_precision[round_number] = precision
        self.precision[precision] += 1
        if view and any(view):
            angle = math.atan2(view[1], view[0])
            self.sin += math.sin(angle)
            self.cos += math.cos(angle)
            self.vectors += 1

    def merge(self, other):
        self.rounds.update(other.rounds)
        self.round_precision.update(other.round_precision)
        self.precision.update(other.precision)
        self.sin += other.sin
        self.cos += other.cos
        self.vectors += other.vectors

    def metrics(self, total):
        count = len(self.rounds)
        strength = math.hypot(self.sin, self.cos)
        direction = math.degrees(math.atan2(self.sin, self.cos)) % 360 if strength > 1e-8 else None
        return {
            "rounds": count, "total_rounds": total, "round_share": fraction(count, total),
            "events": self.precision.total(), "sampling_events": dict(self.precision),
            "sampling_rounds": dict(Counter(self.round_precision.values())),
            "mean_aim_deg": round(direction % 360, 1) % 360 if direction is not None else None,
            "aim_samples": self.vectors,
            "aim_concentration": round(strength / self.vectors, 3) if self.vectors else None,
        }


def ability_cells(ability):
    for key, samples in sorted(ability.items()):
        player, agent, name, category, aim, bucket, position = key
        dimensions = dict(player=player, agent=agent, ability=name, category=category,
                          aim_vector_mode=aim, time_window=bucket)
        yield dimensions, position, samples


def clusters(grid):
    by_cast = defaultdict(dict)
    for key, samples in grid.items():
        if key[-1] is not None:
            by_cast[key[:-1]][key[-1]] = samples
    for group, cells in sorted(by_cast.items()):
        remaining = set(cells)
        while remaining:
            start = min(remaining)
            remaining.remove(start)
            component = [start]
            combined = Samples()
            for x, y in component:
                combined.merge(cells[x, y])
                for neighbor in ((x - 1, y), (x + 1, y), (x, y - 1), (x, y + 1)):
                    if neighbor in remaining:
                        remaining.remove(neighbor)
                        component.append(neighbor)
            yield (*group, sorted(component)), combined


class Group:
    def __init__(self):
        self.total = 0
        self.opening_coverage = 0
        self.ability = defaultdict(Samples)
        self.combat = defaultdict(Samples)
        self.plants = defaultdict(Samples)
        self.team_weapons = Counter()
        self.players = defaultdict(Counter)
        self.holder_changes = Counter()
        self.holder_agent_changes = Counter()
        self.holder_precision = defaultdict(Counter)
        self.cadence = Counter()

    def ingest(self, tid, rnd, game, previous):
        self.total += 1
        number = self.total
        self.cadence[game.rate] += 1
        teammates = {pid: info[1:] for pid, info in rnd.players.items() if info[0] == tid}
        held = {pid: rnd.opening[pid] for pid in teammates if pid in rnd.opening}
        if teammates and len(held) == len(teammates):
            self.opening_coverage += 1
        present = set().union(*held.values())
        for weapon in present:
            self.team_weapons[f"opening_{weapon}"] += 1
        if present & SNIPERS:
            self.team_weapons["opening_any_sniper"] += 1
        acquisitions = set()
        for pid, identity in teammates.items():
            counts = self.players[identity]
            counts["roster_rounds"] += 1
            if pid not in held:
                continue
            counts["observed_opening_rounds"] += 1
            for weapon in held[pid]:
                counts[f"opening_{weapon}"] += 1
                if pid in rnd.buy_phase_start and weapon not in rnd.buy_phase_start[pid]:
                    acquisitions.add(weapon)
                    counts[f"new_during_buy_phase_{weapon}"] += 1
            if held[pid] & SNIPERS:
                counts["opening_any_sniper"] += 1
                self.holder_precision[identity][game.rate] += 1
        for weapon in acquisitions:
            self.team_weapons[f"new_during_buy_phase_{weapon}"] += 1
        if acquisitions & SNIPERS:
            self.team_weapons["new_during_buy_phase_any_sniper"] += 1
        if previous and previous.sides.get(tid) == rnd.sides.get(tid):
            for weapon in sorted(WEAPONS):
                old = {p for p, weapons in previous.opening.items()
                       if weapon in weapons and p in previous.players and previous.players[p][0] == tid}
                new = {p for p, weapons in held.items() if weapon in weapons}
                if old and new:
                    if old != new:
                        self.holder_changes[weapon] += 1
                    if {previous.players[p][2] for p in old} != {teammates[p][1] for p in new}:
                        self.holder_agent_changes[weapon] += 1

        first = next((event for event in rnd.events if event.kind == "player-killed-player"), None)
        if first:
            for pid, label in ((first.actor, "first_kills"), (first.target, "first_deaths")):
                if pid in teammates:
                    counts = self.players[teammates[pid]]
                    counts[label] += 1
                    for weapon in held.get(pid, ()):
                        counts[f"{label}_while_opening_{weapon}"] += 1
                    if label == "first_kills" and first.weapon in WEAPONS:
                        counts[f"first_kills_with_{first.weapon}"] += 1
        purchased = defaultdict(set)
        pickups = defaultdict(set)
        for event in rnd.events:
            if event.actor not in teammates:
                continue
            identity = teammates[event.actor]
            bucket = time_bucket(rnd.elapsed(event.time))
            location = cell(event.position)
            if event.ability:
                key = (*identity, event.ability, event.category, event.aim_vector_mode, bucket, location)
                if location is not None:
                    precision = game.rate if event.frame_position else "GRID_only"
                    self.ability[key].add(number, precision, event.view)
            elif event.kind == "player-completed-plantBomb" and location is not None:
                self.plants[(*identity, bucket, location)].add(number, "GRID_event")
            elif event.weapon in WEAPONS:
                if event.kind == "player-purchased-item":
                    purchased[event.weapon].add(identity)
                elif event.kind == "player-pickedUp-item":
                    pickups[event.weapon].add(identity)
                elif event.kind in {"player-killed-player", "player-damaged-player"}:
                    kind = "kill" if event.kind == "player-killed-player" else "damage"
                    key = (*identity, event.weapon, bucket, kind, location, cell(event.target_position))
                    self.combat[key].add(number, "GRID_event")
        if purchased:
            self.team_weapons["purchase_feed_rounds"] += 1
        for weapon, owners in purchased.items():
            self.team_weapons[f"confirmed_purchase_{weapon}"] += 1
            for owner in owners:
                self.players[owner][f"confirmed_purchase_{weapon}"] += 1
        if purchased.keys() & SNIPERS:
            self.team_weapons["confirmed_purchase_any_sniper"] += 1
        for weapon, owners in pickups.items():
            self.team_weapons[f"pickup_{weapon}"] += 1
            for owner in owners:
                self.players[owner][f"pickup_{weapon}"] += 1

    def summarize(self, context, insights):
        total = self.total
        grid = []
        for dimensions, position, samples in ability_cells(self.ability):
            grid.append(dict(**dimensions, cell=position, rounds_with_cast=len(samples.rounds),
                             **samples.metrics(total)))
        hotspots = []
        for key, samples in clusters(self.ability):
            player, agent, ability, category, aim, bucket, cells = key
            n = len(samples.rounds)
            evidence = dict(**context, player=player, agent=agent, ability=ability, category=category,
                            aim_vector_mode=aim, time_window=bucket, cells=cells,
                            rounds_with_cast=n, **samples.metrics(total))
            hotspots.append(evidence)
            precise = samples.rounds and all(p in {"1Hz", "5Hz"} for p in samples.round_precision.values())
            if n >= 5 and total >= 10 and n / total >= .25 and precise:
                insights.append(dict(kind="repeated_cast_origin", evidence=f"{n}/{total} rounds", **evidence))
        players = []
        for (player, agent), counts in sorted(self.players.items()):
            observed = counts["observed_opening_rounds"]
            opening = {weapon: dict(rounds=counts[f"opening_{weapon}"],
                                   share=fraction(counts[f"opening_{weapon}"], observed))
                       for weapon in (*sorted(WEAPONS), "any_sniper")}
            players.append(dict(player=player, agent=agent, counts=dict(counts), opening=opening))
            count = counts["opening_any_sniper"]
            if count >= 5 and total >= 10 and count / total >= .25:
                insights.append(dict(kind="repeated_opening_sniper_holder", **context, player=player,
                                     agent=agent, rounds=count, total_rounds=total,
                                     round_share=fraction(count, total), evidence=f"{count}/{total} rounds",
                                     sampling_rounds=dict(self.holder_precision[player, agent]),
                                     evidence_source="GRID freeze-end inventory"))
        combat = [
            dict(player=player, agent=agent, weapon=weapon, time_window=bucket, kind=kind,
                 origin_cell=origin, target_cell=target, **samples.metrics(total))
            for (player, agent, weapon, bucket, kind, origin, target), samples in sorted(
                self.combat.items(), key=lambda pair: repr(pair[0])
            )
        ]
        plants = [
            dict(player=player, agent=agent, time_window=bucket, cell=position, **samples.metrics(total))
            for (player, agent, bucket, position), samples in sorted(self.plants.items())
        ]
        weapon_summary = {}
        for weapon in (*sorted(WEAPONS), "any_sniper"):
            opening = self.team_weapons[f"opening_{weapon}"]
            newly_held = self.team_weapons[f"new_during_buy_phase_{weapon}"]
            purchased = self.team_weapons[f"confirmed_purchase_{weapon}"]
            weapon_summary[weapon] = dict(
                opening_rounds=opening, opening_rate=fraction(opening, total),
                new_during_buy_phase_rounds=newly_held,
                buy_phase_acquisition_proxy_rate=fraction(newly_held, total),
                confirmed_purchase_rounds=purchased,
                confirmed_purchase_rate=None,
                observed_purchase_event_round_share=(fraction(purchased, total)
                                                     if self.team_weapons["purchase_feed_rounds"] else None),
                pickup_rounds=self.team_weapons[f"pickup_{weapon}"],
            )
        return dict(**context, total_rounds=total, sampling_rounds=dict(self.cadence),
                    utility_grid=grid, utility_hotspots=hotspots, plant_hotspots=plants,
                    sniper_profile=dict(weapons=weapon_summary, players=players, combat_hotspots=combat,
                                        opening_inventory_complete_rounds=self.opening_coverage,
                                        purchase_event_observed_rounds=self.team_weapons["purchase_feed_rounds"],
                                        holder_changes=dict(self.holder_changes),
                                        holder_agent_changes=dict(self.holder_agent_changes)))


def aggregate(index, selected, include_opponents=False):
    groups = defaultdict(Group)
    audit = Counter()
    rates = Counter()
    series_rates = Counter()
    unknown = Counter()
    for sid in index.select(selected):
        audit["scanned_series"] += 1
        series = index.load(sid)
        audit.update(series.audit)
        audit["valid_games"] += len(series.games)
        series_cadences = {game.rate for game in series.games}
        if series_cadences:
            series_rates[next(iter(series_cadences)) if len(series_cadences) == 1 else "mixed"] += 1
        for game in series.games:
            rates[game.rate] += 1
            previous = None
            for rnd in game.rounds.values():
                audit["completed_rounds"] += 1
                audit["rounds_missing_freeze_end"] += int(rnd.freeze_end is None)
                for event in rnd.events:
                    if event.ability:
                        audit["ability_casts"] += 1
                        audit["joined_ability_casts"] += event.joined
                        audit["gap_exceeded_corrected"] += event.corrected
                        if not event.classified:
                            unknown[event.ability] += 1
                    audit["explicit_weapon_purchases"] += int(event.kind == "player-purchased-item" and event.weapon in WEAPONS)
                for tid, side in rnd.sides.items():
                    if side in SIDES and (include_opponents or tid in selected):
                        groups[tid, game.name, side].ingest(tid, rnd, game, previous)
                previous = rnd

    insights = []
    output = []
    for (team_id, map_name, side), group in sorted(groups.items()):
        context = dict(team_id=team_id, team_name=index.teams.get(team_id, team_id), map_name=map_name, side=side)
        output.append(group.summarize(context, insights))
    insights.sort(key=lambda i: (-i["round_share"], -i["rounds"], i["team_id"], i["map_name"], i["player"]))
    return {
        "audit_report": {
            **dict.fromkeys(("scanned_series", "valid_games", "invalid_series", "invalid_sessions",
                            "rolled_back_games", "multi_session_files", "sessions", "completed_rounds",
                            "rounds_missing_freeze_end", "game_index_mismatches",
                            "gap_exceeded_corrected", "explicit_weapon_purchases",
                            "ability_casts", "joined_ability_casts"), 0),
            **audit, "sampling_games": {"5Hz": 0, "1Hz": 0, **rates},
            "sampling_series": {"5Hz": 0, "1Hz": 0, **series_rates},
            "unclassified_ability_ids": sorted(unknown),
        },
        "method": {
            "cell_size_cm": CELL_SIZE, "cell_index": "floor(x/500), floor(y/500) in GRID map coordinates",
            "aim_modes": AIM_MEANING,
            "hotspot": "Four-neighbor cells grouped by player, ability and round time window.",
            "buy_rate": "Direct buy rate is unavailable without purchase telemetry. Inventory additions during freeze are a proxy and can include pickups, team drops or carryover omitted from the start snapshot.",
            "combat": "Damage events describe observed hits. GRID does not identify missed shots or label bomb sites. Plant cells are derived from planter coordinates.",
            "holder_changes": "Differences between consecutive rounds on the same map and side, when both rounds have a holder of the weapon.",
            "first_blood": "First enemy player kill in the round after undo processing.",
            "insight_threshold": "At least 5 observed rounds, at least 10 total rounds, at least 25% round share. Cast insights require supplement-backed positions. Rates are descriptive, not out-of-sample estimates.",
        },
        "groups": output, "coach_insights": insights,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir")
    scope = parser.add_mutually_exclusive_group(required=True)
    scope.add_argument("--team-ids", help="Comma-separated GRID VALORANT team IDs")
    scope.add_argument("--all-c9-and-opponents", action="store_true",
                       help="Include both teams from the Cloud9 and Cloud9 GC series")
    parser.add_argument("--out", required=True)
    args = parser.parse_args(argv)
    try:
        output = output_path(args.out)
        selected = C9 if args.all_c9_and_opponents else {s.strip() for s in args.team_ids.split(",") if s.strip()}
        index = Index(data_directory(args.data_dir))
        if not selected or (missing := selected - index.teams.keys()):
            parser.error(f"Missing or unknown VALORANT team IDs: {', '.join(sorted(missing)) if selected else '(empty)'}")
        summary = aggregate(index, selected, args.all_c9_and_opponents)
        output.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=output.parent) as temp:
            staging = Path(temp) / output.name
            with staging.open("w", encoding="utf-8") as stream:
                json.dump(summary, stream, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
                stream.write("\n")
            staging.replace(output)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
