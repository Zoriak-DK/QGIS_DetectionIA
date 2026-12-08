"""Détection IA : détection d'objets à vocabulaire ouvert sur des images satellites."""


def classFactory(iface):  # noqa: N802 - nom imposé par QGIS
    from .plugin import DetectionIAPlugin
    return DetectionIAPlugin(iface)
