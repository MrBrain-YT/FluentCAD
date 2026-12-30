"""Export a local F3D file or prepare a distributed F3Z archive."""

from pathlib import Path

from PySide6 import QtCore, QtWidgets

from UI.main.export_overwrite_review import review_export_targets
from UI.main.panel_inputs import run_viewport_tool, viewport_notice
from UI.model.fusion_archive import archive_plan, prepare_fusion_archive


def _label(text):
    label = QtWidgets.QLabel(text)
    label.setTextFormat(QtCore.Qt.PlainText)
    label.setWordWrap(True)
    return label


class FusionArchiveDialog(QtWidgets.QDialog):
    operation_panel_preferred_width = 400

    def __init__(self, body_count, part_count, parent=None, *, occurrence_count=None, russian=False,
                 has_history=False):
        super().__init__(parent)
        self.setObjectName('fusionArchiveDialog')
        self.setWindowTitle('Архив Autodesk Fusion' if russian else 'Autodesk Fusion Archive')
        layout = QtWidgets.QVBoxLayout(self)
        self.format = QtWidgets.QComboBox()
        self.format.setAccessibleName('Формат архива' if russian else 'Archive format')
        self.format.addItem('F3D · Один документ' if russian else 'F3D · Single design', 'f3d')
        self.format.addItem('F3Z · Внешние ссылки' if russian else 'F3Z · External references', 'f3z')
        layout.addWidget(self.format)
        self.history = QtWidgets.QRadioButton('Редактируемая история' if russian else 'Editable history')
        self.base = QtWidgets.QRadioButton('Базовое тело' if russian else 'Base body')
        layout.addWidget(self.history)
        layout.addWidget(self.base)
        has_history = has_history or not body_count
        self.history.setEnabled(has_history)
        self.base.setEnabled(bool(body_count))
        self.history.setChecked(has_history)
        self.base.setChecked(not has_history)
        self.history_info = _label(
            'FluentCAD сохранит поддерживаемые эскизы и операции в локальном файле .f3d. '
            'Устанавливать Fusion не требуется.' if russian else
            'FluentCAD saves supported sketches and features in a local .f3d file. '
            'Fusion does not need to be installed.')
        layout.addWidget(self.history_info)
        self.single = _label(
            f'Все твёрдые тела, включая скрытые ({body_count}), сохранятся в одном локальном файле .f3d. '
            'Копии станут независимыми телами. История, эскизы, отдельные поверхности и сетки не переносятся.'
            if russian else
            f'All solid bodies, including hidden ones ({body_count}), will be saved in one local .f3d file. '
            'Copies become independent solids. History, sketches, surface bodies and meshes are excluded.')
        layout.addWidget(self.single)
        self.scope = _label(
            f'Все твёрдые тела, включая скрытые ({body_count}). Передаются через STEP в мм, '
            'без истории, эскизов, поверхностей и сеток.' if russian else
            f'All solid bodies, including hidden ones ({body_count}). STEP in mm, '
            'without history, sketches, surface bodies or meshes.')
        layout.addWidget(self.scope)
        self.script = _label(
            'FluentCAD запишет локальное задание. Запустите скрипт вручную после входа в Autodesk Fusion.'
            if russian else
            'FluentCAD prepares local files. Sign in to Autodesk Fusion and run the script there.')
        layout.addWidget(self.script)
        if occurrence_count is None:
            occurrence_count = part_count
        self.distributed = _label(
            f'В облаке Autodesk останутся сборка и детали ({part_count}) с именами компонентов. '
            f'Внешних вхождений — {occurrence_count}. Связанные копии используют общую деталь. '
            'Папку подтвердите в Fusion. '
            'Для F3Z завершите экспорт через File → Export в Fusion.' if russian else
            f'An assembly and {part_count} linked designs including component names will remain in Autodesk cloud storage. '
            f'{occurrence_count} external occurrences. Linked copies share one design. '
            'Confirm the folder in Fusion and finish F3Z with File → Export there.')
        layout.addWidget(self.distributed)
        self.consent = QtWidgets.QCheckBox('Разрешаю загрузку\nв облако Autodesk' if russian else
                                           'I agree to cloud storage')
        layout.addWidget(self.consent)
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Cancel)
        self.export_text = 'Экспорт' if russian else 'Export'
        self.prepare_text = 'Подготовить' if russian else 'Prepare'
        self.prepare = self.buttons.addButton(self.export_text, QtWidgets.QDialogButtonBox.AcceptRole)
        layout.addWidget(self.buttons)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        self.format.currentIndexChanged.connect(self._sync)
        self.history.toggled.connect(self._sync)
        self.consent.toggled.connect(self._sync)
        if not body_count:
            self.format.removeItem(self.format.findData('f3z'))
        self._sync()

    def _sync(self):
        distributed = self.format.currentData() == 'f3z'
        if not distributed:
            self.consent.setChecked(False)
        for widget in (self.scope, self.script, self.distributed, self.consent):
            widget.setVisible(distributed)
        self.history.setVisible(not distributed)
        self.base.setVisible(not distributed)
        self.single.setVisible(not distributed and self.base.isChecked())
        self.history_info.setVisible(not distributed and self.history.isChecked())
        self.prepare.setText(self.prepare_text if distributed else self.export_text)
        self.prepare.setEnabled(not distributed or self.consent.isChecked())

    def accept(self):
        if self.prepare.isEnabled():
            super().accept()


