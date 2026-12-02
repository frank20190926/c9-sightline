"""Read GRID one envelope at a time, retaining only scouting records per series."""

import csv
import json
from collections import Counter, defaultdict
from compression import zstd
from dataclasses import dataclass, field
from datetime import datetime, timezone
from statistics import median

from .ability_catalog import classify

WEAPONS = frozenset({"operator", "odin", "marshal", "outlaw"})
SNIPERS = WEAPONS - {"odin"}


def rows(path):
    with path.open(encoding="utf-8", newline="") as stream:
        yield from csv.DictReader(stream)


def json_lines(path):
    with zstd.open(path, "rt", encoding="utf-8") as stream:
        for line in stream:
            if line.strip():
                yield json.loads(line)


class Index:
    def __init__(self, root):
        self.root = root
        self.teams = {r["team_id"]: r["name"] for r in rows(root / "meta/teams.csv") if r["title"] == "val"}
        self.series = {r["series_id"]: r for r in rows(root / "val/series.csv")}
        self.start_times = {sid: (r.get("start_time") or r.get("scheduled_start") or r.get("date"))
                            for sid, r in self.series.items()}
        self.games = defaultdict(list)
        self.rosters = defaultdict(dict)
        for r in rows(root / "meta/games.csv"):
            if r["title"] == "val":
                self.games[r["series_id"]].append(r)
        for r in rows(root / "meta/rosters.csv"):
            if r["title"] == "val":
                key = (r["series_id"], int(r["session"]), r["game_id"])
                self.rosters[key][r["player_id"]] = r

    def select(self, team_ids):
        team_ids = set(team_ids)
        for sid in self.series:
            if any({g["team1_id"], g["team2_id"]} & team_ids for g in self.games[sid]):
                yield sid

    def load(self, sid):
        entry = self.series[sid]
        validity = {}
        for row in self.games[sid]:
            number = int(row["session"])
            validity[number] = validity.get(number, True) and row["session_valid"] == "True"
        supplement = entry["ability_supplement"]
        casts, rates, off_grid_casts = read_supplement(
            self.root / supplement if supplement else None, include_off_grid=True)
        result = read_series(json_lines(self.root / entry["file"]), casts, rates, validity,
                             lambda number, game: self.rosters[sid, number, game],
                             off_grid_casts=off_grid_casts, start_time=self.start_times[sid])
        metadata = {(int(row["session"]), row["game_id"]): row for row in self.games[sid]}
        for game in result.games:
            row = metadata.get((game.session, game.id), {})
            game.patch = row.get("patch") or None
            game.start_time = row.get("started_at") or game.start_time
        expected = {
            row["game_id"]: (row["map"], {row[f"team{i}_id"]: int(row[f"team{i}_score"])
                                           for i in (1, 2) if row[f"team{i}_score"]})
            for row in self.games[sid] if row["session_valid"] == "True" and row["finished"] == "True"
        }
        actual = {game.id: (game.name, game.scores) for game in result.games}
        result.audit["game_index_mismatches"] = sum(expected.get(gid) != actual.get(gid)
                                                     for gid in expected.keys() | actual.keys())
        return result


def read_supplement(path, *, include_off_grid=False):
    """Read joined casts and cadence, optionally returning off-grid records by game."""
    casts = {}
    off_grid_casts = defaultdict(list)
    gaps = defaultdict(list)
    if path is not None and path.is_file():
        for record in json_lines(path):
            before, after = record["frame_before"], record["frame_after"]
            if before and after and (interval := after["offset_ms"] - before["offset_ms"]) > 0:
                gaps[record["game_id"]].append(interval)
            if record["in_grid"] is True and record["grid_event_id"]:
                casts[record["grid_event_id"]] = record
            elif include_off_grid and record["in_grid"] is False:
                off_grid_casts[record["game_id"]].append(record)
    rates = {game: "5Hz" if median(values) < 600 else "1Hz" for game, values in gaps.items()}
    return (casts, rates, dict(off_grid_casts)) if include_off_grid else (casts, rates)


