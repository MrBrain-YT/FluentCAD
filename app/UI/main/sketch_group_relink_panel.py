"""Review the old/new source mapping before changing any links."""
from PySide6 import QtCore, QtWidgets

from UI.main.sketch_tool_settings import SketchModifierPanel


class SketchGroupRelinkPanel(SketchModifierPanel):
    def __init__(self, session, done, focus_scene, translate=str):
        self.translate, self._done, self._focus_scene = translate, done, focus_scene
        tr = translate
        super().__init__(tr('Group Relink'), tr('Apply All Replacements'), done)
        self.session = session
        self.setProperty('anchorUnderCube', True)
        self.setProperty('ownsReviewStatus', True)
        self.done_button.setText(tr('Cancel'))
        self.apply_button.setToolTip(tr('Commit all reviewed replacement sources in one undo step.'))

        self.records = QtWidgets.QTreeWidget()
        self.records.setHeaderLabels([tr('Lost projection'), tr('Replacement source')])
        self.records.setAccessibleName(tr('Review replacement sources'))
        self.records.setRootIsDecorated(False)
        self.records.setUniformRowHeights(True)
        self.records.setMaximumHeight(185)
        self.records.header().setSectionResizeMode(0, QtWidgets.QHeaderView.ResizeToContents)
        self.records.header().setStretchLastSection(True)
        self.form.addRow(self.records)
        self.compare = QtWidgets.QCheckBox(tr('Compare with the last saved geometry'))
        self.compare.setToolTip(tr('Orange shows the old shape for the selected row. Turquoise shows its staged replacement.'))
        self.compare.toggled.connect(self._compare)
        self.form.addRow(self.compare)

        self.source = QtWidgets.QComboBox()
        self.label_field(tr('New source from the Timeline'), self.source)
        self.target = QtWidgets.QComboBox()
        self.label_field(tr('Second feature from the Timeline'), self.target)
        self.choose = self._button(tr('Pick Replacement in Scene'), self._pick)
        self.cancel_pick = self._button(tr('Cancel Current Pick'), session.cancel_pick)
        self.clear = self._button(tr('Clear Staged Replacement'), self._clear)
        self.form.addRow(self.choose)
        self.form.addRow(self.cancel_pick)
        self.form.addRow(self.clear)
        self.source.currentIndexChanged.connect(self._fill_targets)
        self.target.currentIndexChanged.connect(self._eligibility)
        for index, row in enumerate(session.rows, 1):
            plan = session.plans.get(row.identifier)
            label = '{number}. {kind} · {source}'.format(number=index, kind=tr(
                'Intersection Curve' if plan and plan.section else 'Surface projection' if plan else {
                'edge': 'Edge', 'vertex': 'Vertex', 'sketch_curve': 'Sketch curve', 'face': 'Face',
            }[row.kind]), source=row.source_name)
            item = QtWidgets.QTreeWidgetItem([label, tr('Not chosen')])
            item.setData(0, QtCore.Qt.UserRole, row.identifier)
            self.records.addTopLevelItem(item)
        self.records.currentItemChanged.connect(self._selected)
        session.on_change = self.refresh_review
        self.records.setCurrentItem(self.records.topLevelItem(0))
        self.refresh_review()

    def _identifier(self):
        item = self.records.currentItem()
        return item.data(0, QtCore.Qt.UserRole) if item is not None else None

    def _selected(self, *_):
        identifier = self._identifier()
        options = self.session.sources.get(identifier, ())
        remembered = self.session.pending.get(identifier)
        with QtCore.QSignalBlocker(self.source):
            self.source.clear()
            for step in options:
                self.source.addItem(step.name, step.id)
            if remembered is not None:
                self.source.setCurrentIndex(self.source.findData(remembered.source_id))
        self._fill_targets()
        self._compare()
        self.refresh_review()

    def _compare(self, *_):
        self.session.review(self._identifier(), self.compare.isChecked())

    def _fill_targets(self, *_):
        identifier = self._identifier()
        previous = self.session.pending.get(identifier)
        targets = self.session.targets_for(identifier, self.source.currentData())
        with QtCore.QSignalBlocker(self.target):
            self.target.clear()
            for step in targets:
                self.target.addItem(step.name, step.id)
            if previous is not None and previous.target_id:
                selected = self.target.findData(previous.target_id)
                if selected >= 0:
                    self.target.setCurrentIndex(selected)
        self.form.setRowVisible(self.target, identifier in self.session.plans)
        self._eligibility()

    def _pick(self):
        if self.session.pick(self._identifier(), self.source.currentData(), self.target.currentData()):
            self._focus_scene()

    def _clear(self):
        self.session.remove_pick(self._identifier())

    def _eligibility(self, *_):
        session = self.session
        active = session.current()
        picking = session.picker is not None
        requires_target = self._identifier() in session.targets
        self.choose.setEnabled(active and self._identifier() is not None and self.source.currentData() is not None
                               and (not requires_target or self.target.currentData() is not None))
        self.cancel_pick.setEnabled(active and picking)
        self.compare.setEnabled(active and bool(session.pending) and not picking)
        self.clear.setEnabled(active and self._identifier() in session.pending)
        self.apply_button.setEnabled(active and session.ready and not picking)

    def refresh_review(self):
        tr = self.translate
        session = self.session
        for index in range(self.records.topLevelItemCount()):
            item = self.records.topLevelItem(index)
            identifier = item.data(0, QtCore.Qt.UserRole)
            if staged := session.pending.get(identifier):
                chosen = next(source.name for source in session.sources[identifier] if source.id == staged.source_id)
                if staged.target_id is None:
                    status = tr('Staged: {source}').format(source=chosen)
                else:
                    target = next(step.name for step in session.targets[identifier] if step.id == staged.target_id)
                    status = tr('Staged: {source} → {target}').format(source=chosen, target=target)
            else:
                status = tr('Not chosen')
            if identifier == session.identifier:
                status = tr('Picking geometry…')
            item.setText(1, status)
        self.set_message(session.notice or tr('Choose a source for each row. The sketch changes only when all replacements are applied.'))
        self._eligibility()

    def confirm(self):
        session = self.session
        if session is None or not self.apply_button.isEnabled():
            return False
        if session.confirm():
            self._done()
            session.manager.status_callback(self.translate('Lost projections repaired in one step.'))
        return True
