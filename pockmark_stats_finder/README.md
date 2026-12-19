# Pockmark Stats Finder: guide

Draw a rough polygon around each pockmark, pick your bathymetry grid and the rough
polygon layer, then click **Run**. The plugin finds each pockmark's outline itself and
adds four layers to the map:

| Layer | What it holds |
|---|---|
| **Pockmark outlines** | the outlines found, with all the measurements in the attribute table |
| **Pockmark centers** | the center of each outline, with the water depth there |
| **Pockmark bottoms** | the deepest point near each center, with its depth and how far it is below the rim |
| **Pockmark spill points** | where the water would spill out of each pit, with the depth there |

Your rough polygon layer is never changed. Nothing extra needs to be installed.

## Install (once)

1. In QGIS, go to **Plugins > Manage and Install Plugins > Install from ZIP**.
2. Pick `pockmark_stats_finder.zip` (no need to unzip it) and click **Install Plugin**.
3. A pit-shaped button appears on the toolbar. The tool is also under
   **Plugins > Pockmark Stats Finder** and in the **Processing Toolbox**.

To update, install the new zip the same way.

## Use

1. Load your bathymetry grid (`.asc` or `.tif`) in QGIS. The grid must be in meters, in
   a map projection such as UTM. Style it however helps you see the pockmarks.
2. Make a polygon layer (**Layer > Create Layer > New GeoPackage Layer**, geometry type
   Polygon). It can be in any projection; it is converted to match the grid.
3. Draw one rough polygon around each pockmark. It only needs to hold the pit's
   deepest spot, and a loose circle is fine. Keep other pits out of it: a second dip
   inside the same rough polygon is treated as part of the same pockmark. Save your
   edits (**Save Layer Edits**).
4. Click the toolbar button.
5. Under **Bathymetry grid**, pick the depth grid itself, not a hillshade made from it.
   (The tool stops with a message if the grid looks like a picture.)
   Under **Rough polygons around pockmarks**, pick your polygon layer. Tick **Selected
   features only** to do just the polygons you have selected.
6. Leave **Grid values are** on *Automatic*, unless the message in the log gets it
   wrong (it says whether it read the values as depths or as heights).
7. Click **Run**. About 1,000 pockmarks take 10 to 20 seconds. The log says how many
   outlines were found and how many are flagged for checking.

The new layers are temporary (a small chip icon next to their names). To keep one,
right-click it and choose **Make Permanent**. Or, before clicking Run, click the
**...** next to each result and choose **Save to File**.

Run the tool again whenever you add or change rough polygons. It makes fresh layers
each time.

**Tip:** to find the pockmarks worth checking, open the attribute table of
*Pockmark outlines* and sort by `flags`.

## How the outline is found

1. **Take away the tilt.** A tilted flat surface is fitted to a strip of seafloor
   around the pit. The strip is 0.6 of the pit's radius wide (at least 6 grid cells),
   and the 30% of cells that fit worst are ignored, so bumps and nearby pits don't
   throw it off.
2. **Find the deepest spot** inside the rough polygon. A spot that is only a small
   dent draining into a deeper one nearby is skipped.
3. **Fill until it spills.** Water rises from the deepest spot. The filling stops when
   the water would run down into another pit whose bottom is outside the rough
   polygon (`stop` = *neighbor*), or when it reaches the edge of the area searched
   (`stop` = *edge*). A second dip whose bottom is inside the rough polygon fills
   together with the first, as one pockmark.
4. **Repeat.** The tilt is fitted again to the seafloor just outside the water, and
   steps 2 and 3 are done again, until the outline stops changing (at most 10 times).
   This is what makes the outline depend on the seafloor, not on the rough polygon.
5. **Draw a smooth outline.** The outline is drawn at the water level, placed between
   grid cells according to their depths, so it is not blocky; its corners are then
   rounded once. The level is set a little below the spill level: twice the grid's
   typical cell-to-cell bump, measured once for the whole grid and given in the log
   (about 4 cm on a typical multibeam grid). Without this, noise on a flat seafloor
   lets the water leak away across it.

**Pockmarks inside a wider hollow.** Filling to the spill takes in everything that
drains into the pit. If a pockmark sits at the low point of a wider, shallow hollow,
the water fills the hollow too, and the outline is the hollow's. The flag
`outside_rough_polygon` points these out. Check them on the map.

## How depth is measured

The outline found is then measured:

