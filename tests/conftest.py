"""Configuration de pytest.

``test_core.py`` et ``test_providers.py`` n'ont besoin que de Python. ``test_qgis.py``
utilise le vrai QGIS (paquet python3-qgis) et est ignoré s'il n'est pas installé.
"""

import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


@pytest.fixture(autouse=True)
def interface_en_francais(monkeypatch):
    """Les tests vérifient les textes français, quelle que soit la langue du système."""
    from detection_ia import i18n
    monkeypatch.setattr(i18n, "qgis_locale", lambda: "fr_FR")
    yield
    i18n.uninstall()


@pytest.fixture(scope="session")
def qgs():
    """Le vrai QGIS, partagé par tous les tests (une seule application Qt par processus)."""
    core = pytest.importorskip("qgis.core")
    app = core.QgsApplication([], False)
    app.initQgis()
    yield app
    core.QgsProject.instance().clear()
