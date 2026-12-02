"""Build original minimap geometry from coarse, local GRID aggregates."""

import argparse
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime, timezone
import json
import math
import os

from .config import data_directory, output_path
from .loader import Session, json_lines, rows, xy

PROJECTIONS = {
    "haven": (7.5e-5, -7.5e-5, 1.09345, 0.642728),
    "lotus": (7.2e-5, -7.2e-5, 0.454789, 0.917752),
    "pearl": (7.8e-5, -7.8e-5, 0.480469, 0.916016),
}
CALLOUTS = {
    "haven": (("Mid", .55, .50), ("Garage", .52, .66), ("A Long", .63, .15),
              ("C Long", .62, .83), ("A Sewer", .43, .30), ("A Lobby", .77, .26)),
    "lotus": (("C Main", .21, .57), ("C Mound", .27, .68), ("B Main", .47, .60),
              ("A Main", .73, .50), ("A Rubble", .69, .62), ("A Lobby", .64, .73)),
    "pearl": (("Mid", .55, .53), ("B Long", .24, .62), ("B Ramp", .29, .76),
              ("A Main", .80, .66), ("A Art", .67, .47), ("A Lobby", .73, .80)),
}
FINE = 250
COARSE = 500
NEIGHBORS = ((1, 0), (0, 1), (-1, 0), (0, -1))


def project(point, params):
    x, y = point
    xm, ym, xa, ya = params
    return y * xm + xa, x * ym + ya


def cell_center(cx, cy, size):
    return (cx + .5) * size, (cy + .5) * size


def project_cell_center(map_name, cx, cy, cell_size=COARSE):
    """Project a floor-indexed cell center. Unknown maps need corpus bounds."""
    return project(cell_center(cx, cy, cell_size),
                   PROJECTIONS[map_name.casefold()])


def project_aim_deg(map_name, world_deg):
    """Return screen atan2(dv, du) in [0, 360), with screen y increasing down."""
    xm, ym, _, _ = PROJECTIONS[map_name.casefold()]
    angle = math.radians(world_deg % 360)
    return math.degrees(math.atan2(math.cos(angle) * ym, math.sin(angle) * xm)) % 360


def adjacent(cell):
    x, y = cell
    return ((x + dx, y + dy) for dx, dy in NEIGHBORS)


def largest_component(counts, min_visits=3):
    remaining = {cell for cell, count in counts.items() if count >= min_visits}
    largest = set()
    for start in sorted(remaining):
        if start not in remaining:
            continue
        remaining.remove(start)
        component = {start}
        stack = [start]
        while stack:
            for cell in adjacent(stack.pop()):
                if cell in remaining:
                    remaining.remove(cell)
                    component.add(cell)
                    stack.append(cell)
        if len(component) > len(largest):
            largest = component
    return largest


def close_gaps(cells):
    votes = Counter(neighbor for cell in cells for neighbor in adjacent(cell)
                    if neighbor not in cells)
    return cells | {cell for cell, count in votes.items() if count >= 3}


def signed_area(loop):
    return sum(x * v - y * u for (x, y), (u, v) in zip(loop, loop[1:])) / 2


def trace_boundaries(cells):
    """Trace occupied-left directed edges. Positive rings enclose floor."""
    edges = defaultdict(set)
    for x, y in cells:
        corners = ((x, y), (x + 1, y), (x + 1, y + 1), (x, y + 1))
        outside = ((x, y - 1), (x + 1, y), (x, y + 1), (x - 1, y))
        for i, neighbor in enumerate(outside):
            if neighbor not in cells:
                edges[corners[i]].add(corners[(i + 1) % 4])
    loops = []
    for first in sorted(edges):
        while edges[first]:
            path = [first]
            indices = {first: 0}
            current, following = first, min(edges[first])
            while True:
                edges[current].remove(following)
                dx = following[0] - current[0]
                dy = following[1] - current[1]
                if following in indices:
                    split = indices[following]
                    loops.append(path[split:] + [following])
                    for point in path[split + 1:]:
                        del indices[point]
                    del path[split + 1:]
                else:
                    indices[following] = len(path)
                    path.append(following)
                if following == first:
                    break
                x, y = following
                # Prefer left at a diagonal contact to follow the occupied cell.
                current, following = following, next(
                    p for p in ((x - dy, y + dx), (x + dx, y + dy), (x + dy, y - dx))
                    if p in edges[following]
                )
    return sorted(loops, key=lambda loop: (-abs(signed_area(loop)), loop))