def _save_f3d(owner, part, graph, verify, russian, *, history=False):
    title = 'Экспорт F3D' if russian else 'Export F3D'
    filename, _ = QtWidgets.QFileDialog.getSaveFileName(
        owner.window, title, 'FluentCAD.f3d', 'Autodesk Fusion (*.f3d)',
        options=QtWidgets.QFileDialog.DontConfirmOverwrite)
    if not filename:
        return False
    verify()
    target = Path(filename).absolute()
    if target.suffix.casefold() != '.f3d':
        target = target.with_suffix('.f3d')
    unchanged = review_export_targets(
        owner, (target,), identity='fusionF3DOverwriteReview', title=title,
        prompt='Заменить существующий файл F3D?' if russian else 'Replace the existing F3D file?',
        translate=lambda text: 'Заменить' if russian and text == 'Replace' else text)
    if unchanged is None:
        return False

    def before_replace():
        verify()
        unchanged()

    if history:
        from UI.model.f3d_history_writer import export_history_f3d as write_f3d
    else:
        from UI.model.fusion_f3d import export_f3d as write_f3d

    before_replace()
    QtWidgets.QApplication.setOverrideCursor(QtCore.Qt.WaitCursor)
    try:
        saved = write_f3d(part, target, graph=graph, russian=russian, verify_source=before_replace)
    finally:
        QtWidgets.QApplication.restoreOverrideCursor()
    message = f'Файл {saved.name} сохранён.' if russian else f'Saved {saved.name}.'
    if hasattr(owner, 'report_status'):
        owner.report_status(message)
    else:
        owner.window.statusBar().showMessage(message, 5000)
    return True


