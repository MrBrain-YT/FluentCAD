"""Compare saved and candidate origin projections before updating the witness."""
from PySide6 import QtCore, QtWidgets

from UI.main.component_origin_batch_dialog import occurrence_caption
from UI.main.sketch_origin_preview import SketchOriginPreview
from UI.model.sketch_component_origin import cached_origin_point, project_origin_point


def _sketch_coordinates(plane, point):
    values = tuple(plane.to_local_coords(point))
    return ' · '.join(f'{value:.4f}' for value in values[:2])


class ComponentOriginPlacementReview(QtWidgets.QDialog):
    def __init__(self, manager, graph, sketch_id, expected, parent, *, translate=str):
        super().__init__(parent)
        tr = translate
        self.setWindowTitle(tr('Review component origin placement' if len(expected) == 1
                               else 'Review component origin placements'))
        layout = QtWidgets.QVBoxLayout(self)
        instruction = QtWidgets.QLabel(tr(
            'The same occurrence has a new placement. Confirm only if the new point belongs in this sketch.'))
        instruction.setWordWrap(True)
        layout.addWidget(instruction)
        plane = graph.results[sketch_id].plane
        links = {item['id']: item for item in graph.feature_step(sketch_id).parameters['links']}
        rows = []
        for identifier, (_, choice) in expected:
            old, = cached_origin_point(links[identifier], plane).points
            new = project_origin_point(plane, choice[3])
            rows.append((occurrence_caption(choice, tr), _sketch_coordinates(plane, old),
                         _sketch_coordinates(plane, new), choice[3]))
        self.preview = SketchOriginPreview(manager, plane)
        if len(rows) == 1:
            self.forms = QtWidgets.QFormLayout()
            layout.addLayout(self.forms)
            name, old, new, world = rows[0]
            component = QtWidgets.QLabel(name)
            component.setTextFormat(QtCore.Qt.PlainText)
            component.setWordWrap(True)
            self.previous_value = QtWidgets.QLabel(old)
            self.proposed_value = QtWidgets.QLabel(new)
            self.forms.addRow(tr('Component'), component)
            self.forms.addRow(tr('Previous sketch XY (mm)'), self.previous_value)
            self.forms.addRow(tr('New sketch XY (mm)'), self.proposed_value)
            self.preview.show(world)
        else:
            instruction.setText(tr('Compare every previous and proposed point. Applying updates them all, or none.'))
            table = self.rows = QtWidgets.QTreeWidget()
            table.setAccessibleName(tr('Component origin placement comparisons'))
            table.setRootIsDecorated(False)
            table.setHeaderLabels([tr('Component'), tr('Previous sketch XY (mm)'), tr('New sketch XY (mm)')])
            table.header().setSectionResizeMode(0, QtWidgets.QHeaderView.Stretch)
            for name, old, new, world in rows:
                item = QtWidgets.QTreeWidgetItem([name, old, new])
                item.setData(0, QtCore.Qt.UserRole, world)
                item.setToolTip(0, name)
                table.addTopLevelItem(item)
            layout.addWidget(table)
            table.currentItemChanged.connect(self._select_row)
            table.setCurrentItem(table.topLevelItem(0))
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.apply = buttons.button(QtWidgets.QDialogButtonBox.Ok)
        self.apply.setText(tr('Apply Projection'))
        buttons.button(QtWidgets.QDialogButtonBox.Cancel).setText(tr('Cancel'))
        buttons.rejected.connect(self.reject)
        buttons.accepted.connect(self.accept)
        layout.addWidget(buttons)

    def _select_row(self, item, _previous):
        self.preview.show(item.data(0, QtCore.Qt.UserRole) if item else None)

    def clear_preview(self):
        self.preview.close()
