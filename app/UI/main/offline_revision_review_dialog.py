"""A read-only view of three explicitly selected native project revisions."""
from PySide6 import QtCore, QtWidgets


_STATE_LABELS={'added':'Added','removed':'Removed','changed':'Changed','unchanged':'Unchanged'}


def _conflict(row):
    return row.offline!='unchanged' and row.shared!='unchanged' and not row.same_result


class OfflineRevisionRows(QtCore.QAbstractTableModel):
    def __init__(self,comparison,translate,parent=None):
        super().__init__(parent)
        self.tr_text=translate
        self.offline_overlap=set(comparison.offline_dependency_overlap)
        self.shared_overlap=set(comparison.shared_dependency_overlap)
        self.offline_numeric={item.identity:item for item in comparison.offline_numeric_influence}
        self.shared_numeric={item.identity:item for item in comparison.shared_numeric_influence}
        self.offline_pin_overlap=set(comparison.offline_link_overlap)
        self.shared_pin_overlap=set(comparison.shared_link_overlap)
        self.all_rows=tuple((section,row) for section,records in (
            ('Timeline operation',comparison.features),
            ('Project parameter',comparison.parameters),
            ('Graph setting',comparison.graph_settings),
            ('Pinned source revision',comparison.linked_revisions),
        ) for row in records)
        self.rows=self.all_rows

    def rowCount(self,parent=QtCore.QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self,parent=QtCore.QModelIndex()):
        return 0 if parent.isValid() else 5

    def headerData(self,column,orientation,role=QtCore.Qt.DisplayRole):
        if orientation==QtCore.Qt.Horizontal and role==QtCore.Qt.DisplayRole and 0<=column<5:
            return self.tr_text(('Type','Name','Offline changes','Shared changes','Finding')[column])
        return super().headerData(column,orientation,role)

    def _numeric_details(self,row):
        out=[]
        for records, label, invalid_label in (
            (self.offline_numeric, 'Shared numeric inputs may affect the offline edit: {names}',
             'Offline edit: these numeric inputs may become unresolved: {names}'),
            (self.shared_numeric, 'Offline numeric inputs may affect the shared edit: {names}',
             'Shared edit: these numeric inputs may become unresolved: {names}'),
        ):
            if info:=records.get(row.identity):
                if info.unresolved:
                    out.append(self.tr_text(invalid_label).format(names=', '.join(info.unresolved)))
                if names:=tuple(name for name in info.parameters if name not in info.unresolved):
                    out.append(self.tr_text(label).format(names=', '.join(names)))
        return tuple(out)

    def _pin_details(self, row):
        notes = []
        if row.identity in self.offline_pin_overlap:
            notes.append(self.tr_text('Offline edit depends on a shared pinned source change'))
        if row.identity in self.shared_pin_overlap:
            notes.append(self.tr_text('Shared edit depends on an offline pinned source change'))
        return tuple(notes)

    def _pin_value(self, pin, *, short=False):
        if pin is None:
            return self.tr_text('No source pin')
        return f'{pin.name} · {pin.digest[:12] if short else pin.digest}'

    def _pin_tooltip(self, row):
        text = self.tr_text
        return '\n'.join((
            text('Starting pin: {pin}').format(pin=self._pin_value(row.base_pin)),
            text('Offline pin: {pin}').format(pin=self._pin_value(row.offline_pin)),
            text('Shared pin: {pin}').format(pin=self._pin_value(row.shared_pin)),
        ))

    def _pin_cell(self, state, pin):
        return self.tr_text('{state}: {pin}').format(
            state=self.tr_text(_STATE_LABELS[state]), pin=self._pin_value(pin, short=True))

    def _finding(self,section,row):
        if _conflict(row):
            return 'Different changes on both sides'
        if row.offline!='unchanged' and row.shared!='unchanged' and row.same_result:
            return 'Same change on both sides'
        if section == 'Pinned source revision':
            return 'Pinned revisions differ'
        if section=='Timeline operation':
            if row.identity in self.offline_overlap and row.identity not in self.offline_pin_overlap:
                return 'Offline edit depends on a shared change'
            if row.identity in self.shared_overlap and row.identity not in self.shared_pin_overlap:
                return 'Shared edit depends on an offline change'
        return ''

    def data(self,index,role=QtCore.Qt.DisplayRole):
        if not index.isValid() or not 0<=index.row()<len(self.rows):
            return None
        section,row=self.rows[index.row()]
        is_pin = section == 'Pinned source revision'
        findings = (*self._pin_details(row), *self._numeric_details(row)) if section == 'Timeline operation' else ()
        if role == QtCore.Qt.ToolTipRole:
            if is_pin and index.column() >= 1:
                return self._pin_tooltip(row)
            if index.column() == 1:
                return row.identity
            if index.column() == 4:
                return '\n'.join(filter(None, (self.tr_text(self._finding(section, row)), *findings)))
        if role != QtCore.Qt.DisplayRole:
            return None
        text = self.tr_text
        finding = text(self._finding(section, row)) or ' / '.join(findings)
        offline = self._pin_cell(row.offline, row.offline_pin) if is_pin else text(_STATE_LABELS[row.offline])
        shared = self._pin_cell(row.shared, row.shared_pin) if is_pin else text(_STATE_LABELS[row.shared])
        return (text(section), row.label, offline, shared, finding)[index.column()]

    def set_attention_only(self,checked):
        rows = tuple((kind, row) for kind, row in self.all_rows
                     if _conflict(row) or kind == 'Pinned source revision' and not row.same_result
                     or kind == 'Timeline operation' and
                     (row.identity in self.offline_overlap or row.identity in self.shared_overlap
                      or row.identity in self.offline_numeric or row.identity in self.shared_numeric
                      or row.identity in self.offline_pin_overlap or row.identity in self.shared_pin_overlap)
                     ) if checked else self.all_rows
        self.beginResetModel()
        self.rows=rows
        self.endResetModel()


