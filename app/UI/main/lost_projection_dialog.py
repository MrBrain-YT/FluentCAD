"""List of actual unresolved projections in the sketch being edited."""
from PySide6 import QtCore, QtWidgets

from UI.model.sketch_lost_projections import MAX_RELINK_BATCH, can_repair_projection_directions, can_review_origin_group


class LostProjectionDialog(QtWidgets.QDialog):
    def __init__(self, rows, parent, select_preview, *, translate=str):
        super().__init__(parent)
        self.tr_text = translate
        self.setWindowTitle(translate('Manage Lost Projections'))
        self.setMinimumWidth(455)
        self.action = self.identifier = None
        self.identifiers = ()
        self._rows = {item.identifier: item for item in rows}
        self._select_preview = select_preview
        layout = QtWidgets.QVBoxLayout(self)
        table = self.table = QtWidgets.QTreeWidget()
        table.setRootIsDecorated(False)
        table.setSelectionMode(QtWidgets.QAbstractItemView.ExtendedSelection)
        table.setHeaderLabels([translate('Lost projection'), translate('Previous source')])
        table.setAccessibleName(translate('Unresolved sketch projections'))
        for i, row in enumerate(rows, 1):
            kinds = {'edge': 'Edge', 'vertex': 'Vertex', 'sketch_curve': 'Sketch curve',
                     'face': 'Face', 'body': 'Body silhouette', 'component_origin': 'Component origin'}
            kind = 'Surface projection' if row.surface_projection else kinds.get(row.kind, row.kind)
            item = QtWidgets.QTreeWidgetItem([f'{i}. {translate(kind)}', row.source_name])
            item.setData(0, QtCore.Qt.UserRole, row.identifier)
            table.addTopLevelItem(item)
        table.header().setSectionResizeMode(0, QtWidgets.QHeaderView.ResizeToContents)
        layout.addWidget(table)
        self.reason = QtWidgets.QLabel()
        self.reason.setWordWrap(True)
        self.reason.setTextFormat(QtCore.Qt.PlainText)
        layout.addWidget(self.reason)
        layout.addWidget(QtWidgets.QLabel(translate('Highlight shows the last saved geometry, not a current projection.')))
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Cancel)
        buttons.button(QtWidgets.QDialogButtonBox.Cancel).setText(translate('Cancel'))
        self.relink = buttons.addButton(translate('Relink…'), QtWidgets.QDialogButtonBox.ActionRole)
        self.relink_group = buttons.addButton(translate('Relink Group…'), QtWidgets.QDialogButtonBox.ActionRole)
        self.repair_direction = buttons.addButton(translate('Repair Direction…'), QtWidgets.QDialogButtonBox.ActionRole)
        self.break_link = buttons.addButton(translate('Break Link…'), QtWidgets.QDialogButtonBox.ActionRole)
        self.break_link.setToolTip(translate('Keep the last saved geometry without its source.'))
        self.remove = buttons.addButton(translate('Remove Projection…'), QtWidgets.QDialogButtonBox.ActionRole)
        self.remove.setProperty('destructiveAction', True)
        self.relink.clicked.connect(lambda: self._choose('relink'))
        self.relink_group.clicked.connect(lambda: self._choose('relink_group'))
        self.repair_direction.clicked.connect(lambda: self._choose('repair_direction'))
        self.break_link.clicked.connect(lambda: self._choose('break'))
        self.remove.clicked.connect(lambda: self._choose('remove'))
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        table.itemSelectionChanged.connect(self._selection_changed)
        table.setCurrentItem(table.topLevelItem(0), 0, QtCore.QItemSelectionModel.ClearAndSelect)

    def selected_ids(self):
        # Keep a deterministic order, independent of Ctrl-click order.
        return tuple(self.table.topLevelItem(i).data(0, QtCore.Qt.UserRole)
                     for i in range(self.table.topLevelItemCount()) if self.table.topLevelItem(i).isSelected())

    def _selection_changed(self):
        tr = self.tr_text
        ids = self.selected_ids()
        rows = [self._rows[identifier] for identifier in ids]
        self.remove.setEnabled(bool(rows))
        self.relink.setEnabled(len(rows) == 1 and rows[0].can_relink)
        origin_group = can_review_origin_group(rows)
        self.relink_group.setEnabled(origin_group or 2 <= len(rows) <= MAX_RELINK_BATCH
                                     and all(row.can_group_relink for row in rows))
        self.repair_direction.setEnabled(can_repair_projection_directions(rows))
        self.break_link.setEnabled(bool(rows) and all(row.can_break for row in rows))
        if len(rows) == 1:
            row = rows[0]
            message = tr(row.issue)
            if self.repair_direction.isEnabled():
                message += '\n' + tr('Repair the direction without changing the source curve or target face.')
            elif row.kind == 'component_origin' and row.can_relink:
                message += '\n' + tr('Relink reviews the new placement of the same occurrence.')
            elif not row.can_relink:
                message += '\n' + tr('Relink supports compatible edges, vertices, sketch curves, planar faces, and intersection groups.')
            if not row.can_break:
                message += '\n' + tr('This projection does not have supported saved curves or points.')
        elif rows:
            message = tr('Selected projections: {count}.').format(count=len(rows))
            if self.repair_direction.isEnabled():
                message += ' ' + tr('All selected projections share a missing direction.')
            elif origin_group:
                message += ' ' + tr('Compare the new placement of every selected component origin.')
            elif self.relink_group.isEnabled():
                message += ' ' + tr('Relink the group to review all replacements together.')
            elif len(rows) > MAX_RELINK_BATCH:
                message += ' ' + tr('Relink at most 12 projections at a time.')
            else:
                message += ' ' + tr('Group relink needs supported sketch geometry, surface projections, or intersection groups.')
            if not self.break_link.isEnabled():
                message += '\n' + tr('Every selection must have supported saved geometry before breaking the group.')
        else:
            message = tr('Select one or more lost projections.')
        self.reason.setText(message)
        self._select_preview(ids)

    def _choose(self, action):
        button = {'relink': self.relink, 'relink_group': self.relink_group,
                  'repair_direction': self.repair_direction, 'break': self.break_link, 'remove': self.remove}[action]
        ids = self.selected_ids()
        if ids and button.isEnabled():
            self.action, self.identifiers = action, ids
            self.identifier = ids[0] if len(ids) == 1 else None
            self.accept()
