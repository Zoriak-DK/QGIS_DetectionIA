"""Compatibilité entre QGIS 3.28+ (Qt5) et QGIS 4 (Qt6).

Les énumérations ont été déplacées ou renommées au fil des versions : ces
fonctions renvoient la première valeur disponible.
"""

from qgis.core import Qgis, QgsMapLayerProxyModel, QgsWkbTypes


def first_attr(*candidates):
    """Renvoie la première valeur trouvée parmi des couples (objet, "chemin.attribut")."""
    for obj, path in candidates:
        value = obj
        try:
            for part in path.split("."):
                value = getattr(value, part)
        except AttributeError:
            continue
        return value
    raise AttributeError(f"Aucun attribut trouvé parmi {[p for _, p in candidates]}")


def polygon_geometry_type():
    return first_attr((Qgis, "GeometryType.Polygon"), (QgsWkbTypes, "PolygonGeometry"))


def line_geometry_type():
    return first_attr((Qgis, "GeometryType.Line"), (QgsWkbTypes, "LineGeometry"))


def raster_layer_filter():
    return first_attr((Qgis, "LayerFilter.RasterLayer"), (QgsMapLayerProxyModel, "Filter.RasterLayer"),
                      (QgsMapLayerProxyModel, "RasterLayer"))


def polygon_layer_filter():
    return first_attr((Qgis, "LayerFilter.PolygonLayer"), (QgsMapLayerProxyModel, "Filter.PolygonLayer"),
                      (QgsMapLayerProxyModel, "PolygonLayer"))


def is_null(value):
    """Vrai pour None et pour le NULL de QGIS (QVariant nul sous Qt5)."""
    if value is None:
        return True
    is_null_method = getattr(value, "isNull", None)
    if callable(is_null_method):
        try:
            return bool(is_null_method())
        except TypeError:
            return False
    return False