def distance_sq(point, start, end):
    dx, dy = end[0] - start[0], end[1] - start[1]
    px, py = point[0] - start[0], point[1] - start[1]
    length_sq = dx * dx + dy * dy
    t = min(1, max(0, (dx * px + dy * py) / length_sq)) if length_sq else 0
    return (px - t * dx) ** 2 + (py - t * dy) ** 2


def douglas_peucker(points, tolerance):
    keep = {0, len(points) - 1}
    pending = [(0, len(points) - 1)]
    while pending:
        start, end = pending.pop()
        error, index = max(
            ((distance_sq(points[i], points[start], points[end]), i)
             for i in range(start + 1, end)), default=(0, start)
        )
        if error > tolerance ** 2:
            keep.add(index)
            pending.extend(((start, index), (index, end)))
    return [points[i] for i in sorted(keep)]


def is_simple_loop(loop):
    if len(loop) < 4 or loop[0] != loop[-1] or len(set(loop[:-1])) != len(loop) - 1:
        return False
    if not signed_area(loop):
        return False

    def cross(a, b, c):
        return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])

    segments = list(zip(loop, loop[1:]))
    for i, (a, b) in enumerate(segments[:-2]):
        for j in range(i + 2, len(segments) - (i == 0)):
            c, d = segments[j]
            if any(max(a[k], b[k]) < min(c[k], d[k]) or
                   max(c[k], d[k]) < min(a[k], b[k]) for k in (0, 1)):
                continue
            if cross(a, b, c) * cross(a, b, d) <= 0 and cross(c, d, a) * cross(c, d, b) <= 0:
                return False
    return True


def simplify_loop(loop, tolerance=.60):
    split = max(range(1, len(loop) - 1), key=lambda i: math.dist(loop[0], loop[i]))
    for epsilon in (tolerance, 0):
        simplified = (douglas_peucker(loop[:split + 1], epsilon)[:-1]
                      + douglas_peucker(loop[split:], epsilon))
        if is_simple_loop(simplified) and signed_area(simplified) * signed_area(loop) > 0:
            return simplified
    return loop


def weighted_center(cells, counts):
    total = sum(counts[cell] for cell in cells)
    return tuple(sum((cell[i] + .5) * counts[cell] for cell in cells) * COARSE / total
                 for i in (0, 1))


def site_clusters(counts, k):
    """Weighted Lloyd clustering seeded from dense, spatially separated cells."""
    cells = sorted(counts)
    if not cells:
        return []
    seeds = [max(cells, key=counts.get)]
    while len(seeds) < min(k, len(cells)):
        seeds.append(max(cells, key=lambda p: min(math.dist(p, s) ** 2 for s in seeds)
                         * math.sqrt(counts[p])))
    centers = [weighted_center([cell], counts) for cell in seeds]
    previous = None
    for _ in range(50):
        groups = [[] for _ in centers]
        for cell in cells:
            point = cell_center(*cell, COARSE)
            index = min(range(len(centers)), key=lambda i: math.dist(point, centers[i]))
            groups[index].append(cell)
        if groups == previous:
            break
        previous = groups
        centers = [weighted_center(group, counts) if group else center
                   for group, center in zip(groups, centers)]
    return [(group, weighted_center(group, counts)) for group in groups if group]


def normalized(point):
    return tuple(round(min(1, max(0, value)), 4) for value in point)


def region_box(cells, params):
    low = tuple((min(cell[i] for cell in cells) - .15) * COARSE for i in (0, 1))
    high = tuple((max(cell[i] for cell in cells) + 1.15) * COARSE for i in (0, 1))
    a, b = project(low, params), project(high, params)
    u0, u1 = sorted((a[0], b[0]))
    v0, v1 = sorted((a[1], b[1]))
    return [normalized(point) for point in
            ((u0, v0), (u1, v0), (u1, v1), (u0, v1), (u0, v0))]