def _show_instructions(owner, folder, russian):
    panel = QtWidgets.QDialog(owner.window)
    panel.operation_panel_preferred_width = FusionArchiveDialog.operation_panel_preferred_width
    panel.setObjectName('fusionArchiveInstructions')
    panel.setWindowTitle('Задание Fusion готово' if russian else 'Fusion script ready')
    layout = QtWidgets.QVBoxLayout(panel)
    layout.addWidget(_label('Архив ещё не создан. Для запуска скрипта скопируйте путь к папке.' if russian else
                            'The archive is still pending. Copy the folder path to run the script.'))
    path = QtWidgets.QLineEdit(str(folder))
    path.setReadOnly(True)
    path.setAccessibleName('Папка скрипта' if russian else 'Script folder')
    layout.addWidget(path)
    copy = QtWidgets.QPushButton('Копировать путь' if russian else 'Copy path')
    copy.clicked.connect(lambda: QtWidgets.QApplication.clipboard().setText(str(folder)))
    layout.addWidget(copy)
    layout.addWidget(_label('После входа в Fusion откройте папку проекта в Data Panel.' if russian else
                            'After signing in to Fusion, open the destination folder in the Data Panel.'))
    layout.addWidget(_label(
        'В рабочей области Design откройте Utilities → Add-Ins → Scripts and Add-Ins. '
        'Нажмите + → Script or add-in from device, выберите папку выше и нажмите Run.'
        if russian else
        'In the Design workspace open Utilities → Add-Ins → Scripts and Add-Ins. '
        'Choose + → Script or add-in from device, select the folder above and click Run.'))
    layout.addWidget(_label('Проверьте папку, подтвердите загрузку и дождитесь сборки. '
                            'Затем выберите File → Export → Fusion Archive (*.f3z).' if russian else
                            'Verify the folder and confirm the upload. Once the assembly is ready, '
                            'use File → Export → Fusion Archive (*.f3z).'))
    buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok)
    buttons.accepted.connect(panel.accept)
    layout.addWidget(buttons)
    try:
        run_viewport_tool(owner, panel)
    finally:
        panel.deleteLater()


def export_fusion_archive(owner):
    """Return True after saving the file or preparing an explicit Fusion job."""
    manager = owner.action_manager
    part = manager.current_part
    graph = getattr(manager, 'parametric_graph', None)
    document = getattr(getattr(owner, 'documents', None), 'current', None)
    russian = getattr(getattr(owner, 'shell_language', None), 'locale', '') == 'Russian'

    def notify(reason):
        viewport_notice(owner, 'Autodesk Fusion', str(reason), warning=True)
        return False

    def busy():
        return (manager.interaction_locked or manager.sketch_editing
                or getattr(manager, 'selecting_sketch_plane', False) or getattr(manager, 'pending_sketch', False))

    if busy():
        return notify('Finish the active operation first.')
    try:
        plan = archive_plan(part, graph)
    except (RuntimeError, ValueError) as error:
        return notify(error)
    features = graph.features if graph is not None else ()
    parameters = graph.parameters if features else None
    if not plan.body_count and not (graph is not None and graph.latest_solid is None and any(
            step.kind in ('planar_sketch', 'rectangle_sketch') and step.id in graph.results
            for step in features)):
        return notify('Завершите эскиз или создайте тело.' if russian else
                      'Finish a sketch or create a solid body first.')

    def verify():
        if (owner.action_manager is not manager or manager.current_part is not part or busy()
                or getattr(manager, 'parametric_graph', None) is not graph
                or getattr(getattr(owner, 'documents', None), 'current', None) is not document
                or (history and (graph.features != features or graph.parameters != parameters))
                or archive_plan(part, graph) != plan):
            raise ValueError('Модель изменилась. Откройте диалог архива заново.' if russian else
                             'The model changed. Reopen Autodesk Fusion Archive.')

    dialog = FusionArchiveDialog(plan.body_count, len(plan.parts), owner.window, russian=russian,
                                 has_history=bool(features),
                                 occurrence_count=sum(node.part is not None for node in plan.occurrences))
    try:
        if run_viewport_tool(owner, dialog) != QtWidgets.QDialog.Accepted:
            return False
        single = dialog.format.currentData() == 'f3d'
        history = single and dialog.history.isChecked()
        verify()
        if single:
            return _save_f3d(owner, part, graph, verify, russian, history=history)
        if not dialog.consent.isChecked():
            return False
        directory = QtWidgets.QFileDialog.getExistingDirectory(
            owner.window, 'Где создать папку скрипта Fusion?' if russian else 'Choose a location for the Fusion script')
        if not directory:
            return False
        verify()
        folder = prepare_fusion_archive(part, directory, 'f3z', graph=graph, cloud_consent=True,
                                        russian=russian, verify_source=verify)
    except (OSError, RuntimeError, ValueError) as error:
        return notify(error)
    finally:
        dialog.deleteLater()
    _show_instructions(owner, folder, russian)
    return True