1. **Find the tilt of the seafloor** again, from a strip just outside the outline
   (0.6 of the pit's radius wide, at least 4 cells). Other pockmarks are left out of
   the strip. A larger pit that surrounds this one is kept in.
2. **Take the tilt away.**
3. **Bottom:** the deepest grid cell within half the pit's radius of the outline's
   center. The deepest cell anywhere in the outline is given too.
4. **Rim level:** the middle value of the depths read along the outline, every half
   grid cell.
5. **Depth and volume** are measured from the rim level down. Volume is the space
   between the rim level and the seafloor inside the outline.

Depth and volume can come out a little low for pits only a few grid cells across,
because the cells miss the very lowest point. On test pits with a 6 m radius on a
1 m grid, they were 7 to 13% low. Use the finest grid you have.

## Columns

Depths are water depths in meters, given as positive numbers. Directions are in
degrees clockwise from north. Positions are in the grid's map projection.

| Column | What it is |
|---|---|
| `pockmark_id` | the rough polygon's number in your layer |
| `flags` | anything worth checking, separated by `;` (see the next table); blank if none |
| `center_x`, `center_y` | center of the outline (the middle of its area) |
| `bottom_x`, `bottom_y` | deepest point near the center (step 3 above) |
| `bottom_offset_m` | distance from the center to the bottom |
| `bottom_offset_azimuth_deg` | direction from the center to the bottom |
| `bottom_is_deepest` | 1 if the bottom is also the deepest point in the whole outline, otherwise 0 |
| `area_m2` | area inside the outline |
| `perimeter_m` | length of the outline |
| `equiv_diameter_m` | diameter of a circle with the same area |
| `rim_depth_m` | middle water depth along the outline |
| `rim_depth_min_m`, `rim_depth_max_m` | shallowest and deepest water depth along the outline |
| `bottom_depth_m` | water depth at the bottom |
| `deepest_depth_m` | water depth at the deepest point in the outline (with the seafloor tilt taken away) |
| `depth_below_rim_m` | how far the bottom is below the rim level |
| `max_depth_below_rim_m` | how far the deepest point in the outline is below the rim level |
| `mean_depth_below_rim_m` | average depth below the rim level (volume divided by area) |
| `rim_spread_m` | how uneven the rim is: the range of the middle 80% of rim depths |
| `volume_m3` | volume below the rim level |
| `depth_to_diameter` | `max_depth_below_rim_m` divided by `equiv_diameter_m` |
| `volume_ratio` | how full the pit's shape is: about 0.33 for a cone, 0.5 for a bowl, close to 1 for a flat floor with steep walls |
| `ellipse_major_m`, `ellipse_minor_m` | long and short axes of the ellipse that best matches the outline |
| `elongation` | long axis divided by short axis (1 means round) |
| `long_axis_azimuth_deg` | direction of the long axis, 0 to 180. Left blank for outlines that are nearly round |
| `box_length_m`, `box_width_m` | sides of the smallest rectangle that fits around the outline |
| `circularity` | how close to a circle: 1 for a circle, lower for a more ragged edge |
| `solidity` | area divided by the area with the dents filled in (lower means more dented) |
| `convexity` | length of the outline with the dents filled in, divided by its real length |
| `mean_slope_inside_deg` | average slope of the seafloor inside the outline |
| `steep_slope_inside_deg` | slope of the steepest walls (95% of the inside is gentler than this) |
| `seafloor_slope_deg` | slope of the seafloor around the pit |
| `seafloor_downslope_azimuth_deg` | which way is downhill around the pit |
| `long_axis_vs_downslope_deg` | angle between the long axis and downhill: 0 means the pit is stretched downhill, 90 means across the slope |
| `nearest_id`, `nearest_distance_m` | the nearest other pockmark, and the distance between the two centers |
| `inside_of` | the number of the smallest larger outline that this one sits inside (for pits within pits) |
| `n_inside` | how many outlines sit inside this one |
| `n_cells` | number of grid cells inside the outline |
| `nodata_fraction` | share of those cells that have no data |
| `deepest_x`, `deepest_y` | position of the deepest point in the outline |
| `stop` | why the filling stopped: *neighbor* (the water would run into another pit), *edge* (it reached the edge of the area searched) or *closed* (walled in by cells with no data) |
| `spill_x`, `spill_y` | where the water would spill out |
| `spill_depth_m` | water depth at the spill point |
| `fill_depth_m` | how deep the water is at the deepest spot when the pit is full to the outline (with the tilt taken away) |
| `same_pit_as` | the number of an earlier rough polygon that found the same pit, if any |

After these come the columns from your own rough polygon layer. If a name is already
used above, `in_` is put in front of it (for example `in_flags`).

## Flags

| Flag | Meaning |
|---|---|
| `outside_rough_polygon` | more than a tenth of the outline lies outside the rough polygon. Often fine (a tight circle), but check it: the pit may sit in a wider hollow, or have filled into a neighbor |
| `small_for_rough_polygon` | the outline is less than a tenth the size of the rough polygon: it may have found a small dent instead of the pockmark |
| `same_pit` | another rough polygon found the same pit (see `same_pit_as`): delete one of them |
| `open` | the water reached the edge of the widest area searched without spilling: no rim was found |
| `no_pit` | no dip was found inside the rough polygon: water would run straight off |
| `no_outline` | the filling worked but no outline could be drawn |
| `nodata_at_edge` | the outline runs along cells with no data, so it may be cut short there |
| `few_cells` | fewer than 9 grid cells inside, so the numbers are rough |
| `very_steep` | walls steeper than 45 degrees on average: check that the grid is depths, not a hillshade |
| `shallow` | less than 5 cm below the rim: maybe not a pit |
| `not_a_dip` | the inside is not lower than the rim |
| `nodata_inside` | more than 5% of the inside has no data, so the numbers are partial |
| `near_grid_edge` | the outline, or the strip around it, reaches the edge of the grid |
| `center_outside_outline` | the center falls outside the outline (for example a crescent shape) |
| `no_plane` | not enough seafloor around the pit to find the tilt |
| `no_cells` | no grid cell center falls inside the outline (smaller than one cell) |
| `no_shape` | the rough polygon is empty |
| `outside_grid`, `no_data` | the rough polygon is not on the grid |

If a rough polygon has several parts, only the largest is used.

## Settings

Under **Advanced Parameters** in the tool's box:

| Setting | Normally | What it does |
|---|---|---|
| Neighbor pit depth | 0.05 m | the filling stops when the water would run down at least this far into another pit. Raise it to let small dents just past the rim fill in; lower it to stop at smaller ones |
| Outline below the spill level | 2 | how far below the spill level the outline is drawn, in multiples of the grid's typical cell-to-cell bump. Raise it if outlines leak across flat seafloor; 0 draws the outline at the spill level itself |

Use the same settings for every pockmark you want to compare.

## A note on small pits

For pits only a few grid cells across, one or two cells more or less inside the outline
can change depth and volume by 10% or more. Treat the numbers for `few_cells` outlines
as rough, and use the finest grid you have.
