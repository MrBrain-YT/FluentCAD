"""Lightweight startup artwork and progress, before the CAD imports."""
from pathlib import Path

from PySide6 import QtCore, QtGui, QtWidgets

from .app_icon import render_app_icon


_ARTWORK = Path(__file__).resolve().parents[1] / 'images' / 'splash.png'
_STAGES = (
    ('Loading geometry engine…', 'Загрузка ядра геометрии…'),
    ('Loading design tools…', 'Загрузка инструментов…'),
    ('Preparing workspace…', 'Подготовка рабочей области…'),
    ('Opening FluentCAD…', 'Открытие FluentCAD…'),
)


class StartupScreen(QtWidgets.QSplashScreen):
    def __init__(self, screen, language):
        area = screen.availableGeometry()
        width = min(800, int(area.width() * .88), int(area.height() * 1.6))
        width -= width % 2
        scale = screen.devicePixelRatio()
        canvas = QtGui.QPixmap(round(width * scale), round(width / 2 * scale))
        canvas.setDevicePixelRatio(scale)
        canvas.fill(QtGui.QColor('#0a1826'))
        painter = QtGui.QPainter(canvas)
        try:
            painter.setRenderHint(QtGui.QPainter.SmoothPixmapTransform)
            painter.drawPixmap(QtCore.QRect(0, 0, width, width // 2), QtGui.QPixmap(str(_ARTWORK)))
        finally:
            painter.end()
        super().__init__(screen, canvas)
        self.setWindowTitle('FluentCAD')
        self.setWindowIcon(QtGui.QGuiApplication.windowIcon())
        self._logo = render_app_icon(round(58 * scale))
        self._language = int(language == 'Russian')
        self._stage = 0
        self.move(area.center() - self.rect().center())

    def stage(self, index):
        self._stage = index
        self.showMessage(_STAGES[index][self._language])

    def drawContents(self, painter):
        # Use logical pixels for type, independent of OS font point settings.
        painter.save()
        try:
            painter.scale(self.width() / 800, self.height() / 400)
            painter.setRenderHint(QtGui.QPainter.SmoothPixmapTransform)
            painter.drawImage(QtCore.QRect(40, 38, 58, 58), self._logo)
            font = QtGui.QFont('Segoe UI')
            font.setPixelSize(54)
            font.setWeight(QtGui.QFont.Weight.DemiBold)
            font.setLetterSpacing(QtGui.QFont.AbsoluteSpacing, -1.6)
            painter.setFont(font)
            painter.setPen(QtGui.QColor('#f2f7fb'))
            painter.drawText(40, 193, 'Fluent')
            x = 42 + painter.fontMetrics().horizontalAdvance('Fluent')
            font.setWeight(QtGui.QFont.Weight.Light)
            painter.setFont(font)
            painter.drawText(x, 193, 'CAD')
            font.setLetterSpacing(QtGui.QFont.AbsoluteSpacing, 0)
            font.setWeight(QtGui.QFont.Weight.Normal)
            font.setPixelSize(15)
            painter.setFont(font)
            painter.setPen(QtGui.QColor('#c2d2df'))
            painter.drawText(42, 336, self.message())
            painter.fillRect(42, 355, 240, 3, QtGui.QColor('#304559'))
            painter.fillRect(42, 355, 240 * (self._stage + 1) // len(_STAGES), 3,
                             QtGui.QColor('#63dcf3'))
        finally:
            painter.restore()


def show_splash_screen(language='English'):
    app = QtWidgets.QApplication.instance()
    screen = app.screenAt(QtGui.QCursor.pos()) or app.primaryScreen()
    splash = StartupScreen(screen, language)
    splash.stage(0)
    splash.show()
    splash.repaint()
    return splash