def cast_frame(record):
    if record["quality"] == "gap_exceeded":
        frames = [record.get(key) for key in ("frame_before", "frame_after")]
        return min((frame for frame in frames if frame), key=lambda frame: abs(frame["offset_ms"]), default={})
    return record.get("interpolated") or {}


def xy(position):
    if position and position.get("x") is not None and position.get("y") is not None:
        return position["x"], position["y"]
    return None


def merge_state(base, patch):
    """GRID partial state carries absolute values. Merge entity arrays by ID."""
    for key, value in patch.items():
        previous = base.get(key)
        if isinstance(previous, dict) and isinstance(value, dict):
            merge_state(previous, value)
        elif isinstance(value, list) and value and all(isinstance(x, dict) and "id" in x for x in value):
            entities = {x["id"]: x for x in previous or ()}
            for entity in value:
                merge_state(entities.setdefault(entity["id"], {}), entity)
            base[key] = list(entities.values())
        else:
            base[key] = value


@dataclass
class Round:
    sides: dict = field(default_factory=dict)
    players: dict = field(default_factory=dict)
    opening: dict = field(default_factory=dict)
    buy_phase_start: dict = field(default_factory=dict)
    closing: dict = field(default_factory=dict)
    freeze_end: float | None = None
    finished: bool = False
    events: list = field(default_factory=list)

    def elapsed(self, time):
        return None if self.freeze_end is None else round(time - self.freeze_end, 3)


def time_bucket(elapsed):
    if elapsed is None:
        return "unknown"
    if elapsed < 0:
        return "pre"
    if elapsed < 20:
        return "0-20s"
    if elapsed < 40:
        return "20-40s"
    return "40s+"


@dataclass
class Event:
    kind: str
    actor: str
    target: str
    time: float
    position: tuple | None = None
    target_position: tuple | None = None
    weapon: str | None = None
    ability: str | None = None
    view: tuple | None = None
    corrected: bool = False
    classified: bool = True
    category: str | None = None
    aim_vector_mode: str | None = None
    in_grid: bool = True
    joined: bool = False
    frame_position: bool = False
    slot: str | None = None
    quality: str | None = None


@dataclass
class Game:
    id: str
    name: str = ""
    scores: dict = field(default_factory=dict)
    finished: bool = False
    rate: str = "unknown"
    rounds: dict = field(default_factory=dict)
    session: int = 0
    start_time: str | None = None
    patch: str | None = None


@dataclass
class Series:
    games: list = field(default_factory=list)
    audit: Counter = field(default_factory=Counter)
    start_time: str | None = None

    @property
    def date(self):
        return self.start_time[:10] if self.start_time else None

    @property
    def patches(self):
        return tuple(sorted({game.patch for game in self.games if game.patch}))


def weapon_set(player):
    return frozenset(item["id"] for item in player.get("inventory", {}).get("items", ())
                     if item["id"] in WEAPONS and item.get("quantity", 0) > 0)


def capture_round(round_, state, roster, stage):
    for team in state.get("teams", ()):
        tid = team["id"]
        round_.sides[tid] = team.get("side")
        for player in team.get("players", ()):
            pid = player["id"]
            row = roster.get(pid, {})
            if player.get("participationStatus", row.get("participation_status", "active")) != "active":
                continue
            agent = player.get("character", {}).get("name") or row.get("character_name") or "unknown"
            round_.players[pid] = (tid, player.get("name") or row.get("player_name") or pid, agent)
            if stage and "inventory" in player:
                getattr(round_, stage)[pid] = weapon_set(player)


def weapon_source(event, kind):
    delta = event["actor"].get("stateDelta", {}).get("game", {})
    if kind == "player-killed-player":
        return next((key for key, count in delta.get("weaponKills", {}).items() if count), None)
    if kind == "player-damaged-player":
        return next((item["source"]["name"] for item in delta.get("damageDealtSources", ())
                     if item.get("occurrenceCount")), None)
    if kind in {"player-purchased-item", "player-pickedUp-item", "player-dropped-item"}:
        return event["target"]["id"]
    return None


