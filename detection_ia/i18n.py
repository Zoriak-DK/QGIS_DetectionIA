"""Traduction de l'interface.

Les textes sont écrits en français dans le code et traduits par Qt à partir de
``i18n/detection_ia_<langue>.qm``. L'interface suit la langue de QGIS : français si QGIS est
en français, sinon la langue de QGIS si son fichier existe, sinon l'anglais.

- ``tr("…")`` traduit un texte ; les valeurs se mettent après : ``tr("{n} km").format(n=3)`` ;
- ``N_("…")`` marque un texte défini dans une constante, traduit à l'affichage avec ``tr(valeur)``.

``scripts/i18n_update.py`` met à jour les fichiers de traduction. Ce module fonctionne aussi
sans QGIS : les textes restent alors en français.
"""

import os

try:
    from qgis.PyQt.QtCore import QCoreApplication, QTranslator
except ImportError:  # tests sans QGIS
    QCoreApplication = QTranslator = None

CONTEXT = "detection_ia"
I18N_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "i18n")

_active = {"translator": None, "language": "fr"}


def tr(text):
    """Texte de l'interface dans la langue active."""
    if not text or QCoreApplication is None:
        return text
    return QCoreApplication.translate(CONTEXT, text)


def N_(text):  # noqa: N802 - convention gettext
    """Marquer un texte à traduire à l'affichage (avec ``tr``)."""
    return text


def language():
    """Code de la langue active de l'interface (« fr », « en »…)."""
    return _active["language"]


def qgis_locale():
    from qgis.core import QgsApplication
    return QgsApplication.locale()


def translation_file(locale):
    """Fichier .qm à charger pour la langue de QGIS, ou None pour le français."""
    lang = (locale or "").replace("-", "_").split("_")[0].lower()
    if lang == "fr":
        return None
    for code in (lang, "en"):
        path = os.path.join(I18N_DIR, f"{CONTEXT}_{code}.qm")
        if code and os.path.exists(path):
            return path
    return None


def install(locale=None):
    """Charger la traduction qui correspond à la langue de QGIS."""
    uninstall()
    path = translation_file(qgis_locale() if locale is None else locale)
    if path is None:
        return
    translator = QTranslator()
    if translator.load(path):
        QCoreApplication.installTranslator(translator)
        _active["translator"] = translator
        _active["language"] = os.path.splitext(path)[0].rsplit("_", 1)[1]


def uninstall():
    if _active["translator"] is not None:
        QCoreApplication.removeTranslator(_active["translator"])
    _active.update(translator=None, language="fr")
