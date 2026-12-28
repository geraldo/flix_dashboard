from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtGui import QIcon
from qgis.PyQt.QtWidgets import QAction

from .dock_widget import SensorDashboardDock


class SensorDashboardPlugin:
    def __init__(self, iface):
        self.iface = iface
        self.dock = None
        self.action = None

    def initGui(self):
        icon = QIcon.fromTheme("office-chart-line")
        self.action = QAction(icon, "Sensor Dashboard", self.iface.mainWindow())
        self.action.setCheckable(True)
        self.action.triggered.connect(self.toggle_dock)

        self.iface.addToolBarIcon(self.action)
        self.iface.addPluginToDatabaseMenu("&Sensor Dashboard", self.action)

    def toggle_dock(self, checked: bool):
        if self.dock is None:
            self.dock = SensorDashboardDock(self.iface)
            self.dock.visibilityChanged.connect(self.action.setChecked)
            self.iface.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, self.dock)

        self.dock.setVisible(checked)

    def unload(self):
        if self.dock is not None:
            self.dock.cleanup()
            self.iface.removeDockWidget(self.dock)
            self.dock.deleteLater()
            self.dock = None

        if self.action is not None:
            self.iface.removeToolBarIcon(self.action)
            self.iface.removePluginDatabaseMenu("&Sensor Dashboard", self.action)
            self.action = None