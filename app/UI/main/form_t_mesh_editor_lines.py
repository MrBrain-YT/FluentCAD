"""Submit interdependent T-mesh segments as one replacement."""

from math import isfinite

from PySide6 import QtWidgets

from UI.main.form_t_mesh_editor import knot_at_percent
from UI.main.panel_inputs import run_viewport_tool


def edit_segment_table(owner, panel, args, current, verify):
    from UI.model.form_plane_t_mesh import edit_t_mesh_segments

    text = panel.caption
    dialog = QtWidgets.QDialog(owner.window)
    dialog.setObjectName('tMeshLinesTool')
    dialog.setWindowTitle(text('Edit knot lines', 'Изменить узловые линии'))
    dialog.operation_panel_preferred_width = 410
    layout = QtWidgets.QVBoxLayout(dialog)
    note = QtWidgets.QLabel(text(
        'Enter percentages. Apply all rows together when a line ends on another new line.',
        'Задайте значения в процентах. Если линия заканчивается на другой новой линии, примените все строки вместе.'))
    note.setWordWrap(True)
    layout.addWidget(note)
    table = QtWidgets.QTableWidget(0, 4)
    table.setObjectName('tMeshLines')
    table.setHorizontalHeaderLabels(['U / V', text('At %', 'Узел %'), text('From %', 'От %'), text('To %', 'До %')])
    table.horizontalHeader().setSectionResizeMode(QtWidgets.QHeaderView.Stretch)
    table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
    table.setMinimumHeight(190)
    layout.addWidget(table)
    actions = QtWidgets.QHBoxLayout()
    add = QtWidgets.QPushButton(text('Add row', 'Добавить строку'))
    remove = QtWidgets.QPushButton(text('Delete rows', 'Удалить строки'))
    repair = QtWidgets.QPushButton(text('Repair lines', 'Исправить линии'))
    for button, key in ((add, 'addTMeshRow'), (remove, 'removeTMeshRows'), (repair, 'repairTMeshRows')):
        button.setAutoDefault(False)
        button.setObjectName(key)
        actions.addWidget(button)
    layout.addLayout(actions)
    status = QtWidgets.QLabel()
    status.setObjectName('tMeshLinesStatus')
    status.setWordWrap(True)
    layout.addWidget(status)
    buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
    layout.addWidget(buttons)
    chart = panel.preview.chart

    def append(line):
        index = table.rowCount()
        table.insertRow(index)
        values = [line['axis'].upper()] + [f"{100. * line[k]:.8f}".rstrip('0').rstrip('.') for k in ('at', 'from', 'to')]
        for column, value in enumerate(values):
            table.setItem(index, column, QtWidgets.QTableWidgetItem(value))
        table.setCurrentCell(index, 0)

    def delete_selected():
        for row in sorted(table.selectionModel().selectedRows(), key=lambda item: item.row(), reverse=True):
            table.removeRow(row.row())

    def parse(index):
        axis = table.item(index, 0).text().strip().lower()
        if axis not in ('u', 'v'):
            raise ValueError
        along, cross = chart.u_knots, chart.v_knots
        if axis == 'v':
            along, cross = cross, along

        def knot(column, original):
            percent = float(table.item(index, column).text().strip().replace(',', '.'))
            if not isfinite(percent) or not 0. <= percent <= 100.:
                raise ValueError
            return knot_at_percent(original, percent)

        return {'axis': axis, 'at': knot(1, cross), 'from': knot(2, along), 'to': knot(3, along)}

    def submit(*, repair_only=False):
        if not current():
            status.setText(panel.tr('The model changed while editing the surface.'))
            return
        lines = []
        for i in range(table.rowCount()):
            try:
                lines.append(parse(i))
            except ValueError:
                table.selectRow(i)
                status.setText(text('Enter U or V and three percentages from 0 to 100.',
                                    'Введите U или V и три значения от 0 до 100 %.'))
                return
        try:
            if repair_only:
                from UI.model.form_t_repair import repair_segment_table
                corrected = repair_segment_table(args, lines)
                if corrected == lines:
                    status.setText(text('All endpoints are valid.', 'Все концы линий корректны.'))
                    return
                table.setRowCount(0)
                for line in corrected:
                    append(line)
                status.setText(text('Review the repaired lines before applying.',
                                    'Перед применением проверьте исправленные линии.'))
                return
            proposal = edit_t_mesh_segments(args, lines)
            if proposal != args:
                verify(proposal)
            dialog.accept()
        except (ValueError, RuntimeError) as error:
            status.setText(panel.tr(str(error)))

    for line in panel.segments:
        append(line)
    add.clicked.connect(lambda: append(panel.line()))
    remove.clicked.connect(delete_selected)
    repair.clicked.connect(lambda: submit(repair_only=True))
    table.itemChanged.connect(lambda _: status.clear())
    buttons.accepted.connect(submit)
    buttons.rejected.connect(dialog.reject)
    try:
        run_viewport_tool(owner, dialog)
    finally:
        dialog.deleteLater()
