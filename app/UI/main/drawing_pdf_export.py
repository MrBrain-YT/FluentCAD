"""Export the reviewed vector drawing to one physical landscape A4 PDF page."""

from pathlib import Path
from tempfile import NamedTemporaryFile

from PySide6 import QtCore, QtGui
from PySide6.QtSvg import QSvgRenderer

from UI.main.theme import bootstrap_windows_ui_font
from UI.model.drawing_base_view import PAPER_HEIGHT,PAPER_WIDTH

_PDF_DPI=254  # integral tenth-millimetre page units on a real A4 sheet


def render_reviewed_pdf(path,svg):
    path=Path(path)
    # The PDF writer can run before the window theme is applied. On Windows
    # offscreen this may leave Qt with no font faces, dropping every SVG label.
    bootstrap_windows_ui_font()
    renderer=QSvgRenderer(QtCore.QByteArray(svg))
    if not renderer.isValid():
        raise ValueError('The reviewed drawing cannot be rendered as vector PDF.')
    box=renderer.viewBoxF()
    if (abs(box.x())>1.e-6 or abs(box.y())>1.e-6 or abs(box.width()-PAPER_WIDTH)>1.e-6
            or abs(box.height()-PAPER_HEIGHT)>1.e-6):
        raise ValueError('PDF export needs the reviewed landscape A4 layout.')
    writer=QtGui.QPdfWriter(str(path))
    writer.setCreator('FluentCAD')
    writer.setTitle('FluentCAD Drawing')
    writer.setResolution(_PDF_DPI)
    layout=QtGui.QPageLayout(QtGui.QPageSize(QtGui.QPageSize.A4),QtGui.QPageLayout.Landscape,
                             QtCore.QMarginsF(0.,0.,0.,0.),QtGui.QPageLayout.Millimeter)
    layout.setMode(QtGui.QPageLayout.FullPageMode)
    if not writer.setPageLayout(layout):
        raise ValueError('Could not set the physical A4 PDF page.')
    painter=QtGui.QPainter()
    if not painter.begin(writer):
        raise ValueError('Could not open the temporary PDF for vector drawing.')
    try:
        # Keep the SVG scene vector-based. The DPI is just painter units; it
        # does not rasterize geometry or rescale dimensions at print time.
        rect=QtCore.QRectF(0.,0.,float(writer.width()),float(writer.height()))
        if abs(rect.width()-2970.)>1. or abs(rect.height()-2100.)>1.:
            raise ValueError('The PDF engine did not provide the requested A4 page scale.')
        renderer.render(painter,rect)
    finally:
        ok=painter.end()
    del writer
    if not ok or not path.is_file() or path.stat().st_size<300:
        raise ValueError('No valid drawing PDF was produced.')
    with path.open('rb') as stream:
        if stream.read(5)!=b'%PDF-':
            raise ValueError('No valid drawing PDF was produced.')


def write_reviewed_drawing_pdf(path,svg,before_replace):
    target=Path(path)
    if target.suffix.casefold()!='.pdf':
        raise ValueError('Choose a .pdf drawing filename.')
    temporary=None
    try:
        with NamedTemporaryFile(dir=target.parent,prefix='.drawing-',suffix='.pdf',delete=False) as stream:
            temporary=Path(stream.name)
        render_reviewed_pdf(temporary,svg)
        before_replace()
        temporary.replace(target)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    return target
