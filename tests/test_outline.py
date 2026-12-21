"""
test_outline.py

Checks the outline finder on made-up pits whose true outline is known.
Needs only NumPy (no QGIS).

Usage (from the repository folder):
    python tests/test_outline.py
    python -m pytest tests

Ramon Kalski, 2026. MIT License (see LICENSE).
"""

import math
import os
import sys

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "pockmark_stats_finder"))
import pmcore
import outline

CELL = 1.0                    # grid cell size, meters
X0, Y_TOP = 560000.0, 4156000.0
N = 160


# ---------------------------------------------------------------------------
# Make a test seafloor: a sloping plane with bowl-shaped pits
# ---------------------------------------------------------------------------

def make_seafloor(pits, slope_deg=2.0, noise_m=0.0, seed=1):
    """Makes a sloping seafloor with bowl-shaped pits.

    pits: list of (x offset, y offset, radius, depth) from the middle of
    the grid. Returns the grid and the middle point.
    """
    rows, cols = np.mgrid[0:N, 0:N]
    x = X0 + (cols + 0.5) * CELL
    y = Y_TOP - (rows + 0.5) * CELL
    xc, yc = x.mean(), y.mean()
    tilt = math.tan(math.radians(slope_deg))
    z = -150 - tilt * ((x - xc) * math.sin(math.radians(135)) + (y - yc) * math.cos(math.radians(135)))
    for dx, dy, radius, depth in pits:
        q = np.hypot(x - xc - dx, y - yc - dy) / radius
        z = z + np.where(q < 1, -depth * (1 - q ** 2), 0.0)
    if noise_m:
        z = z + np.random.default_rng(seed).normal(0, noise_m, z.shape)
    grid = pmcore.Grid(lambda r0, r1, c0, c1: z[r0:r1, c0:c1], N, N, X0, Y_TOP, CELL)
    return grid, (xc, yc)


def circle(xc, yc, r, n=24, stretch=1.0, turn_deg=0.0):
    """Makes a rough polygon: a circle (or an ellipse when stretch > 1)."""
    a = np.linspace(0, 2 * math.pi, n, endpoint=False)
    t = math.radians(turn_deg)
    u, v = r * stretch * np.cos(a), r * np.sin(a)
    return np.column_stack([xc + u * math.cos(t) - v * math.sin(t), yc + u * math.sin(t) + v * math.cos(t)])


def area_and_center(p):
    """Returns the area and center of an outline."""
    sh = pmcore.shape_stats(pmcore.close_ring(p))
    return sh["area_m2"], sh["center_x"], sh["center_y"]


# ---------------------------------------------------------------------------
# The checks
# ---------------------------------------------------------------------------

def test_finds_the_true_outline():
    grid, (xc, yc) = make_seafloor([(0, 0, 12, 1.0)])
    res = outline.find_outline(grid, circle(xc + 3, yc - 2, 18))
    area, cx, cy = area_and_center(res["ring"])
    assert abs(area - math.pi * 12 ** 2) <= 0.05 * math.pi * 12 ** 2       # within 5% of the true area
    assert math.hypot(cx - xc, cy - yc) <= 0.5                            # centered on the pit
    assert abs(res["fill_depth_m"] - 1.0) <= 0.05                         # fills 1 m deep
    assert math.hypot(res["deepest_x"] - xc, res["deepest_y"] - yc) <= CELL


def test_same_outline_whatever_the_rough_polygon():
    grid, (xc, yc) = make_seafloor([(0, 0, 12, 1.0)], noise_m=0.01)
    roughs = [circle(xc, yc, 14),                                         # snug circle
              circle(xc + 5, yc + 4, 24),                                 # big, off-center circle
              circle(xc - 2, yc, 16, stretch=1.6, turn_deg=40)]           # tilted ellipse
    found = [area_and_center(outline.find_outline(grid, r)["ring"]) for r in roughs]
    areas = [f[0] for f in found]
    assert (max(areas) - min(areas)) <= 0.01 * np.mean(areas)             # areas agree within 1%
    for a, cx, cy in found:
        assert math.hypot(cx - found[0][1], cy - found[0][2]) <= 0.2      # centers agree within 0.2 m


