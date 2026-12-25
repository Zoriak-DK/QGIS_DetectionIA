"""Fenêtre principale : image, zone, objets à détecter, modèle d'IA et lancement."""

from qgis.core import (
    QgsApplication,
    QgsCoordinateTransform,
    QgsGeometry,
    QgsProject,
    QgsRectangle,
    QgsUnitTypes,
)
from qgis.gui import QgsMapLayerComboBox
from qgis.PyQt.QtCore import Qt, QUrl
from qgis.PyQt.QtGui import QDesktopServices
from qgis.PyQt.QtWidgets import (
    QApplication,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QProgressDialog,
    QPushButton,
    QSpinBox,
    QToolButton,
    QVBoxLayout,
)

from . import settings
from .compat import first_attr, raster_layer_filter
from .core import merge_detections, parse_classes, plan_tiles, zone_pixel_size
from .engine import (
    DetectionTask,
    create_result_layer,
    encode_image,
    filter_in_zone,
    is_blank,
    log,
    native_pixel_size,
    render_tile,
)
from .i18n import N_, tr
from .map_tools import PolygonTool, RectangleTool
from .providers import PROVIDERS, DetectorConfig, ProviderError, create_detector

PRESETS = [N_("avions"), N_("bateaux"), N_("véhicules"), N_("hélicoptères"), N_("camions"), N_("réservoirs"), N_("piscines")]
MAX_TILES = 400
PASSWORD = first_attr((QLineEdit, "EchoMode.Password"), (QLineEdit, "Password"))
WINDOW_MODAL = first_attr((Qt, "WindowModality.WindowModal"), (Qt, "WindowModal"))


