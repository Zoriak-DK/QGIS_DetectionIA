"""Partie QGIS de la détection : rendu des tuiles, tâche de fond et couche de résultats."""

import datetime

from qgis.core import (
    QgsCategorizedSymbolRenderer,
    QgsCoordinateTransform,
    QgsFeature,
    QgsField,
    QgsFillSymbol,
    QgsGeometry,
    QgsMapRendererParallelJob,
    QgsMapSettings,
    QgsMessageLog,
    QgsPointXY,
    QgsProject,
    QgsRectangle,
    QgsRendererCategory,
    QgsTask,
    QgsVectorLayer,
)
from qgis.PyQt.QtCore import QBuffer, QByteArray, QEventLoop, QIODevice, QSize
from qgis.PyQt.QtGui import QColor

from .compat import first_attr
from .core import detections_to_map, merge_detections
from .i18n import N_, tr
from .providers import ProviderError

LOG_TAG = N_("Détection IA")

#: Couleurs des classes (contour), dans l'ordre des classes demandées
PALETTE = ["#e6194b", "#3cb44b", "#4363d8", "#f58231", "#911eb4", "#42d4f4",
           "#f032e6", "#bfef45", "#ffe119", "#469990", "#9a6324", "#800000"]


def log(message, level="Info"):
    levels = {"Info": ("MessageLevel.Info", "Info"), "Warning": ("MessageLevel.Warning", "Warning"),
              "Critical": ("MessageLevel.Critical", "Critical")}
    from qgis.core import Qgis
    value = first_attr(*[(Qgis, name) for name in levels.get(level, levels["Info"])])
    QgsMessageLog.logMessage(str(message), tr(LOG_TAG), value)


# ---------------------------------------------------------------------- résolution

def native_pixel_size(layer, crs, project=None):
    """Taille de pixel native d'un raster exprimée dans le SCR ``crs``, ou None.

    Renvoie None pour les couches sans résolution propre (XYZ, WMS…).
    """
    provider = layer.dataProvider()
    if provider is None or provider.name() not in ("gdal", "virtualraster"):
        return None
    if layer.width() <= 0 or layer.height() <= 0:
        return None
    extent = layer.extent()
    if layer.crs() != crs and layer.crs().isValid() and crs.isValid():
        ct = QgsCoordinateTransform(layer.crs(), crs, project or QgsProject.instance())
        try:
            extent = ct.transformBoundingBox(extent)
        except Exception:  # noqa: BLE001 - transformation impossible
            return None
    size = min(extent.width() / layer.width(), extent.height() / layer.height())
    return size if size > 0 else None


# ---------------------------------------------------------------------- rendu

def render_tile(layer, crs, tile, transform_context=None, background="white"):
    """Rendre la couche raster sur l'emprise de la tuile, à sa taille en pixels (QImage)."""
    settings = QgsMapSettings()
    settings.setLayers([layer])
    settings.setDestinationCrs(crs)
    if transform_context is not None:
        settings.setTransformContext(transform_context)
    settings.setOutputSize(QSize(tile.width, tile.height))
    settings.setOutputDpi(96)
    settings.setBackgroundColor(QColor(background))
    settings.setExtent(QgsRectangle(*tile.extent()))
    job = QgsMapRendererParallelJob(settings)
    loop = QEventLoop()
    job.finished.connect(loop.quit)
    job.start()
    if job.isActive():
        loop.exec()
    image = job.renderedImage()
    if image.width() != tile.width or image.height() != tile.height:
        image = image.scaled(tile.width, tile.height)
    return image


def is_blank(image):
    """Vrai si l'image est uniforme (zone vide ou sans donnée) : inutile de l'envoyer."""
    small = image.scaled(16, 16)
    first = small.pixel(0, 0)
    for y in range(small.height()):
        for x in range(small.width()):
            if small.pixel(x, y) != first:
                return False
    return True


def encode_image(image, fmt="JPEG", quality=92):
    """QImage -> octets JPEG (ou PNG)."""
    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(first_attr((QIODevice, "OpenModeFlag.WriteOnly"), (QIODevice, "WriteOnly")))
    image.save(buffer, fmt, quality)
    buffer.close()
    return bytes(data)


# ---------------------------------------------------------------------- tâche

