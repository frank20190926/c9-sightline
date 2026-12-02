from collections import Counter
import math
import unittest

from pipeline.map_geometry import (
    PROJECTIONS, build_map, close_gaps, is_simple_loop, label_sites, largest_component,
    normalized, project, project_aim_deg, project_cell_center, signed_area, simplify_loop,
    trace_boundaries,
)


class MapGeometryTests(unittest.TestCase):
    def test_rejects_distant_cluster_and_low_visit_noise(self):
        main = {(x, y) for x in range(6) for y in range(4)}
        counts = Counter(dict.fromkeys(main, 4))
        counts.update({(-204, 0): 20, (-203, 0): 10, (6, 0): 1, (6, 4): 8})
        self.assertEqual(largest_component(counts, 3), main)

    def test_closing_preserves_major_wall_hole(self):
        filled = {(x, y) for x in range(12) for y in range(10)}
        wall = {(x, y) for x in range(5, 8) for y in range(4, 7)}
        floor = filled - wall - {(2, 2)}
        self.assertEqual(close_gaps(floor), filled - wall)

    def test_polygons_keep_ring_and_hole_in_bounds(self):
        floor = {(x, y) for x in range(10) for y in range(10)}
        floor -= {(x, y) for x in range(3, 7) for y in range(3, 7)}
        loops = trace_boundaries(floor)
        self.assertEqual([signed_area(loop) for loop in loops], [100, -16])
        for loop in loops:
            simplified = simplify_loop(loop)
            self.assertEqual(len(simplified), 5)
            self.assertTrue(is_simple_loop(simplified))
        result = build_map("synthetic", [Counter(dict.fromkeys(floor, 4)), {}, {}, 1])
        self.assertEqual(len(result["polygons"]), 2)
        for loop in result["polygons"]:
            self.assertTrue(is_simple_loop(loop))
            self.assertTrue(all(0 <= c <= 1 for point in loop for c in point))

    def test_diagonal_pinches_yield_simple_rings(self):
        floor = {(x, y) for x in range(4) for y in range(4)} - {(1, 1), (0, 0)}
        loops = trace_boundaries(floor)
        self.assertEqual(sum(map(signed_area, loops)), len(floor))
        self.assertTrue(all(map(is_simple_loop, loops)))

    def test_haven_cell_and_world_aim(self):
        u, v = project_cell_center("Haven", 2, -17)
        self.assertAlmostEqual(u, .4747)
        self.assertAlmostEqual(v, .548978)
        angle = math.radians(project_aim_deg("haven", 0))
        self.assertAlmostEqual(math.cos(angle), 0)
        self.assertAlmostEqual(math.sin(angle), -1)
        for name, params in PROJECTIONS.items():
            for bearing in (0, 27, 90, 180, 270, 358.9):
                r = math.radians(bearing)
                start = project((0, 0), params)
                end = project((math.cos(r), math.sin(r)), params)
                du, dv = (b - a for a, b in zip(start, end))
                expected = math.degrees(math.atan2(dv, du)) % 360
                actual = project_aim_deg(name, bearing)
                self.assertAlmostEqual((actual - expected + 180) % 360 - 180, 0)

    def test_site_labels_follow_map_specific_order(self):
        fixtures = {
            "haven": ((8, -18), (0, -18), (-8, -18)),
            "lotus": ((10, 10), (10, 0), (10, -10)),
            "pearl": ((10, 10), (10, -6)),
        }
        for name, centers in fixtures.items():
            counts = Counter({cell: 100 for cell in centers})
            counts.update({(x, y + 1): 20 for x, y in centers})
            params = PROJECTIONS[name]
            sites = label_sites(name, counts, params)
            self.assertEqual(list(sites), list("ABC"[:len(centers)]))
            self.assertEqual(sites, label_sites(name, dict(reversed(list(counts.items()))), params))
            for (x, y), site in zip(centers, sites.values()):
                expected = normalized(project(((x + .5) * 500, (y + 2/3) * 500), params))
                self.assertEqual(site["center"], expected)
                self.assertTrue(is_simple_loop(site["polygon"]))

    def test_spawn_centers_come_from_dense_buy_phase_cells(self):
        floor = Counter({(x, y): 5 for x in range(4) for y in range(-36, -32)})
        spawns = Counter({
            ("attacker", (2, -4)): 50,
            ("attacker", (3, -4)): 20,
            ("attacker", (-10, -20)): 2,
            ("defender", (4, -25)): 40,
        })
        result = build_map("haven", [floor, {}, spawns, 1])
        self.assertEqual(set(result["spawn_boxes"]), {"attacker", "defender"})
        self.assertEqual(result["spawn_boxes"]["defender"]["center"],
                         normalized(project_cell_center("haven", 4, -25)))
        for spawn in result["spawn_boxes"].values():
            self.assertTrue(is_simple_loop(spawn["polygon"]))