def test_same_outline_on_steep_slope():
    flat = outline.find_outline(*_one_pit(slope_deg=0.0))["ring"]
    steep = outline.find_outline(*_one_pit(slope_deg=11.0))["ring"]
    assert abs(area_and_center(flat)[0] - area_and_center(steep)[0]) <= 0.02 * area_and_center(flat)[0]


def _one_pit(slope_deg):
    """Makes one pit on a slope, and a rough polygon around it."""
    grid, (xc, yc) = make_seafloor([(0, 0, 12, 1.0)], slope_deg=slope_deg)
    return grid, circle(xc, yc, 18)


def test_outline_is_smooth_not_blocky():
    grid, (xc, yc) = make_seafloor([(0, 0, 12, 1.0)])
    p = outline.find_outline(grid, circle(xc, yc, 18))["ring"]
    per = float(np.hypot(*np.diff(p, axis=0).T).sum())
    # a stair-step outline along cell edges would be about 27% longer than the circle
    assert abs(per - 2 * math.pi * 12) <= 0.04 * 2 * math.pi * 12


def test_stops_where_it_spills_into_a_neighbor():
    # two overlapping pits; the deeper one is outside the rough polygon
    grid, (xc, yc) = make_seafloor([(0, 0, 10, 1.0), (17, 0, 10, 2.0)])
    res = outline.find_outline(grid, circle(xc, yc, 12))
    p = pmcore.close_ring(res["ring"])
    assert not pmcore.inside_ring(np.array([xc + 17]), np.array([yc]), p)[0]   # neighbor's bottom left out
    assert res["stop"] == "neighbor"
    assert pmcore.inside_ring(np.array([res["spill_x"]]), np.array([res["spill_y"]]),
                              pmcore.close_ring(circle(xc + 8.5, yc, 3)))[0]     # spills over the saddle between them


def test_two_dips_inside_one_rough_polygon_fill_together():
    # a pit with a second, shallower dip in it, both inside the rough polygon
    grid, (xc, yc) = make_seafloor([(0, 0, 14, 1.0), (6, 0, 4, 0.4)])
    res = outline.find_outline(grid, circle(xc, yc, 18))
    area = area_and_center(res["ring"])[0]
    assert abs(area - math.pi * 14 ** 2) <= 0.06 * math.pi * 14 ** 2


def test_flags_outline_past_the_rough_polygon():
    grid, (xc, yc) = make_seafloor([(0, 0, 12, 1.0)])
    res = outline.find_outline(grid, circle(xc, yc, 7))                   # drawn far too small
    assert "outside_rough_polygon" in res["flags"]
    assert abs(area_and_center(res["ring"])[0] - math.pi * 12 ** 2) <= 0.05 * math.pi * 12 ** 2   # still the whole pit


def test_noisy_seafloor_does_not_leak():
    # 2 cm random noise on the seafloor, as on a real 2 m grid
    grid, (xc, yc) = make_seafloor([(0, 0, 12, 1.0)], noise_m=0.02)
    results, noise = outline.find_all(grid, [circle(xc, yc, 16)])
    assert abs(noise - 0.02) <= 0.004                                     # the grid noise is measured right
    area = area_and_center(results[0]["ring"])[0]
    assert abs(area - math.pi * 12 ** 2) <= 0.08 * math.pi * 12 ** 2


def test_two_rough_polygons_on_one_pit_are_flagged():
    grid, (xc, yc) = make_seafloor([(0, 0, 12, 1.0), (40, 0, 8, 0.6)])
    results, _ = outline.find_all(grid, [circle(xc, yc, 15), circle(xc + 2, yc + 1, 18), circle(xc + 40, yc, 11)])
    assert "same_pit" in results[1]["flags"] and results[1]["same_pit_as_index"] == 0
    assert "same_pit" not in results[0]["flags"] and "same_pit" not in results[2]["flags"]


# ---------------------------------------------------------------------------
# Run all checks when the file is run directly
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    tests = [f for name, f in sorted(globals().items()) if name.startswith("test_")]
    for f in tests:
        f()
        print(f"ok   {f.__name__}")
    print(f"All {len(tests)} checks passed.")
