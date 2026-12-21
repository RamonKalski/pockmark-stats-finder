"""
__init__.py

Starts Pockmark Stats Finder when QGIS loads it.

Ramon Kalski, 2026. GPL-2.0-or-later (see LICENSE).
"""


def classFactory(iface):
    """QGIS calls this to start the plugin."""
    from .plugin import PockmarkStatsPlugin
    return PockmarkStatsPlugin(iface)
