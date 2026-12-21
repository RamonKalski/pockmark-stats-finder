"""
outline.py

Finds a pockmark's outline from a rough polygon drawn around it. Part of
Pockmark Stats Finder. Needs only NumPy, so it runs inside QGIS with nothing
extra to install.

The rough polygon only says where the pockmark is. The outline comes from
the seafloor itself, in four steps:
  1. take away the tilt of the seafloor around the pit (a tilted flat
     surface fitted to a strip of seafloor just outside it)
  2. find the deepest spot inside the rough polygon
  3. fill the pit with "water" from that spot, rising slowly, until the
     water would spill out; the spill level gives the outline
  4. draw the outline along that level between the grid cells (not along
     the cell edges), so it is smooth instead of blocky

Steps 1 to 3 are repeated with the strip moved to just outside the outline
found, so the result depends on the seafloor, not on how the rough polygon
was drawn.

Main function:
    results, noise = find_all(grid, roughs)

Output columns added to the results table (units in brackets):
    stop             why the filling stopped: "neighbor" (would run into another
                     pit), "edge" (reached the edge of the searched area) or
                     "closed" (walled in by cells with no data)
    spill_x, spill_y where the water would spill out, in the grid's map projection [m]
    spill_depth_m    water depth at the spill point, positive down [m]
    fill_depth_m     water depth at the deepest spot when the pit is full to the
                     outline, with the seafloor tilt taken away [m]
    same_pit_as      pockmark_id of an earlier rough polygon that found the same pit

Other values in each result (not written to the table):
    ring             x, y points of the outline [m]
    deepest_x, deepest_y   deepest spot inside the rough polygon [m]
    spill_level      spill level above the tilted seafloor [m]
    outline_level    level the outline is drawn at, a little below spill_level [m]
    roughness_m      grid cell-to-cell noise used [m]
    flags            list of things worth checking

Ramon Kalski, 2026. MIT License (see LICENSE-MIT).
"""

import heapq
import math

import numpy as np

try:
    from .pmcore import inside_ring, distance_to_cells, robust_plane, close_ring, signed_area
except ImportError:                                    # run outside QGIS, e.g. by the tests
    from pmcore import inside_ring, distance_to_cells, robust_plane, close_ring, signed_area

# the columns the outline finder adds to the results table, in order
COLUMNS = [
    ("stop", "text"), ("spill_x", "float"), ("spill_y", "float"), ("spill_depth_m", "float"),
    ("fill_depth_m", "float"), ("same_pit_as", "int"),
]

SETTINGS = {
    "smooth_cells": 0.0,       # light smoothing of the grid before filling (Gaussian width, in cells; 0 = none)
    "edge_bumps": 2.0,         # the outline sits this many times the seafloor roughness below the spill level
    "neighbor_depth_m": 0.05,  # once full, a pit spills into a neighbor that is at least this much deeper
    "ring_width": 0.6,         # width of the seafloor strip used for the tilt (share of the pit's radius)
    "min_ring_cells": 6,       # ... but at least this many cells
    "search_margin": 1.0,      # area searched around the rough polygon (share of its radius)
    "repeats": 10,             # at most this many times the tilt is fitted again just outside the outline found
    "round_passes": 1,         # passes that round off the corners of the outline (0 = none)
    "noise_m": None,           # the grid's cell-to-cell noise (None = measure it)
    "max_search_cells": 400,   # the searched area grows (doubling) when the pit reaches its edge, up to this
}


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------

def smooth(z, sigma):
    """Smooths the grid lightly (Gaussian).

    Empty cells stay empty and do not pull their neighbors.
    """
    if sigma <= 0:
        return z.copy()
    half = int(math.ceil(3 * sigma))
    k = np.exp(-0.5 * (np.arange(-half, half + 1) / sigma) ** 2)
    k /= k.sum()
    ok = np.isfinite(z)
    num, den = np.where(ok, z, 0.0), ok.astype(float)
    for axis in (0, 1):
        num = np.apply_along_axis(np.convolve, axis, num, k, mode="same")
        den = np.apply_along_axis(np.convolve, axis, den, k, mode="same")
    out = np.where(den > 1e-6, num / np.maximum(den, 1e-12), np.nan)
    out[~ok] = np.nan
    return out


