"""
algorithm.py

The Pockmark Stats Finder tool, as a QGIS Processing algorithm.

QGIS builds the tool's box from the inputs listed in initAlgorithm():
a grid dropdown, a rough-polygon-layer dropdown and a Run button. When Run
is clicked, processAlgorithm() does the work in six steps:
  1. open the grid and read the rough polygons
  2. find each pockmark's outline (the math is in outline.py)
  3. measure every outline (the math is in pmcore.py)
  4. make the four output layers
  5. fill them with the outlines and points
  6. report flags and style the new layers

Output layers:
    Pockmark outlines       one polygon per pockmark, with every column listed
                            in pmcore.py and outline.py, then the rough polygon
                            layer's own columns
    Pockmark centers        points: pockmark_id, center_depth_m (water depth at
                            the center, positive down [m])
    Pockmark bottoms        points: pockmark_id, bottom_depth_m [m],
                            depth_below_rim_m [m]
    Pockmark spill points   points: pockmark_id, spill_depth_m [m], stop

Ramon Kalski, 2026. GPL-2.0-or-later (see LICENSE).
"""

import numpy as np

from qgis.PyQt.QtCore import QCoreApplication, QVariant
from qgis.core import (
    QgsCoordinateTransform, QgsFeature, QgsFeatureSink, QgsField, QgsFields, QgsGeometry,
    QgsPointXY, QgsProcessing, QgsProcessingAlgorithm, QgsProcessingException,
    QgsProcessingLayerPostProcessorInterface, QgsProcessingParameterDefinition,
    QgsProcessingParameterEnum, QgsProcessingParameterFeatureSink,
    QgsProcessingParameterFeatureSource, QgsProcessingParameterNumber,
    QgsProcessingParameterRasterLayer, QgsWkbTypes, QgsUnitTypes,
)
from . import outline, pmcore

try:
    from qgis.core import Qgis
except ImportError:
    Qgis = None

# ---------------------------------------------------------------------------
# Names that differ between QGIS versions
# ---------------------------------------------------------------------------

# newer QGIS renamed some settings; for each one, use the new name if this
# QGIS has it, otherwise the old one

def _name(new, old):
    """Returns whichever of two names this QGIS has, like ("Qgis", "WkbType", "Point")."""
    for path in (new, old):
        obj = globals().get(path[0])
        try:
            for part in path[1:]:
                obj = getattr(obj, part)
            return obj
        except AttributeError:
            continue
    raise ImportError(f"{'.'.join(new)} not found in this QGIS")


POLYGON_LAYER = _name(("Qgis", "ProcessingSourceType", "VectorPolygon"), ("QgsProcessing", "TypeVectorPolygon"))
POINT_LAYER = _name(("Qgis", "ProcessingSourceType", "VectorPoint"), ("QgsProcessing", "TypeVectorPoint"))
MULTIPOLYGON = _name(("Qgis", "WkbType", "MultiPolygon"), ("QgsWkbTypes", "MultiPolygon"))
POINT = _name(("Qgis", "WkbType", "Point"), ("QgsWkbTypes", "Point"))
METERS = _name(("Qgis", "DistanceUnit", "Meters"), ("QgsUnitTypes", "DistanceMeters"))
FAST = _name(("QgsFeatureSink", "Flag", "FastInsert"), ("QgsFeatureSink", "FastInsert"))
ADVANCED = _name(("Qgis", "ProcessingParameterFlag", "Advanced"),
                 ("QgsProcessingParameterDefinition", "FlagAdvanced"))
DECIMAL = _name(("Qgis", "ProcessingNumberParameterType", "Double"), ("QgsProcessingParameterNumber", "Double"))


def _field_types():
    """Returns column types for whole numbers, decimals and text (newer QGIS names them differently)."""
    try:
        from qgis.PyQt.QtCore import QMetaType
        types = {"int": QMetaType.Type.Int, "float": QMetaType.Type.Double, "text": QMetaType.Type.QString}
        QgsField("test", types["float"])        # fails on older QGIS
        return types
    except Exception:
        return {"int": QVariant.Int, "float": QVariant.Double, "text": QVariant.String}


