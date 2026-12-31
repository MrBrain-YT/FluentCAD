"""A single local destination and the options for the selected export.

A page captures its source on creation. Only a confirmed page may publish,
and its writer still owns final target review and pre-commit verification.
"""
from dataclasses import dataclass
from functools import partial
from pathlib import Path
import re
from typing import Callable

from PySide6 import QtCore, QtWidgets as W

from UI.main.icons import chrome_icon
from UI.main.settings_ui_common import dialog_style, dialog_text, footer, mark_invalid


@dataclass
class ExportPage:
    widget: W.QWidget
    publish: Callable[[Path], bool]
    ready: W.QAbstractButton | None = None
    suggested_name: str = ''
    directory: Path | None = None
    restrict_directory: bool = False


class _DestinationError(ValueError):
    def __init__(self, field, message):
        super().__init__(message)
        self.field = field


# Distinguish the two mesh sources: tessellating CAD and exporting an existing
# mesh have different placement, colour, refinement and verification rules.
FORMATS = {
    'f3d': ('Autodesk Fusion archive', '.f3d'),
    'step': ('STEP model', '.step', '.stp'),
    'stl': ('STL from solid bodies', '.stl'),
    '3mf': ('3MF from solid bodies', '.3mf'),
    'mesh_stl': ('STL from mesh bodies', '.stl'),
    'mesh_3mf': ('3MF from mesh bodies', '.3mf'),
    'obj': ('Wavefront OBJ from a mesh body', '.obj'),
    'dxf': ('Sketch DXF', '.dxf'),
    'svg': ('Drawing SVG', '.svg'),
    'pdf': ('Drawing PDF', '.pdf'),
    'circular_csv': ('Drawing circular tables', '.csv'),
    'flat_dxf': ('Flat pattern DXF', '.dxf'),
    'bend_csv': ('Bend table', '.csv'),
    'parts_csv': ('Parts list', '.csv'),
    'parameters_csv': ('User parameters', '.csv'),
    'png': ('Current view', '.png'),
    'fcadpack': ('FluentCAD package', '.fcadpack'),
    'f3z': ('F3Z · Prepare a Fusion cloud job…',),
}
_SUFFIXES = {ext for _, *extensions in FORMATS.values() for ext in extensions} | {'.f3z'}
_INVALID = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_DEVICE = re.compile(r'^(CON|PRN|AUX|NUL|COM[1-9¹²³]|LPT[1-9¹²³]) *(?:\.|$)', re.I)


def _make_page(owner, key, context):
    if key in ('f3d', 'f3z'):
        from UI.main.fusion_archive_dialog import archive_page
        return archive_page(owner, key)
    if key == 'step':
        from UI.main.step_export import step_page
        return step_page(owner)
    if key in ('stl', '3mf'):
        from UI.main.mesh_export import solid_mesh_page
        return solid_mesh_page(owner, key, component=context.get('component'))
    if key in ('mesh_stl', 'mesh_3mf', 'obj'):
        commands = context.get('commands') or getattr(owner, 'mesh_commands', None)
        if commands is None or not getattr(owner, 'mesh_scene', None):
            raise ValueError('Insert a mesh first.')
        if key == 'obj':
            return commands.obj_page()
        from UI.main.mesh_native_stl_dialog import native_mesh_page
        return native_mesh_page(commands, three_mf=key == 'mesh_3mf')
    if key == 'dxf':
        from UI.main.sketch_dxf_export import sketch_page
        return sketch_page(owner, context.get('feature_id'), history_preview=context.get('history_preview'))
    if key == 'png':
        from UI.main.capture_image import capture_page
        return capture_page(owner)
    if key == 'fcadpack':
        if 'offline_panel' in context:
            return context['offline_panel'].offline_package_page(context['offline_path'])
        from UI.main.portable_project_dialog import package_page
        return package_page(owner)
    if key in ('svg', 'pdf'):
        from UI.main.drawing_from_design import drawing_page
        return drawing_page(owner, key)
    if key == 'circular_csv':
        from UI.main.drawing_table_csv_dialog import circular_table_page
        return circular_table_page(owner)
    if key in ('flat_dxf', 'bend_csv'):
        from UI.main.sheet_flat_pattern_dialog import flat_export_page
        return flat_export_page(owner, as_table=key == 'bend_csv')
    if key in ('parts_csv', 'parameters_csv'):
        from UI.main.export_tables import table_page
        return table_page(owner, key)
    raise ValueError('Unknown export format.')