def fill_holes(mask):
    """Fills gaps enclosed by the mask (cells it surrounds on all sides)."""
    outside = np.zeros_like(mask)
    outside[0, :], outside[-1, :], outside[:, 0], outside[:, -1] = ~mask[0, :], ~mask[-1, :], ~mask[:, 0], ~mask[:, -1]
    while True:                                     # grow the outside through cells not in the mask
        grown = outside.copy()
        grown[1:, :] |= outside[:-1, :]
        grown[:-1, :] |= outside[1:, :]
        grown[:, 1:] |= outside[:, :-1]
        grown[:, :-1] |= outside[:, 1:]
        grown &= ~mask
        if (grown == outside).all():
            return ~outside
        outside = grown


# ---------------------------------------------------------------------------
# Filling the pit
# ---------------------------------------------------------------------------

def fill_to_spill(f, seed, neighbor_depth, own):
    """Fills the pit with water from the seed cell.

    The lowest cell next to the water is always flooded first (like real
    water rising). The water level
    is the highest cell flooded so far. The pit is full when the next cell
    is lower than the water level by more than neighbor_depth and runs
    down to a bottom outside the rough polygon (own), so the water would
    pour into a neighbor pit, or when the water reaches the edge of the
    searched area (it would run away downslope). A second dip whose bottom
    is inside the rough polygon is part of the same pockmark: the water
    runs into it, fills it, and keeps rising.
    Cells that cannot be flooded (no data) are +inf.

    Returns the water level at which each cell was flooded (+inf if never),
    the spill level, the spill cell (where the water gets out) and why it
    stopped ("edge", "neighbor", or "closed" when walled in by empty cells).
    """
    nr, nc = f.shape
    seen = np.zeros(f.shape, bool)
    joined = np.full(f.shape, np.inf)              # water level when each cell was flooded
    heap = [(f[seed], seed)]
    seen[seed] = True
    level, spill, reason = -np.inf, seed, "closed"
    while heap:
        v, (r, c) = heapq.heappop(heap)
        if v > level:
            level, spill = v, (r, c)                # the water rises to this cell
        elif v < level - neighbor_depth and not own[_bottom(f, r, c)]:
            reason = "neighbor"                     # running down into a neighbor pit
            break
        joined[r, c] = level
        if r in (0, nr - 1) or c in (0, nc - 1):
            reason = "edge"                         # reached the edge of the searched area
            break
        for rr, cc in ((r - 1, c), (r + 1, c), (r, c - 1), (r, c + 1)):
            if not seen[rr, cc] and np.isfinite(f[rr, cc]):
                seen[rr, cc] = True
                heapq.heappush(heap, (f[rr, cc], (rr, cc)))
    return joined, level, spill, reason


def cell_noise(z, use):
    """Measures the grid's typical cell-to-cell noise in the cells `use`.

    This is how much each cell differs from the average of its four
    neighbors (real slopes and bumps, which change smoothly, mostly cancel
    out). For random noise of size s this difference has size 1.118 s, so it
    is divided by 1.118.
    """
    p = np.pad(z, 1, constant_values=np.nan)
    d = z - (p[:-2, 1:-1] + p[2:, 1:-1] + p[1:-1, :-2] + p[1:-1, 2:]) / 4
    d = d[use & np.isfinite(d)]
    if d.size < 10:
        return 0.0
    return 1.4826 * float(np.median(np.abs(d - np.median(d)))) / 1.118


