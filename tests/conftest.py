"""Configuration de pytest.

``test_core.py`` et ``test_providers.py`` n'ont besoin que de Python. ``test_qgis.py``
utilise le vrai QGIS (paquet python3-qgis) et est ignoré s'il n'est pas installé.
"""

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
