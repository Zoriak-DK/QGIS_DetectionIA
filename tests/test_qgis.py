"""Tests d'intégration avec le vrai QGIS (ignorés si python3-qgis n'est pas installé).

Une image synthétique (fond gris, « objets » rouges) est rendue en tuiles par QGIS ;
un faux détecteur repère les pixels rouges de chaque tuile. On vérifie que les
rectangles de la couche finale retombent sur les objets, y compris un objet à cheval
sur deux tuiles (fusion des doublons).
"""

import struct

import pytest

qgis_core = pytest.importorskip("qgis.core")
gdal = pytest.importorskip("osgeo.gdal")
gdal.UseExceptions()

from qgis.core import (  # noqa: E402
    QgsApplication,
    QgsCoordinateReferenceSystem,
    QgsGeometry,
    QgsProject,
    QgsRasterLayer,
    QgsRectangle,
)
from qgis.PyQt.QtGui import QColor, QImage  # noqa: E402

X0, Y0, PIX, SIZE = 650000.0, 6860000.0, 1.0, 600   # 600 m x 600 m, 1 m/pixel
# Objets (colonne, ligne, largeur, hauteur) en pixels de l'image source
OBJECTS = [(50, 60, 30, 12), (240, 300, 40, 20), (500, 500, 25, 25)]


@pytest.fixture(scope="module")
def qgs():
    app = QgsApplication([], False)
    app.initQgis()
    yield app
    QgsProject.instance().clear()


@pytest.fixture(scope="module")
def raster(qgs, tmp_path_factory):
    path = str(tmp_path_factory.mktemp("img") / "image.tif")
    ds = gdal.GetDriverByName("GTiff").Create(path, SIZE, SIZE, 3, gdal.GDT_Byte)
    ds.SetGeoTransform((X0, PIX, 0, Y0 + SIZE * PIX, 0, -PIX))
    ds.SetProjection(QgsCoordinateReferenceSystem("EPSG:2154").toWkt())
    bands = [bytearray([90] * SIZE * SIZE) for _ in range(3)]
    for c, r, w, h in OBJECTS:
        for y in range(r, r + h):
            for x in range(c, c + w):
                bands[0][y * SIZE + x] = 230
                bands[1][y * SIZE + x] = 20
                bands[2][y * SIZE + x] = 20
    for i in range(3):
        ds.GetRasterBand(i + 1).WriteRaster(0, 0, SIZE, SIZE, bytes(bands[i]))
    ds = None
    layer = QgsRasterLayer(path, "image")
    assert layer.isValid()
    return layer


class RedBlobDetector:
    """Faux détecteur : boîte englobante des composantes de pixels rouges."""

    def __init__(self):
        self.calls = 0

    def detect(self, image_bytes, width, height, classes, mime="image/jpeg"):
        from detection_ia.core import Detection
        self.calls += 1
        img = QImage.fromData(image_bytes)
        assert (img.width(), img.height()) == (width, height)
        red = set()
        for y in range(height):
            for x in range(width):
                c = QColor(img.pixel(x, y))
                if c.red() > 170 and c.green() < 90:
                    red.add((x, y))
        boxes = []
        while red:
            stack = [red.pop()]
            xs, ys = [], []
            while stack:
                x, y = stack.pop()
                xs.append(x)
                ys.append(y)
                for n in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)):
                    if n in red:
                        red.remove(n)
                        stack.append(n)
            if len(xs) > 20:
                boxes.append(Detection(classes[0], (min(xs), min(ys), max(xs) + 1, max(ys) + 1), 0.9, "rouge"))
        return boxes


def _expected_map_boxes():
    return [(X0 + c, Y0 + SIZE - (r + h), X0 + c + w, Y0 + SIZE - r) for c, r, w, h in OBJECTS]


def test_native_pixel_size(raster):
    from detection_ia.engine import native_pixel_size
    assert native_pixel_size(raster, raster.crs()) == pytest.approx(1.0)