def ability_event(actor, ability, time, supplement, position=None):
    slot = supplement.get("slot") if supplement else None
    quality = supplement.get("quality") if supplement else None
    spec = classify(ability, slot)
    frame = cast_frame(supplement) if supplement else {}
    frame_position = xy(frame.get("position"))
    off_grid = supplement is not None and supplement.get("in_grid") is False
    view = (xy(frame.get("view")) if off_grid or spec.aim_vector_mode in
            {"direct_place", "projectile_ray"} else None)
    return Event("player-used-ability", actor, ability, time, frame_position or position,
                 ability=ability, view=view, corrected=bool(frame and quality == "gap_exceeded"),
                 classified=spec.classified, category=spec.category, aim_vector_mode=spec.aim_vector_mode,
                 in_grid=not off_grid, joined=supplement is not None,
                 frame_position=frame_position is not None, slot=slot, quality=quality)


def extract(event, time, casts, game_id):
    kind = event["type"]
    actor, target = event["actor"], event["target"]
    position = xy(actor.get("state", {}).get("game", {}).get("position"))
    victim_position = xy(target.get("state", {}).get("game", {}).get("position"))
    weapon = weapon_source(event, kind)
    if kind != "player-used-ability":
        return Event(kind, actor["id"], target["id"], time, position, victim_position, weapon)
    supplement = casts.get(event["id"])
    if supplement and (supplement["game_id"] != game_id or supplement["player_id"] != actor["id"]):
        supplement = None
    return ability_event(actor["id"], target["id"], time, supplement, position)


def attribute_off_grid(games, casts, audit):
    audit["off_grid_attributed"] = 0
    audit["off_grid_unattributed"] = sum(map(len, casts.values()))
    eligible = defaultdict(list)
    for game in games:
        eligible[game.id].extend(rnd for rnd in game.rounds.values() if rnd.freeze_end is not None)
    for gid, rounds in eligible.items():
        rounds.sort(key=lambda rnd: rnd.freeze_end)
        for cast in casts.get(gid, ()):
            timestamp = epoch(cast["occurred_at"])
            pid = cast["player_id"]
            for rnd in rounds:
                if pid in rnd.players and rnd.freeze_end - 60 <= timestamp <= rnd.freeze_end + 5:
                    rnd.events.append(ability_event(pid, cast["ability"], timestamp, cast))
                    audit["off_grid_attributed"] += 1
                    audit["off_grid_unattributed"] -= 1
                    break


def epoch(value):
    parsed = datetime.fromisoformat(value)
    return (parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)).timestamp()


_PLAYER_EVENTS = {
    "player-used-ability", "player-killed-player", "player-damaged-player",
    "player-purchased-item", "player-pickedUp-item", "player-dropped-item",
    "player-completed-plantBomb", "team-completed-plantBomb",
}