def label_sites(map_name, counts, params):
    clusters = site_clusters(counts, 2 if map_name == "pearl" else 3)
    axis = 1 if map_name == "haven" else 0
    direction = -1 if map_name in {"lotus", "pearl"} else 1
    ordered = sorted(clusters, key=lambda item: direction * project(item[1], params)[axis])
    return {
        label: {"polygon": region_box(cells, params), "center": normalized(project(center, params))}
        for label, (cells, center) in zip("ABC", ordered)
    }


def cell_at(point, size):
    return tuple(math.floor(value / size) for value in point)


class GeometrySession(Session):
    """Reuse GRID state reconstruction and capture positions at buy-phase start."""

    def apply(self, event, timestamp, casts, roster):
        super().apply(event, timestamp, casts, roster)
        if self.game_id is None or self.round_id is None:
            return
        game = self.games.get(self.game_id)
        if game is None or (rnd := game.rounds.get(self.round_id)) is None:
            return
        if event["type"] in {"game-started-round", "round-ended-freezetime"}:
            state = next((g for g in self.state.get("games", ()) if g["id"] == game.id), {})
            positions = Counter()
            size = COARSE if event["type"] == "game-started-round" else FINE
            for team in state.get("teams", ()):
                for player in team.get("players", ()):
                    if player["id"] in rnd.players and (point := xy(player.get("position"))) is not None:
                        positions[team.get("side"), cell_at(point, size)] += 1
            if event["type"] == "game-started-round":
                rnd.spawn_positions = positions
            else:
                rnd.freeze_positions = positions
        elif event["type"] == "round-!ended-freezetime":
            rnd.freeze_positions = Counter()
            size = COARSE if event["type"] == "game-started-round" else FINE


def add_game(game, totals):
    occupancy, plants, spawns, _ = totals
    for rnd in game.rounds.values():
        if not rnd.finished:
            continue
        if rnd.freeze_end is not None:
            spawns.update(getattr(rnd, "spawn_positions", {}))
            # Freeze-end snapshots cover quiet areas without combat events.
            for (_, (cx, cy)), count in getattr(rnd, "freeze_positions", {}).items():
                occupancy[cx, cy] += count
        for event in rnd.events:
            for point in (event.position, event.target_position):
                if point is not None:
                    occupancy[cell_at(point, FINE)] += 1
            if event.kind == "player-completed-plantBomb" and event.position is not None:
                plants[cell_at(event.position, COARSE)] += 1
    totals[3] += 1


def aggregate_series(job):
    path, validity, names = job
    totals = defaultdict(new_totals)
    session = None
    number = 0

    def finish():
        if validity.get(number, False) and session.state.get("valid") is True:
            for game in session.games.values():
                if game.finished and game.name.casefold() in names:
                    add_game(game, totals[game.name.casefold()])

    for envelope in json_lines(path):
        timestamp = None
        for event in envelope["events"]:
            if event["type"] == "grid-started-feed" or session is None:
                if session is not None:
                    finish()
                session = GeometrySession()
                number += 1
            if validity.get(number, False):
                if timestamp is None:
                    parsed = datetime.fromisoformat(envelope["occurredAt"])
                    timestamp = (parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)).timestamp()
                session.apply(event, timestamp, {}, lambda gid: {})
    if session is not None:
        finish()
    return dict(totals)


def new_totals():
    return [Counter(), Counter(), Counter(), 0]


def projection_for(name, cells):
    if name in PROJECTIONS:
        return PROJECTIONS[name]
    xs, ys = zip(*cells)
    x0, x1 = min(xs) * FINE, (max(xs) + 1) * FINE
    y0, y1 = min(ys) * FINE, (max(ys) + 1) * FINE
    xm, ym = .94 / (y1 - y0), -.94 / (x1 - x0)
    return xm, ym, .03 - y0 * xm, .97 - x0 * ym