class DetectionTask(QgsTask):
    """Envoie les tuiles au détecteur, en arrière-plan.

    ``tiles`` : liste de (Tile, octets JPEG). ``on_done(task)`` est appelé dans le fil
    principal à la fin ; les résultats sont dans ``detections`` (coordonnées carte,
    doublons fusionnés), ``errors`` et ``canceled``.
    """

    def __init__(self, detector, tiles, classes, on_done=None, description=""):
        super().__init__(description or tr("Détection d'objets par IA"), first_attr((QgsTask, "Flag.CanCancel"), (QgsTask, "CanCancel")))
        self.detector = detector
        self.tiles = tiles
        self.classes = classes
        self.on_done = on_done
        self.raw_detections = []
        self.detections = []
        self.errors = []
        self.fatal_error = None
        self.processed = 0

    def run(self):
        total = max(1, len(self.tiles))
        for i, (tile, image_bytes) in enumerate(self.tiles):
            if self.isCanceled():
                return False
            try:
                found = self.detector.detect(image_bytes, tile.width, tile.height, self.classes)
                self.raw_detections.extend(detections_to_map(tile, found))
            except ProviderError as exc:
                self.errors.append(tr("Tuile {n} : {exc}").format(n=tile.index + 1, exc=exc))
                if exc.fatal:
                    self.fatal_error = str(exc)
                    return False
            except Exception as exc:  # noqa: BLE001 - réponse imprévue : on continue
                self.errors.append(tr("Tuile {n} : {exc}").format(n=tile.index + 1, exc=exc))
            self.processed = i + 1
            self.setProgress(100.0 * (i + 1) / total)
        self.detections = merge_detections(self.raw_detections)
        return True

    def finished(self, result):  # noqa: D401 - appelé par QGIS dans le fil principal
        if self.on_done is not None:
            self.on_done(self)


# ---------------------------------------------------------------------- couche

FIELDS = [
    ("classe", "string"), ("score", "double"), ("etiquette_ia", "string"),
    ("longueur", "double"), ("largeur", "double"), ("fournisseur", "string"),
    ("modele", "string"), ("image", "string"), ("date", "string"),
]


#: Noms affichés dans la table attributaire (les noms des champs ne changent pas avec la langue)
FIELD_ALIASES = {
    "classe": N_("Classe"), "score": N_("Confiance"), "etiquette_ia": N_("Étiquette de l'IA"),
    "longueur": N_("Longueur"), "largeur": N_("Largeur"), "fournisseur": N_("Fournisseur"),
    "modele": N_("Modèle"), "image": N_("Image"), "date": N_("Date"),
}


def _qfield(name, kind):
    from qgis.PyQt.QtCore import QMetaType, QVariant
    meta = {"string": ("QString", "String"), "double": ("Double", "Double")}[kind]
    try:
        return QgsField(name, getattr(QMetaType.Type, meta[0]))
    except (AttributeError, TypeError):
        return QgsField(name, getattr(QVariant, meta[1]))


def filter_in_zone(detections, zone_geometry):
    """Garder les détections dont le centre est dans la zone (polygone dessiné)."""
    if zone_geometry is None or zone_geometry.isEmpty():
        return list(detections)
    kept = []
    for d in detections:
        cx, cy = (d.box[0] + d.box[2]) / 2.0, (d.box[1] + d.box[3]) / 2.0
        if zone_geometry.contains(QgsGeometry.fromPointXY(QgsPointXY(cx, cy))):
            kept.append(d)
    return kept


def create_result_layer(detections, crs, name, classes, provider="", model="", image_name=""):
    """Couche mémoire de polygones (un rectangle par objet), stylée par classe."""
    layer = QgsVectorLayer(f"Polygon?crs={crs.authid() or 'EPSG:4326'}", name, "memory")
    if not crs.authid():
        layer.setCrs(crs)
    layer.dataProvider().addAttributes([_qfield(n, k) for n, k in FIELDS])
    layer.updateFields()
    now = datetime.datetime.now().isoformat(timespec="seconds")
    features = []
    for d in detections:
        xmin, ymin, xmax, ymax = d.box
        f = QgsFeature(layer.fields())
        f.setGeometry(QgsGeometry.fromRect(QgsRectangle(xmin, ymin, xmax, ymax)))
        w, h = xmax - xmin, ymax - ymin
        f.setAttributes([d.label, None if d.score is None else round(d.score, 3), d.raw_label,
                         round(max(w, h), 3), round(min(w, h), 3), provider, model, image_name, now])
        features.append(f)
    for index, (name_, _kind) in enumerate(FIELDS):
        layer.setFieldAlias(index, tr(FIELD_ALIASES[name_]))
    layer.dataProvider().addFeatures(features)
    layer.updateExtents()
    apply_style(layer, classes + sorted({d.label for d in detections} - set(classes)))
    return layer


def apply_style(layer, labels):
    categories = []
    for i, label in enumerate(labels):
        symbol = QgsFillSymbol.createSimple({
            "color": "0,0,0,0", "outline_color": PALETTE[i % len(PALETTE)],
            "outline_width": "0.6", "outline_width_unit": "MM"})
        categories.append(QgsRendererCategory(label, symbol, label))
    layer.setRenderer(QgsCategorizedSymbolRenderer("classe", categories))