def deepest_pit(f, own, neighbor_depth, tries=20):
    """Finds the deepest spot inside the rough polygon that actually holds water.

    A rough polygon can take in the sloping wall of a deeper neighbor; water
    poured there just runs out to the neighbor. Such spots are skipped, with
    the cells that drain the same way, and the next deepest spot is tried.
    Returns the spot and its fill (see fill_to_spill).
    """
    left = own & np.isfinite(f)
    first = None
    for _ in range(tries):
        if not left.any():
            break
        seed = np.unravel_index(np.argmin(np.where(left, f, np.inf)), f.shape)
        joined, level, spill, stop = fill_to_spill(f, seed, neighbor_depth, own)
        first = first or (seed, joined, level, spill, stop)
        if not (stop == "neighbor" and level - f[seed] < neighbor_depth):
            return seed, joined, level, spill, stop
        left &= ~np.isfinite(joined)                  # this spot and the cells draining with it
    return first


def _bottom(f, r, c):
    """Returns the bottom that cell (r, c) drains to.

    Follows the seafloor downhill, always to the lowest of the four
    neighbors, until no neighbor is lower.
    """
    nr, nc = f.shape
    while True:
        best, nxt = f[r, c], None
        for rr, cc in ((r - 1, c), (r + 1, c), (r, c - 1), (r, c + 1)):
            if 0 <= rr < nr and 0 <= cc < nc and f[rr, cc] < best:
                best, nxt = f[rr, cc], (rr, cc)
        if nxt is None:
            return r, c
        r, c = nxt


def connected(mask, seed):
    """Returns the part of mask joined to the seed cell (side by side, not corner to corner)."""
    out = np.zeros_like(mask)
    if not mask[seed]:
        return out
    todo = [seed]
    out[seed] = True
    nr, nc = mask.shape
    while todo:
        r, c = todo.pop()
        for rr, cc in ((r - 1, c), (r + 1, c), (r, c - 1), (r, c + 1)):
            if 0 <= rr < nr and 0 <= cc < nc and mask[rr, cc] and not out[rr, cc]:
                out[rr, cc] = True
                todo.append((rr, cc))
    return out


# ---------------------------------------------------------------------------
# The smooth outline: where the de-tilted seafloor crosses the spill level
# ---------------------------------------------------------------------------

def contour_ring(f, wet, level, seed):
    """Draws the outline of the wet cells.

    The outline is placed where the seafloor crosses the spill level between
    cell centers (read off a straight line between two
    neighboring cells), so it is not stair-stepped along the cell edges.
    Where the water spills out, the outline closes across the gap with a
    straight line. Returns row, column points of one closed ring.
    """
    # inside cells just below the level, outside cells just above it, so the
    # line follows exactly the wet area
    eps = 1e-6
    g = np.where(np.isfinite(f), f, level + 1.0)
    g = np.where(wet, np.minimum(g, level - eps), np.maximum(g, level + eps))
    g = np.pad(g, 1, constant_values=level + 1.0)
    inside = g < level

    nr, nc = g.shape

    def point(edge):
        """Finds where the outline crosses between two neighboring cells.

        One cell is wet (w) and one dry (d). First guess: a straight line from the
        wet cell's height to the dry cell's height. Where the seafloor
        flattens out sharply at the rim, that guess lands too far out, so
        the wall is also followed straight on from the next wet cell further
        in, and the nearer of the two crossings is used.
        """
        kind, i, j = edge
        di, dj = (0, 1) if kind == "h" else (1, 0)
        (wi, wj), (ki, kj) = ((i, j), (i + di, j + dj)) if inside[i, j] else ((i + di, j + dj), (i, j))
        w, d = g[wi, wj], g[ki, kj]
        t = (level - w) / (d - w)                    # share of the way from the wet cell to the dry cell
        bi, bj = 2 * wi - ki, 2 * wj - kj            # the next cell further in
        if 0 <= bi < nr and 0 <= bj < nc and inside[bi, bj] and g[bi, bj] < w:
            t = min(t, (level - w) / (w - g[bi, bj]))  # follow the wall on
        r, c = wi + t * (ki - wi), wj + t * (kj - wj)
        return (r, c)

    # each square of four neighboring cells adds one or two short lines
    links = {}
    sq = inside[:-1, :-1].astype(int) + inside[:-1, 1:] + inside[1:, 1:] + inside[1:, :-1]
    for i, j in zip(*np.nonzero((sq > 0) & (sq < 4))):
        top, right, bottom, left = ("h", i, j), ("v", i, j + 1), ("h", i + 1, j), ("v", i, j)
        a, b, c, d = inside[i, j], inside[i, j + 1], inside[i + 1, j + 1], inside[i + 1, j]
        cross = [e for e, (p, q) in ((top, (a, b)), (right, (b, c)), (bottom, (d, c)), (left, (a, d))) if p != q]
        if len(cross) == 2:
            pairs = [cross]
        else:                                       # two opposite corners wet: decide by the middle value
            mid_in = (g[i, j] + g[i, j + 1] + g[i + 1, j + 1] + g[i + 1, j]) / 4 < level
            if a == mid_in:                         # a and c joined through the middle
                pairs = [(top, right), (bottom, left)]
            else:
                pairs = [(top, left), (right, bottom)]
        for e1, e2 in pairs:
            links.setdefault(e1, []).append(e2)
            links.setdefault(e2, []).append(e1)

    # join the short lines into closed rings
    rings, used = [], set()
    for start in links:
        if start in used:
            continue
        ring, prev, cur = [start], None, start
        used.add(start)
        while True:
            nxt = [e for e in links[cur] if e != prev]
            if not nxt or nxt[0] == start:
                break
            prev, cur = cur, nxt[0]
            if cur in used:
                break
            used.add(cur)
            ring.append(cur)
        if len(ring) >= 3:
            rings.append(np.array([point(e) for e in ring + ring[:1]]) - 1.0)   # back to unpadded rows, columns
    if not rings:
        return None
    # the ring around the deepest spot (the largest, if more than one)
    sr, sc = seed
    around = [r for r in rings if inside_ring(np.array([sc]), np.array([sr]), r[:, ::-1])[0]]
    return max(around or rings, key=lambda r: abs(signed_area(r[:, ::-1])))


