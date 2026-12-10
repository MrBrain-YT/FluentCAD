"""Small purpose-built ribbon glyphs for the three slicers."""
from functools import lru_cache

from PySide6 import QtCore, QtGui, QtSvg


# Independent glyphs, styled to read like the other FluentCAD ribbon tools.
_SYMBOLS = {
    'orca': '''
        <path d="M4 23C7 17 10 14 16 13L20 4C23 8 25 12 25 16L29 21
                 C26 25 23 27 16 27C11 27 7 26 4 23Z" fill="#223952" stroke="#8bd6ef" stroke-width="1.25"/>
        <path d="M8 23C13 24 22 24 26 20C24 25 20 26 15 26C12 26 9 25 8 23Z" fill="#eefaff"/>
        <ellipse cx="22" cy="17" rx="2.1" ry="1.2" fill="#eefaff" transform="rotate(-20 22 17)"/>
        <circle cx="23.4" cy="19" r="0.8" fill="#b9ebf5"/>
    ''',
    'bambu': '''
        <path d="M6 7L15 10V24L6 21Z" fill="#53d68e" stroke="#167951" stroke-width="1.2"/>
        <path d="M17 10L26 7V21L17 24Z" fill="#169d65" stroke="#167951" stroke-width="1.2"/>
        <path d="M6 7L15 4L24 7L16 10Z" fill="#abf2c9" stroke="#167951" stroke-width="1.2"/>
        <path d="M11 24L16 26L21 24" fill="none" stroke="#85e8ac" stroke-width="2" stroke-linecap="round"/>
    ''',
    'anycubic': '''
        <path d="M16 4L28 10V22L16 28L4 22V10Z" fill="#db7245" stroke="#913d28" stroke-width="1.2"/>
        <path d="M16 4L28 10L16 16L4 10Z" fill="#ffc18d"/>
        <path d="M16 16L28 10V22L16 28Z" fill="#c45332"/>
        <path d="M9 17L13 19L16 13L21 15L24 20" fill="none" stroke="#fff1df" stroke-width="1.8"
              stroke-linecap="round" stroke-linejoin="round"/>
    ''',
}


@lru_cache(maxsize=3)
def slicer_icon(key):
    renderer = QtSvg.QSvgRenderer(QtCore.QByteArray(
        ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32">'
         + _SYMBOLS[key] + '</svg>').encode('utf-8')))
    icon = QtGui.QIcon()
    for size in (32, 64):
        pixmap = QtGui.QPixmap(size, size)
        pixmap.fill(QtCore.Qt.transparent)
        painter = QtGui.QPainter(pixmap)
        try:
            renderer.render(painter)
        finally:
            painter.end()
        icon.addPixmap(pixmap)
    return icon
