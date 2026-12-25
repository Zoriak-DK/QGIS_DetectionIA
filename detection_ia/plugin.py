"""Point d'entrée du plugin : action de menu et de barre d'outils."""

import os

from qgis.PyQt.QtGui import QIcon

try:
    from qgis.PyQt.QtGui import QAction  # Qt6
except ImportError:
    from qgis.PyQt.QtWidgets import QAction  # Qt5

from . import i18n
from .i18n import N_, tr

MENU = N_("&Détection IA")


class DetectionIAPlugin:
    def __init__(self, iface):
        i18n.install()   # avant tout texte : l'interface suit la langue de QGIS
        self.iface = iface
        self.menu = tr(MENU)
        self.action = None
        self.dialog = None

    def initGui(self):  # noqa: N802 - nom imposé par QGIS
        icon = QIcon(os.path.join(os.path.dirname(__file__), "icons", "icon.svg"))
        self.action = QAction(icon, tr("Détecter des objets par IA…"), self.iface.mainWindow())
        self.action.setToolTip(tr("Détecter des avions, bateaux, véhicules… sur une image satellite"))
        self.action.triggered.connect(self.show_dialog)
        self.iface.addToolBarIcon(self.action)
        self.iface.addPluginToRasterMenu(self.menu, self.action)

    def unload(self):
        if self.dialog is not None:
            if self.dialog.task is not None:
                self.dialog.task.cancel()
            self.dialog.close()
            self.dialog.deleteLater()
            self.dialog = None
        if self.action is not None:
            self.iface.removePluginRasterMenu(self.menu, self.action)
            self.iface.removeToolBarIcon(self.action)
            self.action.deleteLater()
            self.action = None
        i18n.uninstall()

    def show_dialog(self):
        if self.dialog is None:
            from .dialog import DetectionDialog
            self.dialog = DetectionDialog(self.iface)
        self.dialog.show()
        self.dialog.raise_()
        self.dialog.activateWindow()
