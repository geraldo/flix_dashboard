def classFactory(iface):
    from .plugin import SensorDashboardPlugin
    return SensorDashboardPlugin(iface)