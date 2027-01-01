import os
import sys
from PySide6 import QtWidgets, QtCore

from UI.graphics_driver import configure_startup_driver
from .app_icon import MainWindow, application_icon
from .startup_screen import show_splash_screen


def configure_viewport_threads():
    if (sys.platform == 'win32' and (os.cpu_count() or 1) >= 4
            and 'VTK_SMP_BACKEND_IN_USE' not in os.environ):
        # Configure the viewport once, before creating any renderers or
        # starting jobs. Do not pass this to child processes: their canonical
        # face normals need the deterministic VTK reduction order.
        from vtkmodules.vtkCommonCore import vtkSMPTools
        if vtkSMPTools.GetBackend() == 'Sequential':
            vtkSMPTools.SetBackend('STDThread')


def open_window():
    if sys.platform == 'win32' and not getattr(sys, 'frozen', False):
        # A source run would otherwise inherit the Python executable's identity.
        # Let packaged builds use Explorer's identity for their own executable.
        from ctypes import c_long, c_wchar_p, windll
        set_app_id = windll.shell32.SetCurrentProcessExplicitAppUserModelID
        set_app_id.argtypes = (c_wchar_p,)
        set_app_id.restype = c_long
        set_app_id('MrBrainYT.FluentCAD')
    settings = QtCore.QSettings('FluentCAD', 'FluentCAD')
    driver = configure_startup_driver(settings, sys.argv)
    app = QtWidgets.QApplication(sys.argv)
    app.setApplicationName('FluentCAD')
    app.setWindowIcon(application_icon())
    app.setStyle('Fusion')
    splash = show_splash_screen(settings.value('preferences/language', 'English', type=str))
    try:
        import build123d  # Load the kernel before importing the workspace.
        splash.stage(1)
        from UI.main.content import LayoutManager
        configure_viewport_threads()
        splash.stage(2)
        window = MainWindow()
        window.setWindowTitle('FluentCAD')
        window.fluentcad_graphics_driver = driver
        window.setCentralWidget(LayoutManager(window, QtWidgets.QWidget()).central_widget)
        splash.stage(3)
        window.showMaximized()
        splash.finish(window)
    finally:
        splash.close()
    sys.exit(app.exec())