class DetectionDialog(QDialog):
    def __init__(self, iface, parent=None):
        super().__init__(parent or iface.mainWindow())
        self.iface = iface
        self.canvas = iface.mapCanvas()
        self.project = QgsProject.instance()
        self.zone = None          # QgsGeometry dans le SCR du projet
        self.task = None
        self._tool = None
        self._previous_tool = None
        self.setWindowTitle(tr("Détection d'objets par IA"))
        self.setMinimumWidth(520)
        self._build()
        self._load_settings()
        self._update_info()

    # ------------------------------------------------------------------ interface

    def _build(self):
        layout = QVBoxLayout(self)

        # Image
        box = QGroupBox(tr("Image satellite ou aérienne"))
        form = QFormLayout(box)
        self.cmb_layer = QgsMapLayerComboBox()
        self.cmb_layer.setFilters(raster_layer_filter())
        self.cmb_layer.layerChanged.connect(self._layer_changed)
        form.addRow(tr("Couche raster"), self.cmb_layer)
        layout.addWidget(box)

        # Zone
        box = QGroupBox(tr("Zone à analyser"))
        v = QVBoxLayout(box)
        row = QHBoxLayout()
        for text, slot in ((tr("Rectangle"), lambda: self._start_capture(RectangleTool)),
                           (tr("Polygone"), lambda: self._start_capture(PolygonTool)),
                           (tr("Vue courante"), self._use_view),
                           (tr("Toute l'image"), self._use_layer_extent)):
            b = QPushButton(text)
            b.clicked.connect(slot)
            row.addWidget(b)
        v.addLayout(row)
        self.lbl_zone = QLabel(tr("Aucune zone : dessinez un rectangle ou un polygone sur l'image."))
        self.lbl_zone.setWordWrap(True)
        v.addWidget(self.lbl_zone)
        layout.addWidget(box)

        # Objets
        box = QGroupBox(tr("Objets à détecter"))
        v = QVBoxLayout(box)
        self.txt_classes = QLineEdit()
        self.txt_classes.setPlaceholderText(tr("Ex. : avions, bateaux, véhicules, éoliennes…"))
        self.txt_classes.setToolTip(tr("Décrivez librement les objets, séparés par des virgules."))
        self.txt_classes.textChanged.connect(self._update_info)
        v.addWidget(self.txt_classes)
        row = QHBoxLayout()
        for preset in map(tr, PRESETS):
            b = QToolButton()
            b.setText("+ " + preset)
            b.clicked.connect(lambda _=False, p=preset: self._add_class(p))
            row.addWidget(b)
        row.addStretch(1)
        v.addLayout(row)
        self.txt_instructions = QPlainTextEdit()
        self.txt_instructions.setPlaceholderText(
            tr("Précisions facultatives pour l'IA, ex. : « uniquement les avions de ligne », "
               "« compter aussi les bateaux à quai »…"))
        self.txt_instructions.setMaximumHeight(54)
        v.addWidget(self.txt_instructions)
        layout.addWidget(box)

        # Modèle
        box = QGroupBox(tr("Modèle d'IA"))
        form = QFormLayout(box)
        self.cmb_provider = QComboBox()
        for key, p in PROVIDERS.items():
            self.cmb_provider.addItem(tr(p["label"]), key)
        self.cmb_provider.currentIndexChanged.connect(self._provider_changed)
        form.addRow(tr("Fournisseur"), self.cmb_provider)
        self.cmb_model = QComboBox()
        self.cmb_model.setEditable(True)
        form.addRow(tr("Modèle"), self.cmb_model)
        key_row = QHBoxLayout()
        self.txt_key = QLineEdit()
        self.txt_key.setEchoMode(PASSWORD)
        key_row.addWidget(self.txt_key)
        self.btn_key_link = QPushButton(tr("Obtenir…"))
        self.btn_key_link.clicked.connect(self._open_key_url)
        key_row.addWidget(self.btn_key_link)
        self.lbl_key = QLabel(tr("Clé API"))
        form.addRow(self.lbl_key, key_row)
        self.txt_url = QLineEdit()
        form.addRow(tr("Adresse de l'API"), self.txt_url)
        layout.addWidget(box)

        # Réglages
        box = QGroupBox(tr("Réglages"))
        form = QFormLayout(box)
        res_row = QHBoxLayout()
        self.spn_pixel = QDoubleSpinBox()
        self.spn_pixel.setDecimals(6)
        self.spn_pixel.setRange(0.000001, 100000)
        self.spn_pixel.setValue(0.5)
        self.spn_pixel.setToolTip(tr("Taille d'un pixel de l'image envoyée à l'IA. Plus elle est petite, "
                                     "plus les petits objets sont visibles, mais plus il y a de tuiles."))
        self.spn_pixel.valueChanged.connect(self._update_info)
        res_row.addWidget(self.spn_pixel)
        b = QPushButton(tr("Native"))
        b.setToolTip(tr("Résolution de la couche raster (ou de la vue pour un fond XYZ/WMS)"))
        b.clicked.connect(self._native_resolution)
        res_row.addWidget(b)
        form.addRow(tr("Taille du pixel"), res_row)
        self.spn_tile = QSpinBox()
        self.spn_tile.setRange(256, 4096)
        self.spn_tile.setSingleStep(128)
        self.spn_tile.setValue(1024)
        self.spn_tile.setSuffix(" px")
        self.spn_tile.valueChanged.connect(self._update_info)
        form.addRow(tr("Taille des tuiles"), self.spn_tile)
        self.spn_overlap = QSpinBox()
        self.spn_overlap.setRange(0, 50)
        self.spn_overlap.setValue(15)
        self.spn_overlap.setSuffix(" %")
        self.spn_overlap.valueChanged.connect(self._update_info)
        form.addRow(tr("Recouvrement"), self.spn_overlap)
        self.spn_score = QDoubleSpinBox()
        self.spn_score.setRange(0.0, 1.0)
        self.spn_score.setSingleStep(0.05)
        self.spn_score.setValue(0.3)
        form.addRow(tr("Confiance minimale"), self.spn_score)
        self.lbl_info = QLabel()
        self.lbl_info.setWordWrap(True)
        form.addRow(self.lbl_info)
        layout.addWidget(box)

        self.progress = QProgressBar()
        self.progress.setVisible(False)
        layout.addWidget(self.progress)

        buttons = QDialogButtonBox()
        self.btn_run = buttons.addButton(tr("Détecter"), first_attr(
            (QDialogButtonBox, "ButtonRole.AcceptRole"), (QDialogButtonBox, "AcceptRole")))
        self.btn_cancel = buttons.addButton(tr("Arrêter"), first_attr(
            (QDialogButtonBox, "ButtonRole.ActionRole"), (QDialogButtonBox, "ActionRole")))
        self.btn_cancel.setEnabled(False)
        close = buttons.addButton(first_attr((QDialogButtonBox, "StandardButton.Close"), (QDialogButtonBox, "Close")))
        self.btn_run.clicked.connect(self._run)
        self.btn_cancel.clicked.connect(self._cancel)
        close.clicked.connect(self.close)
        layout.addWidget(buttons)

    # ------------------------------------------------------------------ réglages

    def _load_settings(self):
        provider = settings.get("provider", "google")
        index = self.cmb_provider.findData(provider)
        self.cmb_provider.setCurrentIndex(max(0, index))
        self._provider_changed()
        self.txt_classes.setText(settings.get("classes", tr("avions, bateaux")))
        self.spn_tile.setValue(settings.get("tile_size", 1024, int))
        self.spn_overlap.setValue(settings.get("overlap", 15, int))
        self.spn_score.setValue(settings.get("score", 0.3, float))
        self._native_resolution()

    def _save_settings(self):
        provider = self.cmb_provider.currentData()
        settings.set_value("provider", provider)
        settings.set_value(f"model/{provider}", self.cmb_model.currentText().strip())
        settings.set_value(f"url/{provider}", self.txt_url.text().strip())
        settings.set_value("classes", self.txt_classes.text())
        settings.set_value("tile_size", self.spn_tile.value())
        settings.set_value("overlap", self.spn_overlap.value())
        settings.set_value("score", self.spn_score.value())

    def _provider_changed(self):
        key = self.cmb_provider.currentData()
        p = PROVIDERS[key]
        self.cmb_model.clear()
        self.cmb_model.addItems(p["models"])
        self.cmb_model.setEditText(settings.get(f"model/{key}", "") or (p["models"][0] if p["models"] else ""))
        self.txt_url.setText(settings.get(f"url/{key}", "") or p["url"])
        self.txt_url.setEnabled(p["api"] != "local")
        self.txt_key.clear()
        has_key = settings.has_api_key(key)
        self.txt_key.setPlaceholderText(tr("Clé enregistrée (chiffrée)") if has_key else
                                        (tr("Obligatoire") if p["needs_key"] else tr("Facultative")))
        self.txt_key.setEnabled(p["api"] != "local")
        self.btn_key_link.setEnabled(bool(p["key_url"]))
        self.btn_key_link.setText(tr("Installer…") if p["api"] == "local" else tr("Obtenir…"))

    def _open_key_url(self):
        url = PROVIDERS[self.cmb_provider.currentData()]["key_url"]
        if url:
            QDesktopServices.openUrl(QUrl(url))

    def _add_class(self, label):
        classes = parse_classes(self.txt_classes.text())
        if label not in classes:
            classes.append(label)
        self.txt_classes.setText(", ".join(classes))

    # ------------------------------------------------------------------ zone

    def _crs(self):
        return self.project.crs() if self.project.crs().isValid() else self.canvas.mapSettings().destinationCrs()

    def _layer_changed(self, _layer=None):
        self._native_resolution()

    def _native_resolution(self):
        layer = self.cmb_layer.currentLayer()
        size = native_pixel_size(layer, self._crs(), self.project) if layer is not None else None
        if size is None:
            size = self.canvas.mapUnitsPerPixel()
            canvas_crs = self.canvas.mapSettings().destinationCrs()
            if canvas_crs != self._crs():
                size = None
        if size:
            self.spn_pixel.setValue(size)
        unit = QgsUnitTypes.toAbbreviatedString(self._crs().mapUnits())
        self.spn_pixel.setSuffix(f" {unit}" if unit else "")
        self._update_info()

    def _start_capture(self, tool_class):
        self._previous_tool = self.canvas.mapTool()
        self._tool = tool_class(self.canvas)
        self._tool.captured.connect(self._captured)
        self._tool.canceled.connect(self._capture_done)
        self._tool.deactivated.connect(self._tool_deactivated)
        self.canvas.setMapTool(self._tool)
        if tool_class is RectangleTool:
            msg = tr("Cliquez-glissez sur l'image pour dessiner la zone (Échap pour annuler).")
        else:
            msg = (tr("Cliquez les sommets de la zone ; clic droit ou Entrée pour terminer, "
                      "Retour arrière pour supprimer le dernier sommet, Échap pour annuler."))
        self.iface.messageBar().pushInfo(tr("Détection IA"), msg)
        self.hide()

    def _to_project(self, geometry, crs):
        geom = QgsGeometry(geometry)
        if crs != self._crs():
            geom.transform(QgsCoordinateTransform(crs, self._crs(), self.project))
        return geom

    def _captured(self, geometry):
        self._set_zone(self._to_project(geometry, self.canvas.mapSettings().destinationCrs()))
        self._capture_done()

    def _capture_done(self):
        tool, self._tool = self._tool, None
        if tool is not None:
            self.canvas.unsetMapTool(tool)
        if self._previous_tool is not None:
            self.canvas.setMapTool(self._previous_tool)
        self.iface.messageBar().clearWidgets()
        self.show()
        self.raise_()
        self.activateWindow()

    def _tool_deactivated(self):
        self._tool = None
        if not self.isVisible():
            self.show()

    def _use_view(self):
        extent = self.canvas.extent()
        self._set_zone(self._to_project(QgsGeometry.fromRect(extent), self.canvas.mapSettings().destinationCrs()))

    def _use_layer_extent(self):
        layer = self.cmb_layer.currentLayer()
        if layer is None:
            return
        self._set_zone(self._to_project(QgsGeometry.fromRect(layer.extent()), layer.crs()))

    def _set_zone(self, geometry):
        self.zone = geometry
        self._update_info()

    def _update_info(self, *_args):
        if self.zone is None or self.zone.isEmpty():
            self.lbl_info.setText("")
            return
        bbox = self.zone.boundingBox()
        unit = QgsUnitTypes.toAbbreviatedString(self._crs().mapUnits())
        try:
            w, h = zone_pixel_size(self._extent(), self.spn_pixel.value())
            tiles = plan_tiles(self._extent(), self.spn_pixel.value(), self.spn_tile.value(),
                               self.spn_overlap.value() / 100.0)
        except ValueError:
            return
        self.lbl_zone.setText(tr("Zone : {width:.6g} × {height:.6g} {unit}").format(
            width=bbox.width(), height=bbox.height(), unit=unit)
                              + (tr(" (polygone)") if not self._is_rectangle() else ""))
        warn = tr(" – trop de tuiles (maximum {max_tiles}) : augmentez la taille du pixel.").format(
            max_tiles=MAX_TILES) \
            if len(tiles) > MAX_TILES else ""
        self.lbl_info.setText(tr("Image de {w} × {h} px, {n} tuile(s), soit {n} requête(s) au plus.{warn}").format(
            w=w, h=h, n=len(tiles), warn=warn))

    def _extent(self):
        b = self.zone.boundingBox()
        return (b.xMinimum(), b.yMinimum(), b.xMaximum(), b.yMaximum())

    def _is_rectangle(self):
        return abs(self.zone.area() - self.zone.boundingBox().area()) <= 1e-9 * max(1.0, self.zone.area())

    # ------------------------------------------------------------------ détection

    def _config(self):
        key = self.cmb_provider.currentData()
        p = PROVIDERS[key]
        typed = self.txt_key.text().strip()
        if typed:
            encrypted = settings.save_api_key(key, tr(p["label"]), typed)
            if not encrypted:
                self.iface.messageBar().pushWarning(
                    tr("Détection IA"), tr("Clé conservée pour cette session seulement (base d'authentification "
                       "QGIS indisponible ou mot de passe principal non saisi)."))
            self.txt_key.clear()
            self.txt_key.setPlaceholderText(tr("Clé enregistrée (chiffrée)") if encrypted else
                                            tr("Clé conservée pour cette session"))
        api_key = typed or (settings.load_api_key(key) if p["api"] != "local" else "")
        unit = QgsUnitTypes.toAbbreviatedString(self._crs().mapUnits())
        pixel_text = f"{self.spn_pixel.value():.3g} m" if unit == "m" else ""
        return DetectorConfig(
            provider=key, model=self.cmb_model.currentText().strip(), api_url=self.txt_url.text().strip(),
            api_key=api_key, instructions=self.txt_instructions.toPlainText(),
            pixel_size_text=pixel_text, score_threshold=self.spn_score.value(),
            proxy_url=settings.qgis_proxy_url())

    def _run(self):
        if self.task is not None:
            return
        layer = self.cmb_layer.currentLayer()
        classes = parse_classes(self.txt_classes.text())
        if layer is None:
            QMessageBox.warning(self, tr("Détection IA"), tr("Choisissez une couche raster."))
            return
        if self.zone is None or self.zone.isEmpty():
            QMessageBox.warning(self, tr("Détection IA"), tr("Dessinez d'abord la zone à analyser."))
            return
        if not classes:
            QMessageBox.warning(self, tr("Détection IA"), tr("Indiquez les objets à détecter."))
            return
        tiles = plan_tiles(self._extent(), self.spn_pixel.value(), self.spn_tile.value(),
                           self.spn_overlap.value() / 100.0)
        if len(tiles) > MAX_TILES:
            QMessageBox.warning(self, tr("Détection IA"), tr("La zone demande {n} tuiles (maximum {max_tiles}). "
                                                         "Réduisez la zone ou augmentez la taille du pixel.").format(
                n=len(tiles), max_tiles=MAX_TILES))
            return
        self._save_settings()
        config = self._config()
        if PROVIDERS[config.provider]["needs_key"] and not config.api_key:
            QMessageBox.warning(self, tr("Détection IA"), tr("Saisissez la clé API du fournisseur."))
            return
        try:
            detector = create_detector(config)
        except ProviderError as exc:
            QMessageBox.warning(self, tr("Détection IA"), str(exc))
            return

        # Rendu des tuiles (fil principal, la fenêtre reste réactive)
        dlg = QProgressDialog(tr("Préparation des images…"), tr("Annuler"), 0, len(tiles), self)
        dlg.setWindowModality(WINDOW_MODAL)
        dlg.setMinimumDuration(300)
        zone_tiles = []
        crs = self._crs()
        rect_zone = None if self._is_rectangle() else self.zone
        for i, tile in enumerate(tiles):
            if dlg.wasCanceled():
                return
            if rect_zone is not None:
                if not rect_zone.intersects(QgsGeometry.fromRect(QgsRectangle(*tile.extent()))):
                    continue
            image = render_tile(layer, crs, tile, self.project.transformContext())
            if not is_blank(image):
                zone_tiles.append((tile, encode_image(image)))
            dlg.setValue(i + 1)
            QApplication.processEvents()
        dlg.close()
        if not zone_tiles:
            QMessageBox.information(self, tr("Détection IA"), tr("La zone est vide (aucune image à analyser)."))
            return

        self._context = {"crs": crs, "classes": classes, "config": config, "layer_name": layer.name(),
                         "zone": rect_zone, "tiles": len(zone_tiles)}
        self.task = DetectionTask(detector, zone_tiles, classes, on_done=self._done,
                                  description=tr("Détection IA : {liste}").format(liste=', '.join(classes)))
        self.task.progressChanged.connect(lambda v: self.progress.setValue(int(v)))
        self.progress.setValue(0)
        self.progress.setVisible(True)
        self.btn_run.setEnabled(False)
        self.btn_cancel.setEnabled(True)
        log(tr("{n} tuile(s) envoyée(s) à {label} ({model}).").format(
            n=len(zone_tiles), label=tr(PROVIDERS[config.provider]['label']), model=config.model))
        QgsApplication.taskManager().addTask(self.task)

    def _cancel(self):
        if self.task is not None:
            self.task.cancel()

    def _done(self, task):
        self.task = None
        self.progress.setVisible(False)
        self.btn_run.setEnabled(True)
        self.btn_cancel.setEnabled(False)
        ctx = self._context
        for err in task.errors:
            log(err, "Warning")
        if task.fatal_error:
            QMessageBox.critical(self, tr("Détection IA"), task.fatal_error)
            return
        # Après un arrêt, on garde ce qui a déjà été détecté.
        detections = task.detections or merge_detections(task.raw_detections)
        detections = filter_in_zone(detections, ctx["zone"])
        config = ctx["config"]
        name = tr("Détections IA – {liste}").format(liste=', '.join(ctx['classes']))
        layer = create_result_layer(detections, ctx["crs"], name, ctx["classes"],
                                    provider=tr(PROVIDERS[config.provider]["label"]), model=config.model,
                                    image_name=ctx["layer_name"])
        self.project.addMapLayer(layer)
        counts = {}
        for d in detections:
            counts[d.label] = counts.get(d.label, 0) + 1
        summary = ", ".join(f"{n} {label}" for label, n in counts.items()) or tr("aucun objet")
        status = "" if task.processed == len(task.tiles) else \
            tr(" (arrêt après {processed}/{n} tuiles)").format(processed=task.processed, n=len(task.tiles))
        bar = self.iface.messageBar()
        if task.errors:
            bar.pushWarning(tr("Détection IA"), tr("{summary}{status}. {n} tuile(s) en erreur : voir le journal "
                                               "des messages (onglet « Détection IA »).").format(
                summary=summary, status=status, n=len(task.errors)))
        else:
            bar.pushSuccess(tr("Détection IA"), f"{summary}{status}.")

    def closeEvent(self, event):  # noqa: N802
        if self._tool is not None:
            self.canvas.unsetMapTool(self._tool)
            self._tool = None
        super().closeEvent(event)
