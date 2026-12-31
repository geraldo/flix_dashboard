import json

from qgis.PyQt.QtCore import QUrl, pyqtSignal
from qgis.PyQt.QtGui import QDesktopServices
from qgis.PyQt.QtWidgets import (
    QDockWidget,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)
from qgis.core import (
    QgsCoordinateTransform,
    QgsFeatureRequest,
    QgsProject,
    QgsVectorLayer,
)

try:
    from qgis.PyQt.QtWebEngineWidgets import QWebEngineView
    try:
        from qgis.PyQt.QtWebEngineCore import QWebEnginePage
    except ImportError:
        from qgis.PyQt.QtWebEngineWidgets import QWebEnginePage
    HAS_WEBENGINE = True
except ImportError:
    HAS_WEBENGINE = False
    QWebEnginePage = object


if HAS_WEBENGINE:
    class QgisBridgePage(QWebEnginePage):
        """Receives JSON messages from JS console.info without triggering page navigation."""
        sensorsSelected = pyqtSignal(list)
        PREFIX = "__QGIS_SELECT__:"

        def javaScriptConsoleMessage(self, level, message: str, line_number: int, source_id: str):
            if message and message.startswith(self.PREFIX):
                payload = message[len(self.PREFIX):]
                try:
                    puntos = json.loads(payload)
                    if isinstance(puntos, list):
                        self.sensorsSelected.emit([str(p) for p in puntos])
                except json.JSONDecodeError:
                    pass
                return
            super().javaScriptConsoleMessage(level, message, line_number, source_id)