def _label(text=''):
    label = W.QLabel(text)
    label.setTextFormat(QtCore.Qt.PlainText)
    label.setWordWrap(True)
    return label


def _default_directory():
    folder = QtCore.QStandardPaths.writableLocation(QtCore.QStandardPaths.DocumentsLocation)
    return Path(folder) if folder and Path(folder).is_dir() else Path.home()


class ExportDialog(W.QDialog):
    """Modal so a folder browser never leaves a live model edit underneath."""

    def __init__(self, owner, initial='f3d', **context):
        super().__init__(context.get('parent') or owner.window)
        self.owner, self.context = owner, context
        self.tr_text = tr = partial(dialog_text, owner)
        host = owner.window or self.parentWidget() or self
        self.setFont(host.font())
        self.setObjectName('exportDialog')
        self.setWindowTitle(tr('Export'))
        self.setWindowFlag(QtCore.Qt.WindowContextHelpButtonHint, False)
        self.setModal(True)
        self.page = None
        self.error = ''
        self.destination = None
        document = getattr(getattr(owner, 'documents', None), 'current', None)
        path = getattr(document, 'path', None)
        source = Path(path) if isinstance(path, (str, Path)) and path else None
        self.directory = source.parent if source and source.is_absolute() else _default_directory()
        title = getattr(document, 'title', None)
        self.stem = source.stem if source else (tr(title) if isinstance(title, str) else 'FluentCAD')
        self.source = self._source()
        self._suggestion = ''
        self._location = ''

        layout = W.QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        body = W.QVBoxLayout()
        body.setContentsMargins(20, 16, 20, 16)
        body.setSpacing(16)
        layout.addLayout(body, 1)
        form = self._destination_form = W.QGridLayout()
        form.setColumnStretch(1, 1)
        form.setHorizontalSpacing(12)
        form.setVerticalSpacing(10)
        body.addLayout(form)

        destination = W.QLabel(tr('Destination'))
        destination.setObjectName('settingsSection')
        form.addWidget(destination, 0, 0, 1, 3)

        def field(row, caption, control, identity, span):
            label = W.QLabel(tr(caption))
            label.setBuddy(control)
            control.setObjectName(identity)
            control.setAccessibleName(label.text())
            control.setMinimumHeight(30)
            form.addWidget(label, row, 0)
            form.addWidget(control, row, 1, 1, span)
            return label

        self.format = W.QComboBox()
        self.format.setSizeAdjustPolicy(W.QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.format.setMinimumContentsLength(12)
        rows = (self.screen().availableGeometry().height() - 70) // (self.fontMetrics().height() + 10)
        self.format.setMaxVisibleItems(max(6, min(18, rows)))
        self.format_label = field(1, 'Format', self.format, 'exportFormat', 2)
        self.formats = context.get('formats', FORMATS)
        for key, (title, *extensions) in self.formats.items():
            if context.get('history_preview') is not None and key != 'dxf':
                continue
            suffix = ' (' + ', '.join('*' + ext for ext in extensions) + ')' if extensions else ''
            self.format.addItem(tr(title) + suffix, key)
        self.format.setCurrentIndex(self.format.findData(initial))
        self.format.setEnabled(self.format.count() > 1)
        self.name = W.QLineEdit()
        self.name_label = field(2, 'File name', self.name, 'exportName', 2)
        self.extension = W.QLabel()
        self.extension.setObjectName('exportExtension')
        self.extension.setAlignment(QtCore.Qt.AlignCenter)
        self.extension.setAttribute(QtCore.Qt.WA_TransparentForMouseEvents)
        suffix_layout = W.QHBoxLayout(self.name)
        suffix_layout.setContentsMargins(0, 0, 10, 0)
        suffix_layout.addStretch()
        suffix_layout.addWidget(self.extension)
        self.folder = W.QLineEdit()
        self.folder_label = field(3, 'Local folder', self.folder, 'exportFolder', 1)
        self.browse = W.QPushButton(tr('Browse…'))
        self.browse.setObjectName('exportBrowse')
        self.browse.setAccessibleName(tr('Choose export folder'))
        self.browse.setMinimumHeight(30)
        self.browse.setAutoDefault(False)
        self.browse.setIcon(chrome_icon('folder', self.palette()))
        form.addWidget(self.browse, 3, 2)
        self.browse.clicked.connect(self._browse)

        self.options = W.QGroupBox()
        self.options.setAccessibleName(tr('Format options'))
        self.options.setObjectName('exportOptions')
        box = W.QVBoxLayout(self.options)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(10)
        self._options_title = W.QLabel(tr('Format options'))
        self._options_title.setObjectName('settingsSection')
        box.addWidget(self._options_title)
        self.scroll = W.QScrollArea()
        self.scroll.setObjectName('exportScroll')
        self.scroll.setFrameShape(W.QFrame.NoFrame)
        self.scroll.setWidgetResizable(True)
        self.scroll.setSizePolicy(W.QSizePolicy.Expanding, W.QSizePolicy.Expanding)
        box.addWidget(self.scroll)
        body.addWidget(self.options, 1)
        self.message = _label()
        self.message.setObjectName('exportValidation')
        self._invalid_field = None
        self.buttons = W.QDialogButtonBox(W.QDialogButtonBox.Cancel)
        self.cancel = self.buttons.button(W.QDialogButtonBox.Cancel)
        self.cancel.setText(tr('Cancel'))
        self.cancel.setAutoDefault(False)
        self.export = self.buttons.addButton(tr('Export'), W.QDialogButtonBox.AcceptRole)
        self.export.setObjectName('exportConfirm')
        self.export.setDefault(True)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(footer(self.buttons, self.export, self.message))
        self.setStyleSheet(dialog_style(host) + """
            QDialog#exportDialog {background: palette(base);}
            QLineEdit#exportName, QLineEdit#exportFolder, QComboBox#exportFormat {padding-left: 7px; border-radius: 3px;}
            QGroupBox#exportOptions {border: none; margin: 0; padding: 0;}
            QLabel#exportExtension {color: palette(placeholder-text); padding-left: 8px; border-left: 1px solid palette(mid);}
            QPushButton#exportBrowse {border-radius: 3px;}
            QScrollArea#exportScroll, QScrollArea#exportScroll > QWidget > QWidget {background: transparent;}
        """)
        self.name.textChanged.connect(self._validate)
        self.folder.textChanged.connect(self._validate)
        self.format.currentIndexChanged.connect(self._change_format)
        self._change_format()
        if self.name.isHidden():
            self.folder.setFocus()
        else:
            self.name.selectAll()
            self.name.setFocus()

    def _source(self):
        manager = getattr(self.owner, 'action_manager', None)
        return (getattr(getattr(self.owner, 'documents', None), 'current', None), manager,
                getattr(manager, 'parametric_graph', None), getattr(manager, 'current_part', None))

    def _browse(self):
        path = W.QFileDialog.getExistingDirectory(self, self.tr_text('Choose export folder'), self.folder.text())
        if path:
            self.folder.setText(QtCore.QDir.toNativeSeparators(path))

    def dispose(self):
        self._dispose_page()
        # Break references to the parent window before deferred Qt destruction.
        self.owner = None
        self.context.clear()
        self.tr_text = str
        self.source = ()
        self.deleteLater()

    def _dispose_page(self):
        if self.page and self.page.ready:
            self.page.ready.removeEventFilter(self)
        self.page = None
        # QScrollArea owns its current widget and destroys it on replacement.
        # Keep the last page parented until the dialog itself is destroyed.
        if (widget := self.scroll.widget()) is not None:
            if isinstance(widget, W.QDialog):
                widget.removeEventFilter(self)
                # Closes the independent mesh preview renderer, if any.
                widget.reject()

    def _change_format(self):
        self._dispose_page()
        key = self.format.currentData()
        tr = self.tr_text
        job = self._folder_only = key == 'f3z' and 'formats' not in self.context
        self.format.setToolTip(self.format.currentText())
        self.name.setVisible(not job)
        self.name_label.setVisible(not job)
        self.extension.setVisible(not job)
        self.export.setText(tr('Prepare') if job else tr('Export'))
        self.error = ''
        try:
            if key not in self.formats:
                raise ValueError('Unknown export format.')
            if any(a is not b for a, b in zip(self.source, self._source(), strict=True)):
                raise ValueError('The source changed. Reopen Export.')
            if 'formats' in self.context:
                # The source has already been selected in an analysis panel or
                # Fusion Team. Only offer the formats that source can provide.
                self.page = ExportPage(W.QWidget(), lambda _: True, suggested_name=self.context['stem'])
                W.QVBoxLayout(self.page.widget)
                self.options.hide()
            else:
                self.page = _make_page(self.owner, key, self.context)
        except (ValueError, RuntimeError, OSError) as exc:
            self.error = tr(str(exc))
        if self.page:
            content = self.page.widget
            content.setParent(self.scroll, QtCore.Qt.Widget)
            content.layout().setContentsMargins(0, 0, 4, 0)
            for form in content.findChildren(W.QFormLayout):
                form.setRowWrapPolicy(W.QFormLayout.WrapLongRows)
            for table in content.findChildren(W.QTableWidget):
                # The original standalone table was sized before inheriting the
                # window's font and header padding. Recompute it in this host.
                table.horizontalHeader().setSectionResizeMode(W.QHeaderView.ResizeToContents)
                table.verticalHeader().setSectionResizeMode(W.QHeaderView.ResizeToContents)
                table.setHorizontalScrollMode(W.QAbstractItemView.ScrollPerPixel)
            for box in content.findChildren(W.QDialogButtonBox):
                box.hide()
            for button in content.findChildren(W.QPushButton):
                button.setAutoDefault(False)
                button.setDefault(False)
            if isinstance(content, W.QDialog):
                content.installEventFilter(self)
            if self.page.ready:
                self.page.ready.installEventFilter(self)
        else:
            content = _label(self.error or tr('Finish the active operation first.'))
            content.setAlignment(QtCore.Qt.AlignTop | QtCore.Qt.AlignLeft)
        self.scroll.setWidget(content)
        content.setAutoFillBackground(False)
        content.show()
        suggestion = (self.page and self.page.suggested_name) or self.stem
        suggestion = _INVALID.sub('_', suggestion).strip(' .')[:180] or 'FluentCAD'
        if self.name.text() == self._suggestion:
            self.name.setText(suggestion)
        elif not job and key in self.formats:
            ext = Path(self.name.text()).suffix.casefold()
            if ext in _SUFFIXES and ext not in self.formats[key][1:]:
                self.name.setText(self.name.text()[:-len(ext)])
        self._suggestion = suggestion
        location = str((self.page and self.page.directory) or self.directory)
        if self.folder.text() == self._location:
            self.folder.setText(location)
        self._location = location
        self.scroll.verticalScrollBar().setValue(0)
        self.scroll.horizontalScrollBar().setValue(0)
        self._validate()
        self._fit_options()

    def _fit_options(self):
        screen = self.screen().availableGeometry()
        width = min(max(self.width() if self.isVisible() else 610, self.fontMetrics().averageCharWidth() * 66),
                    screen.width() - 32)
        self.ensurePolished()
        self.layout().activate()
        # QScrollArea caches its previous page's size hint until the next
        # layout pass. Its minimum is independent of the selected format.
        preferred = self.layout().minimumSize().height()
        form = self._destination_form
        preferred += form.sizeHint().height() - form.minimumSize().height()
        if not self.options.isHidden():
            widget = self.scroll.widget()
            height = widget.heightForWidth(width - 48) if widget.hasHeightForWidth() else widget.sizeHint().height()
            preferred += max(0, height + 6 - self.scroll.minimumSizeHint().height())
        center = self.frameGeometry().center()
        self.resize(width, min(preferred, screen.height() - 64))
        if self.isVisible():
            frame = self.frameGeometry()
            frame.moveCenter(center)
            x = max(screen.left(), min(frame.left(), screen.right() - frame.width()))
            y = max(screen.top(), min(frame.top(), screen.bottom() - frame.height()))
            self.move(x, y)

    def eventFilter(self, watched, event):
        if event.type() == QtCore.QEvent.EnabledChange and self.page and watched is self.page.ready:
            self._validate()
        if event.type() == QtCore.QEvent.KeyPress and self.page and watched is self.page.widget:
            if event.key() in (QtCore.Qt.Key_Escape, QtCore.Qt.Key_Return, QtCore.Qt.Key_Enter):
                self.keyPressEvent(event)
                return True
        return super().eventFilter(watched, event)

    def _target(self):
        key = self.format.currentData()
        if key not in self.formats:
            raise _DestinationError(self.format, 'Unknown export format.')
        filename = None if self._folder_only else self._filename(key)
        folder = Path(self.folder.text())
        if self.page and self.page.restrict_directory and folder != self.page.directory:
            raise _DestinationError(self.folder, 'Choose the offline project folder.')
        if not folder.is_absolute() or not folder.is_dir():
            raise _DestinationError(self.folder, 'Choose an existing folder with an absolute path.')
        if filename and (folder / filename).is_dir():
            raise _DestinationError(self.name, 'A folder already has this name. Choose another file name.')
        return folder / filename if filename else folder

    def _filename(self, key):
        name = self.name.text()
        extensions = self.formats[key][1:]
        ext = Path(name).suffix.casefold()
        suffix = '' if not extensions or ext in extensions else extensions[0]
        if (not name.strip(' .') or name.endswith((' ', '.')) or _INVALID.search(name)
                or _DEVICE.match(name) or name.casefold() in _SUFFIXES
                or len((name + suffix).encode('utf-16-le', errors='surrogatepass')) > 255 * 2):
            raise _DestinationError(self.name, 'Enter a valid file name without a folder.')
        if suffix and ext in _SUFFIXES:
            raise _DestinationError(self.name, 'The extension does not match the selected format.')
        return name + suffix

    def _validate(self):
        self._invalid_field = None
        try:
            self.destination = self._target()
            message = ''
        except (_DestinationError, OSError) as exc:
            self.destination = None
            self._invalid_field = getattr(exc, 'field', self.folder)
            message = self.tr_text(str(exc) if isinstance(exc, _DestinationError) else 'The export directory is unavailable.')
        output = ''
        if not self._folder_only and self._invalid_field in (None, self.folder):
            output = self.destination.name if self.destination else self._filename(self.format.currentData())
        suffix = output[len(self.name.text()):]
        self.extension.setText(suffix)
        self.extension.setVisible(bool(suffix))
        self.name.setTextMargins(0, 0, self.extension.sizeHint().width() + 14 if suffix else 0, 0)
        self.folder.setToolTip(self.folder.text())
        for field in (self.name, self.folder):
            mark_invalid(field, self._invalid_field is field)
            field.setAccessibleDescription(message if field is self._invalid_field else '')
        if output:
            self.name.setAccessibleDescription(self.tr_text('Output file') + ' ' + output)
        self.message.setText(message)
        self.message.setVisible(bool(message))
        ready = self.page and (self.page.ready is None or self.page.ready.isEnabled())
        self.export.setEnabled(bool(self.destination and ready))

    def accept(self):
        self._validate()
        if self.export.isEnabled():
            super().accept()
        elif self._invalid_field is not None:
            self._invalid_field.setFocus()


def export_file(owner, initial=None, **context):
    dialog = ExportDialog(owner, initial or 'f3d', **context)
    try:
        # A specific command with an invalid source reports its original
        # precondition. File > Export remains usable even on an empty design.
        if initial and dialog.page is None:
            panel = context.get('offline_panel') or getattr(owner, 'data_panel', None)
            if initial == 'fcadpack' and panel and getattr(panel, 'project_offline', False):
                panel.warn(dialog.tr_text('Export Updated Offline Package…'), dialog.error)
            elif hasattr(owner, 'report_status'):
                owner.report_status(dialog.error)
            else:
                owner.window.statusBar().showMessage(dialog.error, 5000)
            return False
        if dialog.exec() != W.QDialog.Accepted or not dialog.page or not dialog.destination:
            return False
        return dialog.page.publish(dialog.destination)
    finally:
        dialog.dispose()


def reviewed_destination(owner, title, filename, *, parent=None):
    """Use the same destination fields for a report prepared in an analysis tool."""
    path = Path(filename)
    formats = {'reviewed': (title, path.suffix)}
    return select_destination(owner, path.stem, formats, parent=parent)


def select_destination(owner, stem, formats, *, parent=None):
    """Choose one of the source's file types, without preparing a local export."""
    dialog = ExportDialog(owner, next(iter(formats)), parent=parent, formats=formats, stem=stem)
    try:
        if dialog.exec() == W.QDialog.Accepted:
            return dialog.destination
    finally:
        dialog.dispose()