def build_map(name, totals, min_visits=3):
    occupancy, plants, spawns, game_count = totals
    if name in PROJECTIONS:
        # Keep the canonical viewport from collapsing out-of-bounds boundary edges.
        params = PROJECTIONS[name]
        occupancy = {
            (x, y): count for (x, y), count in occupancy.items()
            if all(0 <= coordinate <= 1 for coordinate in
                   project(cell_center(x, y, FINE), params))
        }
    floor = close_gaps(largest_component(occupancy, min_visits))
    if not floor:
        raise ValueError(f"{name}: no connected occupancy met the visit threshold")
    params = projection_for(name, floor)
    polygons = []
    for loop in trace_boundaries(floor):
        for candidate in (simplify_loop(loop), loop):
            points = [normalized(project((x * FINE, y * FINE), params)) for x, y in candidate]
            if is_simple_loop(points):
                polygons.append(points)
                break

    coarse_floor = {(x // 2, y // 2) for x, y in floor}
    sites = label_sites(name, {p: n for p, n in plants.items() if p in coarse_floor}, params)
    spawn_boxes = {}
    for side in ("attacker", "defender"):
        counts = {cell: n for (team_side, cell), n in spawns.items()
                  if str(team_side).casefold() == side
                  and all(0 <= coord <= 1 for coord in
                          project(cell_center(*cell, COARSE), params))}
        if counts:
            peak = max(counts, key=lambda cell: (counts[cell], cell))
            nearby = {cell: n for cell, n in counts.items() if math.dist(peak, cell) <= 2}
            cells = sorted(nearby, key=lambda cell: (-nearby[cell], cell))[:8]
            spawn_boxes[side] = {
                "polygon": region_box(cells, params),
                "center": normalized(project(weighted_center(cells, counts), params)),
            }

    labels = [{"text": text, "position": (u, v)} for text, u, v in CALLOUTS.get(name, ())]
    labels.extend({"text": f"{label} Site", "position": site["center"]} for label, site in sites.items())
    labels.extend({"text": f"{side.title()} Spawn", "position": spawn["center"]}
                  for side, spawn in spawn_boxes.items())
    return {"polygons": polygons, "site_boxes": sites, "spawn_boxes": spawn_boxes,
            "labels": labels, "game_count": game_count,
            "projection": dict(zip(("x_mul", "y_mul", "x_add", "y_add"), params)),
            "cell_size": COARSE, "occupancy_cell_size": FINE}


def generate_maps(root, names):
    sessions = defaultdict(dict)
    candidates = set()
    for row in rows(root / "meta/games.csv"):
        if row["title"] != "val":
            continue
        sid, number = row["series_id"], int(row["session"])
        valid = row["session_valid"] == "True"
        sessions[sid][number] = sessions[sid].get(number, True) and valid
        if valid and row["finished"] == "True" and row["map"].casefold() in names:
            candidates.add(sid)
    jobs = [(root / row["file"], sessions[row["series_id"]], names)
            for row in rows(root / "val/series.csv") if row["series_id"] in candidates]
    totals = {name: new_totals() for name in names}
    with ProcessPoolExecutor(max_workers=min(6, os.process_cpu_count() or 1)) as pool:
        for partial in pool.map(aggregate_series, jobs, chunksize=2):
            for name, values in partial.items():
                aggregate = totals[name]
                for index in range(3):
                    aggregate[index].update(values[index])
                aggregate[3] += values[3]
    return {name: build_map(name, totals[name]) for name in sorted(names)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--maps", required=True, help="Comma-separated map names")
    parser.add_argument("--out", required=True)
    args = parser.parse_args()
    names = {name.strip().casefold() for name in args.maps.split(",") if name.strip()}
    if not names:
        parser.error("--maps must contain at least one map")
    try:
        output = output_path(args.out)
        maps = generate_maps(data_directory(), names)
    except ValueError as error:
        parser.error(str(error))
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(maps, separators=(",", ":"), allow_nan=False) + "\n",
                      encoding="utf-8")
    print(output)


if __name__ == "__main__":
    main()