class SensorDashboardDock(QDockWidget):
    # DEFAULT_URL = "http://127.0.0.1:8000/dashboard"
    DEFAULT_URL = "https://mapa.psig.es/flix/dashboard"
    TARGET_LAYER_NAME = "punto_investigacion"
    TARGET_FIELD_NAME = "punto_investigacion"

    def __init__(self, iface):
        super().__init__("Environmental Sensor Dashboard", iface.mainWindow())
        self.iface = iface
        self._connected_layer: QgsVectorLayer | None = None
        self._page_loaded = False
        self._pending_puntos: list[str] | None = None
        self._updating_from_dashboard = False

        container = QWidget()
        main_layout = QVBoxLayout(container)
        main_layout.setContentsMargins(4, 4, 4, 4)
        main_layout.setSpacing(4)

        # Compact top bar: only URL, Reload, and external Browser button
        top_bar = QHBoxLayout()
        self.url_input = QLineEdit(self.DEFAULT_URL)
        self.url_input.setPlaceholderText("http://127.0.0.1:8000/dashboard")

        self.reload_btn = QPushButton("Reload")
        self.open_browser_btn = QPushButton("Browser ↗")
        self.open_browser_btn.setToolTip("Open dashboard in external web browser")

        top_bar.addWidget(self.url_input, 1)
        top_bar.addWidget(self.reload_btn)
        top_bar.addWidget(self.open_browser_btn)
        main_layout.addLayout(top_bar)

        if HAS_WEBENGINE:
            self.web = QWebEngineView()
            self.bridge_page = QgisBridgePage(self.web)
            self.bridge_page.sensorsSelected.connect(self._on_dashboard_selected_sensors)
            self.web.setPage(self.bridge_page)
            self.web.loadFinished.connect(self._on_load_finished)
            main_layout.addWidget(self.web, 1)
        else:
            self.web = None
            self.bridge_page = None
            msg = QLabel(
                "<b>QtWebEngine is not installed in this QGIS Python environment.</b><br>"
                "Install <code>python3-pyqtwebengine</code> (OSGeo4W / apt) to embed charts directly inside QGIS, "
                "or click <b>Browser ↗</b> above to view the dashboard externally."
            )
            msg.setWordWrap(True)
            main_layout.addWidget(msg, 1)

        self.setWidget(container)

        # Wire UI & project layer lifecycle signals
        self.reload_btn.clicked.connect(self.reload_dashboard)
        self.open_browser_btn.clicked.connect(
            lambda: QDesktopServices.openUrl(QUrl(self.url_input.text().strip()))
        )

        project = QgsProject.instance()
        project.layersAdded.connect(self._bind_target_layer)
        project.layerWillBeRemoved.connect(self._on_layer_will_be_removed)
        project.cleared.connect(self._disconnect_layer)

        self._bind_target_layer()
        self.reload_dashboard()

    def _find_target_layer(self) -> QgsVectorLayer | None:
        """Finds the punto_investigacion vector layer by exact name (or table source fallback)."""
        matches = QgsProject.instance().mapLayersByName(self.TARGET_LAYER_NAME)
        for lyr in matches:
            if isinstance(lyr, QgsVectorLayer):
                return lyr

        # Fallback if the layer was renamed in the QGIS legend
        for lyr in QgsProject.instance().mapLayers().values():
            if isinstance(lyr, QgsVectorLayer) and self.TARGET_FIELD_NAME in lyr.fields().names():
                if self.TARGET_LAYER_NAME in lyr.source():
                    return lyr
        return None

    def _bind_target_layer(self, *_args):
        layer = self._find_target_layer()
        if layer is self._connected_layer:
            return

        self._disconnect_layer()
        if layer is not None:
            layer.selectionChanged.connect(self._on_selection_changed)
            self._connected_layer = layer
            self._push_current_selection()

    def _on_layer_will_be_removed(self, layer_id: str):
        if self._connected_layer is not None and self._connected_layer.id() == layer_id:
            self._disconnect_layer()

    def _disconnect_layer(self):
        if self._connected_layer is not None:
            try:
                self._connected_layer.selectionChanged.disconnect(self._on_selection_changed)
            except (TypeError, RuntimeError):
                pass
            self._connected_layer = None

    def _on_selection_changed(self, _selected, _deselected, _clear_and_select):
        if self._updating_from_dashboard:
            return
        self._push_current_selection()

    def _on_dashboard_selected_sensors(self, puntos: list[str]):
        """Dropdown -> Canvas: selects features on punto_investigacion and centers map."""
        if self._connected_layer is None:
            self._bind_target_layer()
        layer = self._connected_layer
        if layer is None:
            return

        self._updating_from_dashboard = True
        try:
            if not puntos:
                layer.removeSelection()
                return

            escaped = ", ".join("'" + p.replace("'", "''") + "'" for p in puntos)
            expr = f'"{self.TARGET_FIELD_NAME}" IN ({escaped})'

            req = QgsFeatureRequest().setFilterExpression(expr).setNoAttributes()
            matched_fids = [f.id() for f in layer.getFeatures(req)]

            layer.selectByIds(matched_fids)
            if not matched_fids:
                return

            canvas = self.iface.mapCanvas()
            bbox_layer_crs = layer.boundingBoxOfSelected()
            xform = QgsCoordinateTransform(
                layer.crs(),
                canvas.mapSettings().destinationCrs(),
                QgsProject.instance(),
            )
            bbox_canvas = xform.transformBoundingBox(bbox_layer_crs)

            if len(matched_fids) == 1 or bbox_canvas.isEmpty():
                canvas.setCenter(bbox_canvas.center())
            else:
                if not canvas.extent().contains(bbox_canvas):
                    bbox_canvas.scale(1.25)
                    canvas.setExtent(bbox_canvas)
                else:
                    canvas.setCenter(bbox_canvas.center())

            canvas.refresh()
            canvas.flashFeatureIds(layer, matched_fids)
        finally:
            self._updating_from_dashboard = False

    def _push_current_selection(self):
        """Canvas -> Dropdown: reads selected features and updates Plotly dashboard."""
        if self._connected_layer is None:
            self._bind_target_layer()
        layer = self._connected_layer
        if layer is None:
            return

        if self.TARGET_FIELD_NAME not in layer.fields().names():
            return

        puntos = []
        for feat in layer.selectedFeatures():
            val = feat[self.TARGET_FIELD_NAME]
            if val is not None and str(val) not in ("", "NULL", "NaN"):
                puntos.append(str(val))

        if not puntos:
            return

        if not self._page_loaded:
            self._pending_puntos = puntos
            return

        self._invoke_js_update(puntos)

    def _invoke_js_update(self, puntos: list[str]):
        if self.web is not None:
            js = f"if (window.updateSelectedSensors) {{ window.updateSelectedSensors({json.dumps(puntos)}); }}"
            self.web.page().runJavaScript(js)

    def _on_load_finished(self, ok: bool):
        if ok:
            self._page_loaded = True
            if self._pending_puntos:
                self._invoke_js_update(self._pending_puntos)
                self._pending_puntos = None
            else:
                self._push_current_selection()

    def reload_dashboard(self):
        if self.web is not None:
            self._page_loaded = False
            self.web.load(QUrl(self.url_input.text().strip()))

    def cleanup(self):
        project = QgsProject.instance()
        for sig, slot in (
            (project.layersAdded, self._bind_target_layer),
            (project.layerWillBeRemoved, self._on_layer_will_be_removed),
            (project.cleared, self._disconnect_layer),
        ):
            try:
                sig.disconnect(slot)
            except (TypeError, RuntimeError):
                pass
        self._disconnect_layer()