# ---------------------------------------------------------------------------
# Layer styles
# ---------------------------------------------------------------------------

# colors suit color-blind viewers: orange outlines, black center crosses,
# blue bottom dots, red-orange spill triangles

_KEEP = []          # QGIS needs the style settings kept until it uses them


class _Style(QgsProcessingLayerPostProcessorInterface):
    """Styles one new layer once QGIS loads it."""

    def __init__(self, kind):
        super().__init__()
        self.kind = kind

    def postProcessLayer(self, layer, context, feedback):
        try:
            from qgis.core import QgsFillSymbol, QgsMarkerSymbol
            if self.kind == "outline":
                sym = QgsFillSymbol.createSimple(
                    {"color": "0,0,0,0", "outline_color": "230,159,0", "outline_width": "0.6"})
            elif self.kind == "center":
                sym = QgsMarkerSymbol.createSimple({"name": "cross2", "color": "0,0,0", "size": "2.5"})
            elif self.kind == "spill":
                sym = QgsMarkerSymbol.createSimple(
                    {"name": "triangle", "color": "213,94,0", "outline_color": "255,255,255", "size": "2.2"})
            else:
                sym = QgsMarkerSymbol.createSimple(
                    {"name": "circle", "color": "0,114,178", "outline_color": "255,255,255", "size": "1.8"})
            layer.renderer().setSymbol(sym)
            layer.triggerRepaint()
        except Exception:
            pass                                 # a plain style is fine too


# ---------------------------------------------------------------------------
# The tool
# ---------------------------------------------------------------------------