def round_corners(p, passes):
    """Rounds off corners by cutting each one (Chaikin's method).

    Each pass doubles the number of points and keeps the outline closed.
    """
    q = p[:-1]
    for _ in range(passes):
        n = np.roll(q, -1, axis=0)
        q = np.column_stack([0.75 * q + 0.25 * n, 0.25 * q + 0.75 * n]).reshape(-1, 2)
    return np.vstack([q, q[:1]])


# ---------------------------------------------------------------------------
# One pockmark
# ---------------------------------------------------------------------------

def _fill(grid, z, r0, c0, rough, S):
    """Finds the tilt, deepest spot and fill inside one searched area.

    The area is a block of the grid starting at row r0, column c0. This is
    repeated with the seafloor strip moved out to just outside the outline
    found. Returns a short note instead if it cannot be done.
    """
    yy, xx = np.mgrid[0:z.shape[0], 0:z.shape[1]]
    X, Y = grid.to_xy(yy + r0, xx + c0)
    valid = np.isfinite(z)
    in_rough = inside_ring(X, Y, rough) & valid
    if not in_rough.any():
        return "no_data"
    zs = smooth(z, S["smooth_cells"])
    region = in_rough
    for k in range(S["repeats"] + 1):
        # strip width: a share of the pit's own size (at first, the rough polygon's)
        width = max(S["min_ring_cells"], S["ring_width"] * math.sqrt(region.sum() / math.pi))
        use = _strip(region, width) & valid
        coef = robust_plane(zs, use)
        if coef is None:
            return "no_plane"
        f = zs - (coef[0] + coef[1] * xx + coef[2] * yy)
        f = np.where(np.isfinite(f), f, np.inf)
        seed, joined, level, spill, stop = deepest_pit(f, in_rough, S["neighbor_depth_m"])
        # the outline is drawn a little below the spill level, by twice the
        # grid's cell-to-cell noise, so small random bumps in the flat
        # seafloor around the pit are not counted in. The noise is measured
        # once for the whole grid (find_all), so it does not depend on how
        # the rough polygon was drawn; if not given, it is measured here.
        rough_m = S["noise_m"] if S.get("noise_m") is not None else cell_noise(zs, use)
        cut = level - max(S["edge_bumps"] * rough_m, 1e-3)
        wet = fill_holes(connected((joined < level) & (f < cut), seed))
        if k > 0 and (wet == region).all():
            break                                     # the outline no longer changes
        region = wet if wet.any() else in_rough
    return f, in_rough, seed, joined, level, spill, stop, cut, rough_m, wet, X, Y


