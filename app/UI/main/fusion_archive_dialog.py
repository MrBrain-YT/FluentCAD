"""Review the model and prepare a script to run in a signed-in Autodesk Fusion."""

from PySide6 import QtCore, QtWidgets

from UI.main.panel_inputs import run_viewport_tool, viewport_notice
from UI.model.fusion_archive import archive_plan, prepare_fusion_archive


def _label(text):
    label = QtWidgets.QLabel(text)
    label.setTextFormat(QtCore.Qt.PlainText)
    label.setWordWrap(True)
    return label


class FusionArchiveDialog(QtWidgets.QDialog):
    operation_panel_preferred_width = 400

    def __init__(self, body_count, part_count, parent=None, *, occurrence_count=None, russian=False):
        super().__init__(parent)
        self.setObjectName('fusionArchiveDialog')
        self.setWindowTitle('Архив Autodesk Fusion' if russian else 'Autodesk Fusion Archive')
        layout = QtWidgets.QVBoxLayout(self)
        self.format = QtWidgets.QComboBox()
        self.format.setAccessibleName('Формат архива' if russian else 'Archive format')
        self.format.addItem('F3D · Один документ' if russian else 'F3D · Single design', 'f3d')
        self.format.addItem('F3Z · Внешние ссылки' if russian else 'F3Z · External references', 'f3z')
        layout.addWidget(self.format)
        layout.addWidget(_label(
            f'Все твёрдые тела, включая скрытые ({body_count}). Передаются через STEP в мм, '
            'без истории, эскизов, поверхностей и сеток.' if russian else
            f'All solid bodies, including hidden ones ({body_count}). STEP in mm, '
            'without history, sketches, surface bodies or meshes.'))
        layout.addWidget(_label(
            'FluentCAD запишет локальное задание. Запустите скрипт вручную после входа в Autodesk Fusion.'
            if russian else
            'FluentCAD prepares local files. Sign in to Autodesk Fusion and run the script there.'))
        self.single = _label(
            'Скрипт предложит выбрать новый локальный файл F3D. Облачное сохранение не требуется.'
            if russian else
            'The script prompts for a new local F3D file. No cloud save is required.')
        layout.addWidget(self.single)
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
        self.prepare = self.buttons.addButton('Подготовить' if russian else 'Prepare',
                                              QtWidgets.QDialogButtonBox.AcceptRole)
        layout.addWidget(self.buttons)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        self.format.currentIndexChanged.connect(self._sync)
        self.consent.toggled.connect(self._sync)
        self._sync()

    def _sync(self):
        distributed = self.format.currentData() == 'f3z'
        if not distributed:
            self.consent.setChecked(False)
        self.consent.setVisible(distributed)
        self.distributed.setVisible(distributed)
        self.single.setVisible(not distributed)
        self.prepare.setEnabled(not distributed or self.consent.isChecked())

    def accept(self):
        if self.prepare.isEnabled():
            super().accept()


def _show_instructions(owner, folder, distributed, russian):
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
    if distributed:
        layout.addWidget(_label('После входа в Fusion откройте папку проекта в Data Panel.' if russian else
                                'After signing in to Fusion, open the destination folder in the Data Panel.'))
    layout.addWidget(_label(
        'В рабочей области Design откройте Utilities → Add-Ins → Scripts and Add-Ins. '
        'Нажмите + → Script or add-in from device, выберите папку выше и нажмите Run.'
        if russian else
        'In the Design workspace open Utilities → Add-Ins → Scripts and Add-Ins. '
        'Choose + → Script or add-in from device, select the folder above and click Run.'))
    if distributed:
        layout.addWidget(_label('Проверьте папку, подтвердите загрузку и дождитесь сборки. '
                                'Затем выберите File → Export → Fusion Archive (*.f3z).' if russian else
                                'Verify the folder and confirm the upload. Once the assembly is ready, '
                                'use File → Export → Fusion Archive (*.f3z).'))
    else:
        layout.addWidget(_label('Выберите новый файл .f3d в окне Fusion.' if russian else
                                'Choose a new .f3d file in Fusion.'))
    buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok)
    buttons.accepted.connect(panel.accept)
    layout.addWidget(buttons)
    try:
        run_viewport_tool(owner, panel)
    finally:
        panel.deleteLater()


def export_fusion_archive(owner):
    """Return True for a published local job. Only Fusion can produce the archive."""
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
    if not plan.body_count:
        return notify('Create a solid body first.')

    def verify():
        if (owner.action_manager is not manager or manager.current_part is not part or busy()
                or getattr(manager, 'parametric_graph', None) is not graph
                or getattr(getattr(owner, 'documents', None), 'current', None) is not document
                or archive_plan(part, graph) != plan):
            raise ValueError('Модель изменилась. Откройте диалог архива заново.' if russian else
                             'The model changed. Reopen Autodesk Fusion Archive.')

    dialog = FusionArchiveDialog(plan.body_count, len(plan.parts), owner.window, russian=russian,
                                 occurrence_count=sum(node.part is not None for node in plan.occurrences))
    try:
        if run_viewport_tool(owner, dialog) != QtWidgets.QDialog.Accepted:
            return False
        verify()
        format_name = dialog.format.currentData()
        consent = dialog.consent.isChecked()
        if format_name == 'f3z' and not consent:
            return False
        directory = QtWidgets.QFileDialog.getExistingDirectory(
            owner.window, 'Где создать папку скрипта Fusion?' if russian else 'Choose a location for the Fusion script')
        if not directory:
            return False
        verify()
        folder = prepare_fusion_archive(part, directory, format_name, graph=graph, cloud_consent=consent,
                                        russian=russian, verify_source=verify)
    except (OSError, RuntimeError, ValueError) as error:
        return notify(error)
    finally:
        dialog.deleteLater()
    _show_instructions(owner, folder, format_name == 'f3z', russian)
    return True
