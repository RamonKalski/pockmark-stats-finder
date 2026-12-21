"""
provider.py

Adds Pockmark Stats Finder to the QGIS Processing Toolbox.

Ramon Kalski, 2026. GPL-2.0-or-later (see LICENSE).
"""

import os

from qgis.PyQt.QtGui import QIcon
from qgis.core import QgsProcessingProvider

from .algorithm import PockmarkStatsAlgorithm


class PockmarkProvider(QgsProcessingProvider):
    def loadAlgorithms(self):
        self.addAlgorithm(PockmarkStatsAlgorithm())

    def id(self):
        return "pockmarkstats"

    def name(self):
        return "Pockmark Stats Finder"

    def icon(self):
        return QIcon(os.path.join(os.path.dirname(__file__), "icon.png"))