class PockmarkStatsAlgorithm(QgsProcessingAlgorithm):
    GRID, ROUGH, VALUES = "GRID", "ROUGH", "VALUES"
    NEIGHBOR_DEPTH, EDGE_BUMPS = "NEIGHBOR_DEPTH", "EDGE_BUMPS"
    OUT_STATS, OUT_CENTERS, OUT_BOTTOMS, OUT_SPILLS = "OUT_STATS", "OUT_CENTERS", "OUT_BOTTOMS", "OUT_SPILLS"
    VALUE_CHOICES = ["Automatic", "Elevation (negative down)", "Depth (positive down)"]

    # --- names and help text shown in QGIS ---

    def tr(self, text):
        return QCoreApplication.translate("PockmarkStats", text)

    def createInstance(self):
        return PockmarkStatsAlgorithm()

    def name(self):
        return "pockmarkstats"

    def displayName(self):
        return self.tr("Pockmark Stats Finder")

    def shortHelpString(self):
        return self.tr(
            "Finds and measures every pockmark from a rough polygon drawn around it.\n\n"
            "Draw a rough polygon around each pockmark; it only needs to hold the pit's "
            "deepest spot. For each one the tool takes away the tilt of the seafloor, finds "
            "the deepest spot, and fills the pit with water until it would spill out. The "
            "outline is drawn along that water level, between the grid cells, so it is smooth "
            "instead of blocky. The same pit gives the same outline however it was circled.\n\n"
            "It then measures size, depth and volume, shape, direction, slopes, the nearest "
            "other pockmark, and whether it sits inside another one.\n\n"
            "Bathymetry grid: the depth grid itself (not a hillshade), in meters, in a map "
            "projection such as UTM.\n"
            "Rough polygons: one rough polygon per pockmark.\n\n"
            "You get four new layers: the outlines found, with all the numbers in the "
            "attribute table, the centers, the bottoms, and the spill points. The 'flags' "
            "column notes anything to check. README.md in the plugin folder explains every column.")

    # --- the inputs and outputs that make up the tool's box ---

    def initAlgorithm(self, config=None):
        # inputs
        self.addParameter(QgsProcessingParameterRasterLayer(self.GRID, self.tr("Bathymetry grid")))
        self.addParameter(QgsProcessingParameterFeatureSource(
            self.ROUGH, self.tr("Rough polygons around pockmarks"), [POLYGON_LAYER]))
        self.addParameter(QgsProcessingParameterEnum(
            self.VALUES, self.tr("Grid values are"), self.VALUE_CHOICES, defaultValue=0))

        # settings, hidden under "Advanced Parameters"
        for key, label, value, low, high in (
                (self.NEIGHBOR_DEPTH, "Neighbor pit depth (m): water running down this much or more "
                 "into another pit has spilled", outline.SETTINGS["neighbor_depth_m"], 0.005, 5),
                (self.EDGE_BUMPS, "Outline below the spill level (times the grid's noise)",
                 outline.SETTINGS["edge_bumps"], 0, 10)):
            p = QgsProcessingParameterNumber(key, self.tr(label), DECIMAL, value, minValue=low, maxValue=high)
            p.setFlags(p.flags() | ADVANCED)
            self.addParameter(p)

        # outputs (new layers)
        self.addParameter(QgsProcessingParameterFeatureSink(self.OUT_STATS, self.tr("Pockmark outlines"), POLYGON_LAYER))
        self.addParameter(QgsProcessingParameterFeatureSink(self.OUT_CENTERS, self.tr("Pockmark centers"), POINT_LAYER))
        self.addParameter(QgsProcessingParameterFeatureSink(self.OUT_BOTTOMS, self.tr("Pockmark bottoms"), POINT_LAYER))
        self.addParameter(QgsProcessingParameterFeatureSink(self.OUT_SPILLS, self.tr("Pockmark spill points"), POINT_LAYER))

    # --- what happens when Run is clicked ---

    def processAlgorithm(self, parameters, context, feedback):
        # 1. open the grid and read the rough polygons
        raster = self.parameterAsRasterLayer(parameters, self.GRID, context)
        source = self.parameterAsSource(parameters, self.ROUGH, context)
        if raster is None:
            raise QgsProcessingException(self.invalidRasterError(parameters, self.GRID))
        if source is None:
            raise QgsProcessingException(self.invalidSourceError(parameters, self.ROUGH))
        crs = raster.crs()
        if crs.isGeographic() or crs.mapUnits() != METERS:
            raise QgsProcessingException("The grid must be in meters, in a map projection such as "
                                         "WGS 84 / UTM zone 18N. Reproject it and try again.")
        values = self.parameterAsEnum(parameters, self.VALUES, context)
        grid = self._open_grid(raster, values, feedback)
        feats, roughs = self._read_rough(source, crs, context, feedback)

        # 2. find each pockmark's outline
        settings = {"neighbor_depth_m": self.parameterAsDouble(parameters, self.NEIGHBOR_DEPTH, context),
                    "edge_bumps": self.parameterAsDouble(parameters, self.EDGE_BUMPS, context)}
        feedback.pushInfo(f"Finding {len(roughs)} outlines ...")
        found, noise = outline.find_all(grid, roughs, settings,
                                        progress=lambda fraction: feedback.setProgress(60 * fraction),
                                        cancelled=feedback.isCanceled)
        feedback.pushInfo(f"Grid noise (typical cell-to-cell bump): {100 * noise:.1f} cm. Each outline is "
                          f"drawn {100 * settings['edge_bumps'] * noise:.1f} cm below its spill level.")
        if not any(res.get("ring") is not None for res in found):
            raise QgsProcessingException("No outline was found. Check that the rough polygons are on the "
                                         "grid and that each one holds a pit.")

        # 3. measure every outline
        ids = [f.id() for f in feats[:len(found)]]
        rings = [[[res["ring"]]] if res.get("ring") is not None else [] for res in found]
        feedback.pushInfo("Measuring the outlines ...")
        rows, _ = pmcore.measure_all(grid, list(zip(ids, rings)),
                                     progress=lambda fraction: feedback.setProgress(60 + 40 * fraction),
                                     cancelled=feedback.isCanceled)
        for row, res in zip(rows, found):
            for name, _ in outline.COLUMNS:
                if name in res:
                    row[name] = res[name]
            if "same_pit_as_index" in res:
                row["same_pit_as"] = ids[res["same_pit_as_index"]]
            notes = [f for f in res.get("flags", []) if f]
            more = [f for f in (row.get("flags") or "").split(";") if f and not (f == "no_shape" and notes)]
            row["flags"] = ";".join(notes + more)

        # 4. make the four output layers
        T = _field_types()
        stats_fields, keep = self._stats_fields(source, T)
        center_fields = QgsFields()
        center_fields.append(QgsField("pockmark_id", T["int"]))
        center_fields.append(QgsField("center_depth_m", T["float"]))
        bottom_fields = QgsFields()
        bottom_fields.append(QgsField("pockmark_id", T["int"]))
        bottom_fields.append(QgsField("bottom_depth_m", T["float"]))
        bottom_fields.append(QgsField("depth_below_rim_m", T["float"]))
        spill_fields = QgsFields()
        spill_fields.append(QgsField("pockmark_id", T["int"]))
        spill_fields.append(QgsField("spill_depth_m", T["float"]))
        spill_fields.append(QgsField("stop", T["text"]))
        stats, stats_id = self.parameterAsSink(parameters, self.OUT_STATS, context,
                                               stats_fields, MULTIPOLYGON, crs)
        centers, centers_id = self.parameterAsSink(parameters, self.OUT_CENTERS, context,
                                                   center_fields, POINT, crs)
        bottoms, bottoms_id = self.parameterAsSink(parameters, self.OUT_BOTTOMS, context,
                                                   bottom_fields, POINT, crs)
        spills, spills_id = self.parameterAsSink(parameters, self.OUT_SPILLS, context,
                                                 spill_fields, POINT, crs)
        for sink, key in ((stats, self.OUT_STATS), (centers, self.OUT_CENTERS),
                          (bottoms, self.OUT_BOTTOMS), (spills, self.OUT_SPILLS)):
            if sink is None:
                raise QgsProcessingException(self.invalidSinkError(parameters, key))

        # 5. fill them with the outlines and points
        for f, res, row in zip(feats, found, rows):
            pid = int(row["pockmark_id"])
            # the outline found, with all its numbers, then the rough layer's own fields
            out = QgsFeature(stats_fields)
            if res.get("ring") is not None:
                ring = [QgsPointXY(float(x), float(y)) for x, y in pmcore.close_ring(res["ring"])]
                shape = QgsGeometry.fromPolygonXY([ring])
                shape.convertToMultiType()
                out.setGeometry(shape)
            numbers = [_plain(row.get(name), typ) for name, typ in pmcore.COLUMNS + outline.COLUMNS]
            own = [f.attributes()[i] for i in keep]
            out.setAttributes(numbers + own)
            stats.addFeature(out, FAST)

            # center point
            if row.get("center_x") is not None:
                c = QgsFeature(center_fields)
                c.setGeometry(QgsGeometry.fromPointXY(QgsPointXY(row["center_x"], row["center_y"])))
                c.setAttributes([pid, _depth_at(grid, row["center_x"], row["center_y"])])
                centers.addFeature(c, FAST)

            # bottom point
            if row.get("bottom_x") is not None:
                b = QgsFeature(bottom_fields)
                b.setGeometry(QgsGeometry.fromPointXY(QgsPointXY(row["bottom_x"], row["bottom_y"])))
                b.setAttributes([pid, _plain(row.get("bottom_depth_m"), "float"),
                                 _plain(row.get("depth_below_rim_m"), "float")])
                bottoms.addFeature(b, FAST)

            # spill point: where the water would get out
            if res.get("spill_x") is not None and res.get("ring") is not None:
                s = QgsFeature(spill_fields)
                s.setGeometry(QgsGeometry.fromPointXY(QgsPointXY(res["spill_x"], res["spill_y"])))
                s.setAttributes([pid, _plain(res.get("spill_depth_m"), "float"), _plain(res.get("stop"), "text")])
                spills.addFeature(s, FAST)

        # 6. report flags and style the new layers
        counts = {}
        for row in rows:
            for flag in filter(None, (row.get("flags") or "").split(";")):
                counts[flag] = counts.get(flag, 0) + 1
        n_found = sum(1 for res in found if res.get("ring") is not None)
        n_flagged = sum(1 for row in rows if row.get("flags"))
        feedback.pushInfo(f"Done: {n_found} of {len(rows)} outlines found, {n_flagged} with flags to check.")
        if counts:
            feedback.pushInfo("Flags: " + ", ".join(f"{k}={v}" for k, v in sorted(counts.items())))
        for dest, kind in ((stats_id, "outline"), (centers_id, "center"), (bottoms_id, "bottom"), (spills_id, "spill")):
            if context.willLoadLayerOnCompletion(dest):
                style = _Style(kind)
                _KEEP.append(style)
                context.layerToLoadOnCompletionDetails(dest).setPostProcessor(style)
        return {self.OUT_STATS: stats_id, self.OUT_CENTERS: centers_id,
                self.OUT_BOTTOMS: bottoms_id, self.OUT_SPILLS: spills_id}

    # --- step 1 helpers ---

    def _open_grid(self, raster, values, feedback):
        """Opens the grid file. It is then read one small block at a time."""
        from osgeo import gdal
        ds = gdal.Open(raster.source())
        if ds is None:
            raise QgsProcessingException("Could not open the grid. Use a grid saved as a file (.tif or .asc).")

        # the grid must have north at the top and square cells
        gt = ds.GetGeoTransform()          # left edge, cell width, 0, top edge, 0, -cell height
        if gt[2] != 0 or gt[4] != 0:
            raise QgsProcessingException("The grid is rotated. Save it again without rotation.")
        if gt[5] > 0:
            raise QgsProcessingException("The grid has south at the top. Save it again with north at the top.")
        cell = gt[1]
        if abs(abs(gt[5]) - cell) > 1e-6 * cell:
            raise QgsProcessingException(f"Grid cells are not square ({gt[1]} x {abs(gt[5])}).")
        band = ds.GetRasterBand(1)
        nodata = band.GetNoDataValue()
        ny, nx = ds.RasterYSize, ds.RasterXSize

        def clean(a):
            """Marks empty cells as empty (NaN)."""
            a = a.astype("float64")
            if nodata is not None:
                a[np.isclose(a, nodata)] = np.nan
            a[np.abs(a) > 1e30] = np.nan
            return a

        # a quick look at the whole grid (at most 512 x 512 values)
        sample = clean(band.ReadAsArray(0, 0, nx, ny, buf_xsize=min(nx, 512), buf_ysize=min(ny, 512)))
        found = sample[np.isfinite(sample)]
        if found.size == 0:
            raise QgsProcessingException("The grid is empty.")

        # refuse pictures such as a hillshade (whole numbers from 0 to 255)
        picture = band.DataType == gdal.GDT_Byte or (
            found.min() >= 0 and found.max() <= 255 and np.allclose(found, np.round(found)))
        if values == 0 and picture:
            raise QgsProcessingException(
                f"'{raster.name()}' looks like a picture (whole numbers from 0 to 255, such as a "
                "hillshade), not depths. Pick the depth grid. If this really is a depth grid, "
                "set 'Grid values are' by hand and run again.")

        # are the values depths (positive) or heights (negative below sea level)?
        median = float(np.median(found))
        if values == 0:
            values = 2 if median > 0 else 1
            feedback.pushInfo(f"The grid values look like {'depths (positive)' if values == 2 else 'heights (negative below sea level)'}, "
                              f"middle value {median:.1f}. If that is wrong, set 'Grid values are' by hand.")
        sign = -1.0 if values == 2 else 1.0          # the math works with heights

        def read(r0, r1, c0, c1):
            """Reads one block of the grid, as heights, with empty cells marked."""
            return sign * clean(band.ReadAsArray(int(c0), int(r0), int(c1 - c0), int(r1 - r0)))

        grid = pmcore.Grid(read, ny, nx, gt[0], gt[3], cell)
        grid._ds, grid._band = ds, band             # keep the file open while measuring
        feedback.pushInfo(f"Grid: {nx} x {ny} cells of {cell:g} m")
        return grid

    def _read_rough(self, source, crs, context, feedback):
        """Reads the rough polygons, each as one ring of x, y points (its largest part).

        They are moved into the grid's map projection if needed.
        """
        xform = None
        if source.sourceCrs() != crs:
            xform = QgsCoordinateTransform(source.sourceCrs(), crs, context.transformContext())
            feedback.pushInfo("The rough polygons are in a different map projection; they are converted to the grid's.")

        feats, roughs = [], []
        warned = False
        for f in source.getFeatures():
            if f.id() < 0 and not warned:            # QGIS gives unsaved features negative ids
                feedback.pushWarning("Some rough polygons are not saved yet (their ids are negative). "
                                     "Save Layer Edits so pockmark_id stays the same between runs.")
                warned = True
            g = QgsGeometry(f.geometry())
            ring = None
            if not g.isNull() and not g.isEmpty():
                if xform is not None:
                    g.transform(xform)
                if QgsWkbTypes.isCurvedType(g.wkbType()):
                    g = QgsGeometry(g.constGet().segmentize())     # curves to straight edges
                parts = g.asMultiPolygon() if g.isMultipart() else [g.asPolygon()]
                outer = [np.array([[pt.x(), pt.y()] for pt in part[0]], float) for part in parts if part and len(part[0]) >= 3]
                if outer:
                    ring = max(outer, key=lambda r: abs(pmcore.signed_area(pmcore.close_ring(r))))
            feats.append(f)
            roughs.append(ring)
        if not roughs:
            raise QgsProcessingException("The rough polygon layer is empty.")
        return feats, roughs

    # --- step 4 helper ---

    @staticmethod
    def _stats_fields(source, T):
        """Makes the columns of the results table.

        All the measurements come first, then the rough polygon layer's own
        columns (a name already taken gets 'in_' in front). Also returns
        which of the rough layer's columns to copy.
        """
        fields = QgsFields()
        for name, typ in pmcore.COLUMNS + outline.COLUMNS:
            fields.append(QgsField(name, T[typ]))
        used = {name for name, _ in pmcore.COLUMNS + outline.COLUMNS}
        keep = []
        for i, fld in enumerate(source.fields()):
            if fld.name().lower() == "fid":
                continue                            # already given as pockmark_id
            new = fld.name()
            while new in used:
                new = "in_" + new
            used.add(new)
            copy = QgsField(fld)
            copy.setName(new)
            fields.append(copy)
            keep.append(i)
        return fields, keep


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------

def _plain(value, typ):
    """Turns a value into a plain Python number or text for the attribute table (None if missing)."""
    if value is None or (isinstance(value, float) and not np.isfinite(value)):
        return None
    if typ == "int":
        return int(value)
    if typ == "float":
        return float(value)
    return str(value)


def _depth_at(grid, x, y):
    """Returns the water depth of the grid cell at map position (x, y)."""
    r, c = grid.to_rc(x, y)
    r, c = int(round(float(r))), int(round(float(c)))
    z, _, _ = grid.window(r, r + 1, c, c + 1)
    return float(-z[0, 0]) if z.size and np.isfinite(z[0, 0]) else None