def _strip(region, width):
    """Returns cells more than 1 and at most `width` cells away from the region.

    This is the seafloor strip just outside it. Only the box around the
    region is searched, to save time.
    """
    out = np.zeros(region.shape, bool)
    rows, cols = np.nonzero(region)
    if not rows.size:
        return out
    w = int(math.ceil(width)) + 1
    a, b = max(rows.min() - w, 0), min(rows.max() + w + 1, region.shape[0])
    c, d = max(cols.min() - w, 0), min(cols.max() + w + 1, region.shape[1])
    dist = distance_to_cells(region[a:b, c:d])
    out[a:b, c:d] = (dist > 1) & (dist <= width)
    return out


def find_outline(grid, rough, settings=None):
    """Finds the outline of the pockmark inside one rough polygon.

    rough: closed ring of x, y points. The seafloor strip used for the tilt
    does not use the other rough polygons, so the outline does not depend on
    how they were drawn; the tilt fit itself leaves out bumps and other pits.
    Returns a dict: ring (x, y points of the outline, or None), deepest_x,
    deepest_y, spill_x, spill_y, spill_level (height above the tilted
    seafloor), fill_depth_m (spill level minus the deepest spot), stop
    (closed / edge / neighbor) and flags.
    """
    S = dict(SETTINGS, **(settings or {}))
    out, flags = {"ring": None}, []
    rough = close_ring(rough)
    cell = grid.cell
    r_rough = math.sqrt(abs(signed_area(rough)) / math.pi) / cell          # rough polygon's radius, in cells
    ring_w = max(S["min_ring_cells"], S["ring_width"] * r_rough)
    pad = int(math.ceil(S["search_margin"] * r_rough + 2 * ring_w)) + 3

    # fill inside a searched area around the rough polygon; if the pit found
    # reaches the area's edge, search twice as far (up to max_search_cells
    # across), so the result does not depend on how large the rough polygon was drawn
    rr, cc = grid.to_rc(rough[:, 0], rough[:, 1])
    while True:
        z, r0, c0 = grid.window(rr.min() - pad, rr.max() + pad + 1, cc.min() - pad, cc.max() + pad + 1)
        if z.size == 0:
            return dict(out, flags=["outside_grid"])
        got = _fill(grid, z, r0, c0, rough, S)
        if isinstance(got, str):
            return dict(out, flags=[got])
        f, in_rough, seed, joined, level, spill, stop, cut, rough_m, wet, X, Y = got
        on_edge = wet[0, :].any() or wet[-1, :].any() or wet[:, 0].any() or wet[:, -1].any()
        if not on_edge or max(z.shape) >= S["max_search_cells"]:
            break
        pad *= 2

    # where it was found, and how deep it fills
    dx, dy = grid.to_xy(seed[0] + r0, seed[1] + c0)
    sx, sy = grid.to_xy(spill[0] + r0, spill[1] + c0)
    out["spill_depth_m"] = float(-z[spill]) if np.isfinite(z[spill]) else None
    out.update({"deepest_x": float(dx), "deepest_y": float(dy), "spill_x": float(sx), "spill_y": float(sy),
                "spill_level": float(level), "outline_level": float(cut), "roughness_m": rough_m,
                "fill_depth_m": float(cut - f[seed]), "stop": stop})
    if not wet.any():
        return dict(out, flags=["no_pit"])            # the deepest spot is not a dip: water runs straight off

    # the smooth outline
    ring = contour_ring(f, wet, cut, seed)
    if ring is None:
        return dict(out, flags=["no_outline"])
    rx, ry = grid.to_xy(ring[:, 0] + r0, ring[:, 1] + c0)
    p = np.column_stack([rx, ry])
    if S["round_passes"] > 0:
        p = round_corners(p, S["round_passes"])
    out["ring"] = p

    # notes worth checking
    if on_edge:
        flags.append("open")                          # reaches the edge of the widest searched area: no rim found
    if (wet & ~inside_ring(X, Y, rough)).sum() > 0.1 * wet.sum():
        flags.append("outside_rough_polygon")         # over a tenth of the outline lies past the rough polygon
    if wet.sum() < 0.1 * in_rough.sum():
        flags.append("small_for_rough_polygon")       # much smaller than what was drawn: check it
    if (np.isinf(f) & _touches(wet)).any():
        flags.append("nodata_at_edge")
    out["flags"] = flags
    return out


