"""Outils cartographiques de saisie de l'emprise : rectangle et polygone."""

from qgis.core import QgsGeometry, QgsPointXY, QgsRectangle
from qgis.gui import QgsMapTool, QgsRubberBand
from qgis.PyQt.QtCore import Qt, pyqtSignal
from qgis.PyQt.QtGui import QColor

from .compat import first_attr, polygon_geometry_type


def _rubber_band(canvas):
    rb = QgsRubberBand(canvas, polygon_geometry_type())
    rb.setColor(QColor(31, 111, 235, 200))
    rb.setFillColor(QColor(31, 111, 235, 50))
    rb.setWidth(2)
    return rb


LEFT = first_attr((Qt, "MouseButton.LeftButton"), (Qt, "LeftButton"))
RIGHT = first_attr((Qt, "MouseButton.RightButton"), (Qt, "RightButton"))
KEY_ESCAPE = first_attr((Qt, "Key.Key_Escape"), (Qt, "Key_Escape"))
KEY_BACKSPACE = first_attr((Qt, "Key.Key_Backspace"), (Qt, "Key_Backspace"))
KEY_RETURN = first_attr((Qt, "Key.Key_Return"), (Qt, "Key_Return"))
KEY_ENTER = first_attr((Qt, "Key.Key_Enter"), (Qt, "Key_Enter"))
CROSS_CURSOR = first_attr((Qt, "CursorShape.CrossCursor"), (Qt, "CrossCursor"))


class _CaptureTool(QgsMapTool):
    captured = pyqtSignal(object)   # QgsGeometry dans le SCR du canevas
    canceled = pyqtSignal()

    def __init__(self, canvas):
        super().__init__(canvas)
        self.canvas = canvas
        self.rubber = _rubber_band(canvas)
        self.setCursor(CROSS_CURSOR)

    def reset(self):
        self.rubber.reset(polygon_geometry_type())

    def deactivate(self):
        self.reset()
        super().deactivate()

    def _emit(self, geometry):
        self.reset()
        self.captured.emit(geometry)

    def keyPressEvent(self, event):
        if event.key() == KEY_ESCAPE:
            self.reset()
            self.canceled.emit()


class RectangleTool(_CaptureTool):
    """Cliquer-glisser pour dessiner un rectangle (ou deux clics)."""

    def __init__(self, canvas):
        super().__init__(canvas)
        self.start = None

    def reset(self):
        self.start = None
        super().reset()

    def canvasPressEvent(self, event):
        if event.button() != LEFT:
            return
        point = self.toMapCoordinates(event.pos())
        if self.start is None:
            self.start = point
        else:
            self._finish(point)

    def canvasMoveEvent(self, event):
        if self.start is None:
            return
        self._show(self.start, self.toMapCoordinates(event.pos()))

    def canvasReleaseEvent(self, event):
        if event.button() == RIGHT:
            self.reset()
            self.canceled.emit()
            return
        if self.start is None or event.button() != LEFT:
            return
        end = self.toMapCoordinates(event.pos())
        # Un simple clic démarre le rectangle ; le clic suivant le termine.
        m2p = self.canvas.getCoordinateTransform()
        if m2p.transform(end).distance(m2p.transform(self.start)) > 4:
            self._finish(end)

    def _show(self, a, b):
        rect = QgsRectangle(a, b)
        self.rubber.setToGeometry(QgsGeometry.fromRect(rect), None)

    def _finish(self, end):
        rect = QgsRectangle(self.start, end)
        if rect.width() > 0 and rect.height() > 0:
            self._emit(QgsGeometry.fromRect(rect))
        else:
            self.reset()


class PolygonTool(_CaptureTool):
    """Clic gauche : ajouter un sommet ; clic droit ou Entrée : terminer ;
    Retour arrière : supprimer le dernier sommet ; Échap : annuler."""

    def __init__(self, canvas):
        super().__init__(canvas)
        self.points = []

    def reset(self):
        self.points = []
        super().reset()

    def canvasReleaseEvent(self, event):
        if event.button() == LEFT:
            self.points.append(QgsPointXY(self.toMapCoordinates(event.pos())))
            self._show()
        elif event.button() == RIGHT:
            self._finish()

    def canvasMoveEvent(self, event):
        if self.points:
            self._show(QgsPointXY(self.toMapCoordinates(event.pos())))

    def keyPressEvent(self, event):
        if event.key() == KEY_BACKSPACE and self.points:
            self.points.pop()
            self._show()
        elif event.key() in (KEY_RETURN, KEY_ENTER):
            self._finish()
        else:
            super().keyPressEvent(event)

    def _show(self, extra=None):
        pts = self.points + ([extra] if extra else [])
        if len(pts) >= 2:
            self.rubber.setToGeometry(QgsGeometry.fromPolygonXY([pts]), None)
        else:
            self.rubber.reset(polygon_geometry_type())

    def _finish(self):
        if len(self.points) < 3:
            self.reset()
            self.canceled.emit()
            return
        geom = QgsGeometry.fromPolygonXY([self.points])
        if not geom.isGeosValid():
            geom = geom.makeValid()
        self._emit(geom)
