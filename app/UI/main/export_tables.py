"""Read-only copies of project tables with a final source and target check."""
import csv
from io import StringIO

from PySide6 import QtCore, QtWidgets as W

from UI.main.export_dialog import ExportPage
from UI.main.export_overwrite_review import review_export_targets
from UI.main.external_component_commands import _document_context, _translate
from UI.main.parts_list import PartsListDialog, export_parts_list
from UI.model.parameter_csv import encode_parameter_csv
from UI.model.parts_list import assembly_parts_list


def save_parameters(target, data, check):
    file = QtCore.QSaveFile(str(target))
    file.setDirectWriteFallback(False)
    if not file.open(QtCore.QIODevice.WriteOnly):
        raise OSError(file.errorString())
    try:
        if file.write(data) != len(data):
            raise OSError(file.errorString())
        check()
        if not file.commit():
            raise OSError(file.errorString())
    finally:
        if file.isOpen():
            file.cancelWriting()


def table_page(owner, key):
    tr = _translate(owner)
    manager = owner.action_manager
    source = _document_context(owner)
    _, graph, part = source
    if not owner._direct_model_allowed() or (graph and graph.latest_solid is not part):
        raise ValueError('Finish the active operation first.')
    parts = key == 'parts_csv'
    if parts:
        listing = assembly_parts_list(graph, part)
        if not listing.rows:
            raise ValueError('No active components. Create a component to add it to the parts list.')
        panel = PartsListDialog(listing, owner.window, translate=tr)
        panel.table.horizontalHeader().setSectionResizeMode(W.QHeaderView.ResizeToContents)
        title = 'Export Parts List'
    else:
        if not graph or not graph.parameters:
            raise ValueError('Create user parameters first.')
        data = encode_parameter_csv(graph.parameters)
        headers, *rows = csv.reader(StringIO(data.decode('utf-8-sig')))
        panel = W.QWidget()
        table = W.QTableWidget(len(rows), len(headers))
        table.setAccessibleName(tr('User parameters'))
        table.setHorizontalHeaderLabels([tr(label) for label in headers])
        table.setEditTriggers(W.QAbstractItemView.NoEditTriggers)
        for i, row in enumerate(rows):
            for j, value in enumerate(row):
                table.setItem(i, j, W.QTableWidgetItem(value))
        table.resizeColumnsToContents()
        W.QVBoxLayout(panel).addWidget(table)
        title = 'Export User Parameters'

    def verify():
        if (owner.action_manager is not manager or not owner._direct_model_allowed()
                or any(old is not new for old, new in zip(source, _document_context(owner), strict=True))
                or (assembly_parts_list(graph, part) != listing if parts else
                    encode_parameter_csv(graph.parameters) != data)):
            raise ValueError('The table changed. Review it again before exporting.')

    def publish(path):
        try:
            verify()
            unchanged = review_export_targets(owner, [path], identity=key + 'Overwrite', title=title,
                                              prompt='Replace the selected CSV file?', translate=tr)
            if unchanged is None:
                return False

            def check():
                verify()
                unchanged()

            if parts:
                export_parts_list(path, listing.rows, before_commit=check)
            else:
                save_parameters(path, data, check)
            owner.report_status(tr('Table exported: {name}').format(name=path.name))
            return True
        except (OSError, ValueError, RuntimeError) as error:
            owner.report_status(tr(str(error)))
            return False

    return ExportPage(panel, publish)
