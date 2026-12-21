# Changes

## Unreleased

- Comments and docstrings rewritten in a simpler, shared style. No change to
  how the tool works or to its results.

## 2.0.0 (2026-12-19)

The plugin now finds each pockmark's outline itself, so different people get the
same outline for the same pit.

- Draw a rough polygon around each pockmark instead of a careful outline. The plugin
  takes away the tilt of the seafloor, finds the deepest spot, fills the pit with
  water until it would spill out, and draws a smooth outline along the water line.
- The same pit gives the same outline however the rough polygon is drawn (checked in
  `tests/test_outline.py`).
- New columns: `stop`, `spill_x`, `spill_y`, `spill_depth_m`, `fill_depth_m`,
  `same_pit_as`.
- New flags: `outside_rough_polygon`, `small_for_rough_polygon`, `same_pit`, `open`,
  `no_pit`, `no_outline`, `nodata_at_edge`.
- A fourth output layer: the spill point of each pockmark.
- New settings: neighbor pit depth, and how far below the spill level the outline is
  drawn. The old settings (bottom search zone, seafloor strip width) are fixed at
  their former defaults.
- Removed: measuring hand-drawn outlines. The examples now hold rough polygons
  (`examples/example_rough_polygons.gpkg`) instead of outlines.

## 1.0.1 (2026-11-20)

- QGIS 4 can now install the plugin. The plugin info said it only worked up to
  QGIS 3.99, so QGIS 4 refused it. The tool itself is unchanged.

## 1.0.0 (2026-11-20)

First public release.

- For every pockmark outline: the center, the deepest point near the center,
  depth and volume below the rim, shape, direction, slopes, the nearest other
  pockmark, and whether it sits inside another one.
- Results as three new QGIS layers: outlines with all numbers, centers, bottoms.
- Flags for outlines worth checking (too few grid cells, missing data, an outline
  that crosses itself, and more).
- Refuses grids that look like pictures, such as a hillshade.
- Checks on made-up pits with known answers (`tests/test_pmcore.py`).