def _touches(mask):
    """Returns cells next to the mask (4 neighbors), not in it."""
    t = np.zeros_like(mask)
    t[1:, :] |= mask[:-1, :]
    t[:-1, :] |= mask[1:, :]
    t[:, 1:] |= mask[:, :-1]
    t[:, :-1] |= mask[:, 1:]
    return t & ~mask


# ---------------------------------------------------------------------------
# All pockmarks
# ---------------------------------------------------------------------------

def grid_noise(grid, blocks=60, size=64, seed=0):
    """Measures the grid's typical cell-to-cell noise.

    Uses up to `blocks` square pieces spread over the whole grid (the same
    every run).
    """
    rng = np.random.default_rng(seed)
    found = []
    for _ in range(blocks * 3):
        if len(found) >= blocks:
            break
        r = int(rng.integers(0, max(grid.nrows - size, 1)))
        c = int(rng.integers(0, max(grid.ncols - size, 1)))
        z, _, _ = grid.window(r, r + size, c, c + size)
        ok = np.isfinite(z)
        if ok.sum() > 0.5 * z.size:
            found.append(cell_noise(z, ok))
    return float(np.median(found)) if found else 0.0


def find_all(grid, roughs, settings=None, progress=None, cancelled=None):
    """Finds the outlines for every rough polygon.

    roughs: a list of closed rings of x, y points (None for an empty one).
    progress(share_done) and cancelled() are optional.
    Returns one result per rough polygon (see find_outline) and the grid noise used.
    """
    S = dict(SETTINGS, **(settings or {}))
    if S.get("noise_m") is None:
        S["noise_m"] = grid_noise(grid)
    results = []
    for k, rough in enumerate(roughs):
        if cancelled and cancelled():
            break
        if rough is None or len(rough) < 3:
            results.append({"ring": None, "flags": ["no_shape"]})
        else:
            results.append(find_outline(grid, rough, S))
        if progress:
            progress((k + 1) / len(roughs))
    # two rough polygons drawn around the same pit: each one's deepest spot
    # lies inside the other's outline
    box = [None if r.get("ring") is None else (r["ring"][:, 0].min(), r["ring"][:, 1].min(),
                                                 r["ring"][:, 0].max(), r["ring"][:, 1].max()) for r in results]
    for k, res in enumerate(results):
        if res.get("ring") is None:
            continue
        x, y = res["deepest_x"], res["deepest_y"]
        for j in range(k):
            other = results[j]
            if box[j] is None or "same_pit" in other["flags"] or not (
                    box[j][0] <= x <= box[j][2] and box[j][1] <= y <= box[j][3]):
                continue
            a, b = close_ring(res["ring"]), close_ring(other["ring"])
            if (inside_ring(np.array([res["deepest_x"]]), np.array([res["deepest_y"]]), b)[0] and
                    inside_ring(np.array([other["deepest_x"]]), np.array([other["deepest_y"]]), a)[0]):
                res["same_pit_as_index"] = j
                res["flags"] = res["flags"] + ["same_pit"]
                break
    return results, S["noise_m"]