class OfflineRevisionReviewDialog(QtWidgets.QDialog):
    def __init__(self,parent,review,translate):
        super().__init__(parent)
        self.setObjectName('offlineRevisionReview')
        self.setProperty('anchorUnderCube',True)
        self.setWindowTitle(translate('Compare Offline and Shared Edits'))
        layout=QtWidgets.QVBoxLayout(self)

        def label(text,name=''):
            field=QtWidgets.QLabel(text)
            field.setObjectName(name)
            field.setTextFormat(QtCore.Qt.PlainText)
            field.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
            field.setWordWrap(True)
            layout.addWidget(field)
            return field

        label(translate('Starting version: {base}\nOffline: {offline}\nShared: {shared}').format(
            base=review.base.name,offline=review.offline.name,shared=review.shared.name),'offlineRevisionInputs')
        result = review.comparison
        label(translate(
            'Compared with the starting version you selected. Only Timeline, project parameters and graph settings are compared. No files are merged, written or published.'
            if not result.linked_revisions and review.offline_bundle is None else
            'Compare saved project history and recorded source pins. No files are merged, written or published.'))
        if review.offline_bundle is not None and review.offline_bundle.sources:
            label(translate('Offline package pins verified: {count}, including Undo and Redo. Shared and starting pins are recorded values only.').format(
                count=len(review.offline_bundle.sources)), 'offlinePinEvidence')
        elif result.linked_revisions:
            label(translate('Source pins are recorded revision identifiers, not a check of the source files.'),
                  'offlinePinEvidence')
        notes=[]
        if result.order_conflict:
            notes.append(translate('Both sides reordered the Timeline differently.'))
        elif result.offline_reordered or result.shared_reordered:
            if result.offline_reordered and result.shared_reordered:
                notes.append(translate('Both sides changed the Timeline order.'))
            elif result.offline_reordered:
                notes.append(translate('The offline Timeline order changed.'))
            else:
                notes.append(translate('The shared Timeline order changed.'))
        if not notes and not (result.features or result.parameters or result.graph_settings):
            notes.append(translate('No changes found in the compared project history.'))
        else:
            notes.append(translate('Different edits on both sides: {count}.').format(count=len(result.diverged)))
        if result.offline_numeric_influence or result.shared_numeric_influence:
            notes.append(translate('Numeric warnings cover reviewed fields and their feature dependencies only.'))
        label('\n'.join(notes),'offlineRevisionSummary')
        self.only=QtWidgets.QCheckBox(translate('Only differences that need review'))
        self.only.setObjectName('offlineRevisionAttentionOnly')
        layout.addWidget(self.only)
        self.table=QtWidgets.QTableView()
        self.table.setObjectName('offlineRevisionRows')
        self.rows=OfflineRevisionRows(result,translate,self.table)
        self.table.setModel(self.rows)
        self.table.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
        self.table.setWordWrap(False)
        header=self.table.horizontalHeader()
        header.setSectionResizeMode(QtWidgets.QHeaderView.Interactive)
        header.setStretchLastSection(True)
        for column,width in enumerate((120,170,130,130)):
            self.table.setColumnWidth(column,width)
        layout.addWidget(self.table,1)
        self.only.toggled.connect(self.rows.set_attention_only)
        buttons=QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Close)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.resize(820,500)
