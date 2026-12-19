# Pockmark Stats Finder

[![DOI](https://zenodo.org/badge/DOI/10.5281/zenodo.24393954.svg)](https://doi.org/10.5281/zenodo.24393954)

A QGIS plugin that finds and measures seafloor pockmarks from rough polygons you draw
around them.

Different people outline the same pockmark differently. This plugin takes that guesswork
out: you only draw a rough polygon around each pockmark, and the plugin finds the
outline itself, the same way every time. It takes away the tilt of the seafloor, finds
the deepest spot, and fills the pit with water until the water would spill out. The
outline follows that water line, smoothly, between the grid cells.

Pick your bathymetry grid and your rough polygon layer, click **Run**, and you get four
new layers: the outlines found, with about 50 numbers each in the attribute table, the
center of each pockmark, its deepest point, and the spot where the water would spill
out. Your rough polygon layer is left untouched.

![Example: rough polygons and the outlines found on made-up seafloor, with some of the results](docs/example.png)

## What it measures

- **Where:** center, deepest point near the center, and how far apart they are
- **Size:** area, perimeter, diameter
- **Depth:** depth below the rim, volume, rim depth, water depth at the bottom
- **Shape:** elongation, long-axis direction, circularity, and whether the pit is
  bowl-shaped or cone-shaped
- **Setting:** seafloor slope and its downhill direction, wall slopes, nearest
  neighbor, and which pockmarks sit inside others
- **Spill:** where and at what depth the pit would spill over, and why the filling
  stopped
- **Flags:** a note on any pockmark worth checking (an outline that goes past the rough
  polygon, two rough polygons on one pit, too few grid cells, missing data, and more)

Every column is explained in the [plugin guide](pockmark_stats_finder/README.md).

## Install

1. Download `pockmark_stats_finder.zip` from the latest
   [release](https://github.com/RamonKalski/pockmark-stats-finder/releases).
2. In QGIS, go to **Plugins > Manage and Install Plugins > Install from ZIP**, pick the
   zip (no need to unzip it) and click **Install Plugin**.

Works with QGIS 3.22 and newer. Nothing else to install.

## Try it

The `examples` folder has a small made-up seafloor and eight rough polygons, so you can
see what the plugin does before using your own data:

1. Drag `examples/example_grid.tif` and `examples/example_rough_polygons.gpkg` into QGIS.
2. Click the plugin's toolbar button, pick the two layers, and click **Run**.

You should get the results shown in the picture above.

## Use it on your own data

1. Load your bathymetry grid (`.asc` or `.tif`) in a projected coordinate system in
   meters, such as UTM. Use the depth grid itself, not a hillshade made from it.
2. Make a polygon layer and draw one rough polygon around each pockmark. It only needs
   to hold the pit's deepest spot; a loose circle is fine. Save your edits.
3. Run the plugin as above.

## How it works

1. **Take away the tilt.** A tilted flat surface is fitted to a strip of seafloor
   around the pit, so a pit on a slope is handled like a pit on flat ground.
2. **Find the deepest spot** inside the rough polygon.
3. **Fill until it spills.** Water rises from the deepest spot. It stops when it would
   run down into another pit outside the rough polygon, or when it reaches the edge of
   the area searched. The tilt is then fitted again to the seafloor just outside the
   water, and the filling repeated, until the outline stops changing.
4. **Draw a smooth outline.** The outline is drawn along the water level, placed
   between grid cells by their depths, so it is not blocky. It sits a little below
   the spill level (twice the grid's typical cell-to-cell bump), so that noise on a
   flat seafloor does not let the water leak away.
5. **Measure.** The outline found is measured as before: the bottom is the deepest
   point within half the pit's radius of its center, the rim level is the middle depth
   along the outline, and depth and volume are measured from the rim level down.

## Checking the code

You can check the code without QGIS. These run it on made-up pits whose true size,
depth, volume and direction are known, and check that the outline found is the same
however the rough polygon is drawn:

    python tests/test_pmcore.py
    python tests/test_outline.py

## How to cite

If you use this tool in your work, please cite it:

> Kalski, R. (2026). *Pockmark Stats Finder: a QGIS plugin for finding and measuring
> seafloor pockmarks* (Version 2.0.0) [Computer software].
> https://doi.org/10.5281/zenodo.24393954

The **Cite this repository** button on this page gives other formats, such as BibTeX.

## How this code was made

Ramon Kalski designed the tool, chose the methods, tested it on multibeam survey data
from the U.S. Mid-Atlantic margin, and maintains it. The code was written with help
from Claude, an AI tool made by Anthropic.

## License

The outline and measuring code (`outline.py`, `pmcore.py`) and their tests are under the MIT License, so anyone
can reuse them with credit. The QGIS plugin files are under GPL-2.0-or-later, the same
license as QGIS. See [LICENSE](LICENSE) for details.

## Questions and problems

Please open an [issue](https://github.com/RamonKalski/pockmark-stats-finder/issues).
If something goes wrong, include the red error text from the QGIS log.