class Session:
    def __init__(self):
        self.state = {}
        self.games = {}
        self.rolled_back = set()
        self.game_id = None
        self.round_id = None

    def apply(self, event, timestamp, casts, roster):
        kind = event["type"]
        actor, target = event["actor"], event["target"]
        patch = event.get("seriesState", {})
        if event.get("includesFullState") and patch:
            self.state = patch
        elif patch:
            merge_state(self.state, patch)
        if kind == "series-!started-game":
            gid = target["id"]
            self.rolled_back.add(gid)
            self.games.pop(gid, None)
            self.state["games"] = [g for g in self.state.get("games", ()) if g["id"] != gid]
            if self.game_id == gid:
                self.game_id = self.round_id = None
            return
        if kind == "series-started-game":
            self.game_id, self.round_id = target["id"], None
            self.games.setdefault(self.game_id, Game(self.game_id)).start_time = (
                datetime.fromtimestamp(timestamp, timezone.utc).isoformat())
        elif kind in {"game-started-round", "game-ended-round", "game-!started-round", "game-!ended-round"}:
            self.game_id, self.round_id = actor["id"], target["id"]
        elif not event.get("includesFullState") and len(patch.get("games", ())) == 1:
            self.game_id = patch["games"][0]["id"]
        if actor["type"] == "round":
            self.round_id = actor["id"]
        if kind == "series-ended-game":
            self.game_id = target["id"]
        states = {g["id"]: g for g in self.state.get("games", ())}
        if event.get("includesFullState"):
            for gid, state in states.items():
                if gid not in self.rolled_back:
                    game = self.games.setdefault(gid, Game(gid))
                    game.name = state.get("map", {}).get("name") or game.name
                    game.finished = state.get("finished", game.finished)
                    game.scores = {team["id"]: team["score"] for team in state.get("teams", ()) if "score" in team}
        gid, rid = self.game_id, self.round_id
        if gid is None or gid in self.rolled_back or rid is None:
            return
        state = states.get(gid, {})
        game = self.games.setdefault(gid, Game(gid))
        if kind == "game-!started-round":
            game.rounds.pop(rid, None)
            self.round_id = None
            return
        normalized = kind.replace("-!", "-")
        structural = normalized in {"game-started-round", "round-ended-freezetime", "game-ended-round"}
        if not structural and normalized not in _PLAYER_EVENTS:
            return
        rnd = game.rounds.setdefault(rid, Round())
        if structural:
            stage = {
                "game-started-round": "buy_phase_start", "round-ended-freezetime": "opening",
                "game-ended-round": "closing",
            }[normalized]
            if kind == normalized:
                capture_round(rnd, state, roster(gid), stage)
            if normalized == "round-ended-freezetime":
                rnd.freeze_end = timestamp if kind == normalized else None
                if rnd.freeze_end is None:
                    rnd.opening.clear()
            if normalized == "game-ended-round":
                rnd.finished = kind == normalized
            return
        item = extract(event if kind == normalized else {**event, "type": normalized}, timestamp, casts, gid)
        if kind != normalized:
            for candidate in reversed(tuple(game.rounds.values())):
                for i in range(len(candidate.events) - 1, -1, -1):
                    prior = candidate.events[i]
                    if (prior.kind, prior.actor, prior.target, prior.weapon) == (normalized, item.actor, item.target, item.weapon):
                        candidate.events.pop(i)
                        return
        elif normalized != "player-damaged-player" or item.weapon in WEAPONS:
            rnd.events.append(item)


def read_series(envelopes, casts=None, rates=None, validity=None, roster=None, *,
                off_grid_casts=None, start_time=None):
    casts, rates, validity = casts or {}, rates or {}, validity or {}
    roster = roster or (lambda session, game: {})
    result = Series(start_time=start_time)
    earliest = float("inf")
    session = None
    number = 0

    def finish():
        result.audit["sessions"] += 1
        result.audit["rolled_back_games"] += len(session.rolled_back)
        if validity.get(number, True) is not True or session.state.get("valid") is not True:
            result.audit["invalid_sessions"] += 1
            return
        for game in session.games.values():
            if game.finished and game.name:
                game.session = number
                game.rate = rates.get(game.id, "unknown")
                game.rounds = {rid: r for rid, r in game.rounds.items() if r.finished}
                result.games.append(game)

    for envelope in envelopes:
        timestamp = epoch(envelope["occurredAt"])
        if not start_time and timestamp < earliest:
            earliest, result.start_time = timestamp, envelope["occurredAt"]
        for event in envelope["events"]:
            if event["type"] == "grid-started-feed" or session is None:
                if session is not None:
                    finish()
                session = Session()
                number += 1
            session.apply(event, timestamp, casts, lambda gid: roster(number, gid))
    if session is not None:
        finish()
    attribute_off_grid(result.games, off_grid_casts or {}, result.audit)
    result.audit["multi_session_files"] = int(number > 1)
    result.audit["invalid_series"] = int(number > 0 and result.audit["invalid_sessions"] == number)
    return result
