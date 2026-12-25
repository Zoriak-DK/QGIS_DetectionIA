"""Traduction de l'interface : fichiers à jour, choix de la langue."""
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import i18n_update  # noqa: E402
from detection_ia import i18n  # noqa: E402

TS = i18n_update.ts_path("en")


@pytest.fixture
def english(qgs):
    i18n.install("en_US")
    yield
    i18n.uninstall()


def test_every_text_is_translated():
    strings, translations = i18n_update.extract(), i18n_update.read_ts(TS)
    missing, fields = i18n_update.problems(strings, translations)
    assert not missing, f"Textes sans traduction (lancer scripts/i18n_update.py) : {missing[:5]}"
    assert not fields, f"Valeurs insérées différentes : {fields[:5]}"
    assert not set(translations) - set(strings), "Textes obsolètes (lancer scripts/i18n_update.py)"


def test_compiled_file_is_up_to_date(english):
    for text, translation in i18n_update.read_ts(TS).items():
        assert i18n.tr(text) == translation, "Recompiler le fichier .qm avec scripts/i18n_update.py"


@pytest.mark.parametrize("locale,expected", [
    ("fr_FR", None), ("fr", None), ("en_US", "en"), ("en", "en"), ("de_DE", "en"), ("C", "en"), ("", "en"),
])
def test_language_follows_qgis(locale, expected):
    path = i18n.translation_file(locale)
    assert path is None if expected is None else path.endswith(f"_{expected}.qm")


def test_window_and_layer_in_english(english):
    from qgis.core import QgsCoordinateReferenceSystem
    from qgis.gui import QgsMapCanvas

    from detection_ia.core import Detection
    from detection_ia.dialog import DetectionDialog
    from detection_ia.engine import create_result_layer
    from detection_ia.providers import DetectorConfig, ProviderError, create_detector

    class Iface:
        canvas = QgsMapCanvas()

        def mainWindow(self):
            return None

        def mapCanvas(self):
            return self.canvas

    dialog = DetectionDialog(Iface())
    assert dialog.windowTitle() == "AI object detection" and dialog.btn_run.text() == "Detect"
    assert dialog.cmb_provider.itemText(0) == "Google Gemini (recommended)"
    dialog.txt_classes.clear()
    dialog._add_class(i18n.tr("bateaux"))
    assert dialog.txt_classes.text() == "boats"
    dialog.close()

    layer = create_result_layer([Detection("boats", (0, 0, 10, 5), 0.8)], QgsCoordinateReferenceSystem("EPSG:2154"),
                                "Detections", ["boats"])
    # Les noms des champs ne dépendent pas de la langue ; leur nom affiché, si
    assert layer.fields()[0].name() == "classe" and layer.attributeDisplayName(0) == "Class"

    with pytest.raises(ProviderError, match="Missing API key"):
        create_detector(DetectorConfig(provider="google")).detect(b"", 10, 10, ["boats"])