def test_render_tile_matches_source(raster):
    from detection_ia.core import plan_tiles
    from detection_ia.engine import encode_image, is_blank, render_tile
    tile = plan_tiles((X0 + 350, Y0 + 350, X0 + 450, Y0 + 450), 1.0, 1024)[0]
    img = render_tile(raster, raster.crs(), tile)
    assert (img.width(), img.height()) == (100, 100)
    assert is_blank(img)  # zone sans objet : uniforme
    tile = plan_tiles((X0 + 230, Y0 + 270, X0 + 290, Y0 + 310), 1.0, 1024)[0]
    img = render_tile(raster, raster.crs(), tile)
    assert not is_blank(img)
    assert encode_image(img)[:2] == b"\xff\xd8"


def _run_pipeline(raster, tile_size, zone=None):
    from detection_ia.core import plan_tiles
    from detection_ia.engine import DetectionTask, encode_image, filter_in_zone, render_tile
    extent = (X0, Y0, X0 + SIZE, Y0 + SIZE)
    tiles = plan_tiles(extent, 1.0, tile_size, 0.2)
    payload = [(t, encode_image(render_tile(raster, raster.crs(), t), "PNG")) for t in tiles]
    detector = RedBlobDetector()
    task = DetectionTask(detector, payload, ["véhicules"])
    assert task.run()
    return detector, tiles, filter_in_zone(task.detections, zone)


def test_pipeline_single_tile(raster):
    detector, tiles, dets = _run_pipeline(raster, 1024)
    assert len(tiles) == 1 and detector.calls == 1
    got = sorted(d.box for d in dets)
    for g, e in zip(got, sorted(_expected_map_boxes())):
        assert g == pytest.approx(e, abs=1.01)
    assert len(got) == 3


def test_pipeline_many_tiles_merges_duplicates(raster):
    # Tuiles de 256 px, recouvrement 20 % : l'objet (240, 300) est coupé par plusieurs tuiles
    detector, tiles, dets = _run_pipeline(raster, 256)
    assert len(tiles) > 4
    got = sorted(d.box for d in dets)
    assert len(got) == 3, got
    for g, e in zip(got, sorted(_expected_map_boxes())):
        assert g == pytest.approx(e, abs=1.01)


def test_zone_filter_and_layer(raster):
    from detection_ia.engine import create_result_layer
    zone = QgsGeometry.fromRect(QgsRectangle(X0, Y0 + 200, X0 + 400, Y0 + SIZE))
    _, _, dets = _run_pipeline(raster, 1024, zone)
    assert len(dets) == 2
    layer = create_result_layer(dets, raster.crs(), "Détections", ["véhicules"],
                                provider="Test", model="fake", image_name="image")
    assert layer.isValid() and layer.featureCount() == 2
    feat = sorted(layer.getFeatures(), key=lambda f: f["longueur"])[0]
    assert feat["classe"] == "véhicules" and feat["score"] == pytest.approx(0.9)
    assert feat["longueur"] == pytest.approx(30, abs=1.01)
    assert feat["largeur"] == pytest.approx(12, abs=1.01)
    assert feat["etiquette_ia"] == "rouge" and feat["image"] == "image"
    assert layer.renderer().type() == "categorizedSymbol"


def test_dialog_builds(qgs, raster):
    """La fenêtre se construit (énumérations Qt5/Qt6) avec une fausse interface."""
    from qgis.gui import QgsMapCanvas

    from detection_ia.dialog import DetectionDialog

    QgsProject.instance().setCrs(raster.crs())
    QgsProject.instance().addMapLayer(raster)

    class Bar:
        def __getattr__(self, name):
            return lambda *a, **k: None

    class Iface:
        def __init__(self):
            self.canvas = QgsMapCanvas()
            self.canvas.setDestinationCrs(raster.crs())
            self.canvas.setExtent(raster.extent())

        def mainWindow(self):
            return None

        def mapCanvas(self):
            return self.canvas

        def messageBar(self):
            return Bar()

    dlg = DetectionDialog(Iface())
    assert dlg.cmb_layer.currentLayer() is raster
    assert dlg.spn_pixel.value() == pytest.approx(1.0)
    dlg._use_layer_extent()
    assert "1 tuile" in dlg.lbl_info.text()
    dlg.cmb_provider.setCurrentIndex(dlg.cmb_provider.findData("anthropic"))
    assert dlg.cmb_model.currentText().startswith("claude")
    dlg.close()
