"""Non-modal review of independent native sketch relations under the ViewCube."""

from PySide6 import QtCore, QtWidgets

from UI.main.sketch_tool_settings import SketchModifierPanel
from UI.model.sketch_relation_proposals import (
    ANGLES_AND_GAPS, CATEGORY_ORDER, CENTER, DATUM, DIMENSION, DIRECTION, EQUALITY, SYMMETRY, TOUCH,
)
from UI.model.sketch_relation_review import (
    CONFLICT, EXISTS, LOST, NO_FREEDOM, NOT_FINITE, READY, SIZE_FAMILIES, STALE, TRAVEL, UNRELATED,
)

FAMILY_LABELS = {
    TOUCH: 'Contacts', DIRECTION: 'Directions', CENTER: 'Centers',
    EQUALITY: 'Equal sizes', DIMENSION: 'Measured sizes', DATUM: 'From datum',
    ANGLES_AND_GAPS: 'Angles and gaps', SYMMETRY: 'Reflection about axis',
}
RELATION_LABELS = {
    'horizontal':'Horizontal', 'vertical':'Vertical', 'parallel':'Parallel',
    'perpendicular':'Perpendicular', 'collinear':'Collinear',
    'coincident':'Coincident', 'coincident_origin':'Coincident with origin', 'midpoint':'Midpoint',
    'point_on_line':'Point on segment', 'point_on_circle':'Point on circle', 'point_on_arc':'Point on arc',
    'tangent_line_circle':'Tangent to circle', 'tangent_line_arc':'Tangent to arc',
    'tangent_circles_external':'External tangency', 'tangent_circles_internal':'Internal tangency',
    'equal_length':'Equal length', 'equal_radius':'Equal radius',
    'equal_radius_arc_arc':'Equal radius', 'equal_radius_arc_circle':'Equal radius',
    'concentric':'Concentric', 'concentric_arc_arc':'Concentric', 'concentric_arc_circle':'Concentric',
    'arc_radius':'Arc radius', 'diameter':'Diameter', 'distance':'Length',
    'angle':'Angle', 'arc_sweep':'Arc sweep', 'radial_gap':'Radial gap',
    'parallel_line_distance':'Parallel line distance', 'point_line_distance':'Point to line distance',
    'horizontal_distance':'Horizontal distance', 'vertical_distance':'Vertical distance',
    'symmetric':'Symmetric points', 'symmetric_line':'Symmetric segments', 'symmetric_circle':'Symmetric circles',
}


_SHORT_STATUS = {
    EXISTS: 'Defined', NO_FREEDOM: 'Redundant', CONFLICT: 'Conflict',
    UNRELATED: 'Other geometry', TRAVEL: 'Out of tolerance', LOST: 'Dependency',
    NOT_FINITE: 'Outside curve',
}


def _operand_label(operand):
    if isinstance(operand, str):
        return operand
    # Radius identifiers are internal variables; display the curve's
    # center or its actual arc/segment point names.
    if len(operand) == 2 and operand[1].startswith('@circle:'):
        return operand[0]
    return '–'.join(operand)


def proposal_label(proposal,translate):
    kind = translate(RELATION_LABELS.get(proposal.kind,proposal.kind))
    names = ' / '.join(_operand_label(item) for item in proposal.operands)
    return f'{kind} · {names}'


class SketchRelationReviewPanel(SketchModifierPanel):
    def __init__(self,session,done,translate=None):
        self.translate = translate if callable(translate) else lambda value:value
        tr = self.translate
        super().__init__(tr('AutoConstrain: Review Sketch'),tr('Apply selected'),done)
        self.session = session
        self.setProperty('anchorUnderCube',True)
        self.setProperty('ownsReviewStatus',True)
        self.setMinimumWidth(310)
        self.done_button.setText(tr('Cancel'))
        self.apply_button.setEnabled(False)
        self.items = {}
        self.states = {}
        self.changing = False
        self.pending = False
        self._done = done

        self.scope = QtWidgets.QComboBox()
        for label, value in (('Geometric relations','geometry'),('Measured sizes','sizes'),
                             ('Measured angles and gaps','angles'),('From a chosen datum','datum'),
                             ('About a chosen axis','symmetry'),('Geometry and measured sizes','combined')):
            self.scope.addItem(tr(label),value)
        self.label_field(tr('Suggest'),self.scope)
        self.whole = QtWidgets.QCheckBox(tr('Review all visible native geometry'))
        self.form.addRow(self.whole)

        self.datum = QtWidgets.QComboBox()
        self.datum.addItem(tr('Choose a reviewed point…'),None)
        for name in session.datum_points:
            self.datum.addItem(name,name)
        self.label_field(tr('Datum'),self.datum)
        self.axis = QtWidgets.QComboBox()
        self._fill_axes()
        self.label_field(tr('Symmetry axis'),self.axis)

        limits = QtWidgets.QWidget()
        line = QtWidgets.QHBoxLayout(limits)
        line.setContentsMargins(0,0,0,0)
        self.distance = QtWidgets.QDoubleSpinBox()
        self.distance.setRange(.001,.5)
        self.distance.setDecimals(3)
        self.distance.setSingleStep(.01)
        self.distance.setSuffix(' mm')
        self.distance.setValue(session.distance)
        self.distance.setAccessibleName(tr('Maximum movement'))
        self.distance.setToolTip(tr('Maximum movement of any reviewed point or radius, in millimetres.'))
        self.distance.setKeyboardTracking(False)
        self.angle = QtWidgets.QDoubleSpinBox()
        self.angle.setRange(.1,5.)
        self.angle.setDecimals(1)
        self.angle.setSingleStep(.5)
        self.angle.setSuffix('°')
        self.angle.setValue(session.angle)
        self.angle.setAccessibleName(tr('Angular tolerance'))
        self.angle.setToolTip(tr('Maximum deviation from a suggested angle.'))
        self.angle.setKeyboardTracking(False)
        line.addWidget(self.distance,1)
        line.addWidget(self.angle,1)
        self.label_field(tr('Tolerances'),limits)

        self.tree = QtWidgets.QTreeWidget()
        self.tree.setAccessibleName(tr('Proposed constraints and dimensions'))
        self.tree.setHeaderLabels([tr('Relation'),tr('Check')])
        self.tree.setSelectionMode(QtWidgets.QAbstractItemView.SingleSelection)
        self.tree.setUniformRowHeights(True)
        self.tree.setRootIsDecorated(True)
        self.tree.setMinimumHeight(190)
        self.tree.setMaximumHeight(270)
        self.tree.header().setStretchLastSection(False)
        self.tree.header().setSectionResizeMode(0,QtWidgets.QHeaderView.Stretch)
        self.tree.header().setSectionResizeMode(1,QtWidgets.QHeaderView.Fixed)
        self.tree.header().resizeSection(1,92)
        self.tree.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAsNeeded)
        self.form.addRow(self.tree)

        actions = QtWidgets.QWidget()
        row = QtWidgets.QHBoxLayout(actions)
        row.setContentsMargins(0,0,0,0)
        self.all_button = QtWidgets.QPushButton(tr('Select all'))
        self.none_button = QtWidgets.QPushButton(tr('Clear selection'))
        row.addWidget(self.all_button)
        row.addWidget(self.none_button)
        row.addStretch(1)
        self.form.addRow(actions)
        self.show_preview = QtWidgets.QCheckBox(tr('Preview Result'))
        self.show_preview.setChecked(True)
        self.form.addRow(self.show_preview)

        self.timer = QtCore.QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setInterval(100)
        self.timer.timeout.connect(self._review)
        self.scope.currentIndexChanged.connect(self.populate)
        self.whole.toggled.connect(self.change_source)
        self.datum.currentIndexChanged.connect(self.populate)
        self.axis.currentIndexChanged.connect(self.populate)
        self.distance.valueChanged.connect(self.populate)
        self.angle.valueChanged.connect(self.populate)
        self.tree.itemChanged.connect(self._changed)
        self.tree.currentItemChanged.connect(self._focus)
        self.all_button.clicked.connect(lambda:self._set_all(True))
        self.none_button.clicked.connect(lambda:self._set_all(False))
        self.show_preview.toggled.connect(session.set_preview)
        self.populate()

    def _families(self):
        scope = self.scope.currentData()
        return {'geometry':(TOUCH,DIRECTION,CENTER,EQUALITY),
                'sizes':(DIMENSION,), 'angles':(ANGLES_AND_GAPS,), 'datum':(DATUM,), 'symmetry':(SYMMETRY,),
                'combined':(TOUCH,DIRECTION,CENTER,EQUALITY,DIMENSION,ANGLES_AND_GAPS)}[scope]

    def _scope_key(self):
        return (self.whole.isChecked(),self.scope.currentData(),self.datum.currentData(),
                self.axis.currentData(),self.distance.value(),self.angle.value())

    def _fill_axes(self):
        existing = self.axis.currentData()
        with QtCore.QSignalBlocker(self.axis):
            self.axis.clear()
            self.axis.addItem(self.translate('Choose a reviewed segment…'),None)
            for curve in self.session.curves:
                if curve.kind=='line':
                    self.axis.addItem(f'{curve.index+1}: '+ '–'.join(curve.refs),curve)
            self.axis.setCurrentIndex(next((i for i in range(self.axis.count()) if self.axis.itemData(i)==existing),0))

    def change_source(self,whole):
        if self.session is None:
            return
        try:
            self.session.set_whole(whole)
        except ValueError as exc:
            with QtCore.QSignalBlocker(self.whole):
                self.whole.setChecked(self.session.whole)
            self.set_message(self.translate(str(exc)))
            return
        datum = self.datum.currentData()
        with QtCore.QSignalBlocker(self.datum):
            self.datum.clear()
            self.datum.addItem(self.translate('Choose a reviewed point…'),None)
            for name in self.session.datum_points:
                self.datum.addItem(name,name)
            self.datum.setCurrentIndex(max(0,self.datum.findData(datum)))
        self._fill_axes()
        self.populate()

    def populate(self, *_):
        self.timer.stop()
        self.pending = True
        self.apply_button.setEnabled(False)
        tr = self.translate
        datum_mode = self.scope.currentData() == 'datum'
        symmetry_mode = self.scope.currentData() == 'symmetry'
        self.form.setRowVisible(self.datum,datum_mode)
        self.form.setRowVisible(self.axis,symmetry_mode)
        self.angle.setEnabled(DIRECTION in self._families())
        self.distance.setEnabled(self.scope.currentData() in ('geometry','combined','symmetry'))
        if self.session is None or not self.session.current():
            self.set_message(tr(STALE))
            return
        if self.items:
            self.states[self.current_scope] = {key:item.checkState(0)==QtCore.Qt.Checked
                                               for key,(item,_) in self.items.items()}
        current = self._scope_key()
        self.current_scope = current
        self.changing = True
        self.items.clear()
        self.tree.clear()
        self.changing = False
        try:
            options = self.session.options_for(self._families(),self.datum.currentData() if datum_mode else None,
                                               self.distance.value(),self.angle.value(),
                                               self.axis.currentData() if symmetry_mode else None)
        except ValueError as exc:
            self.set_message(tr(str(exc)))
            return
        groups = {}
        self.changing = True
        for option in options:
            family = option.category
            if family not in groups:
                group = QtWidgets.QTreeWidgetItem(self.tree,[tr(FAMILY_LABELS[family]),''])
                group.setFirstColumnSpanned(True)
                group.setFlags(QtCore.Qt.ItemIsEnabled)
                groups[family] = group
            label = proposal_label(option,tr)
            item = QtWidgets.QTreeWidgetItem(groups[family],[label,''])
            item.setFlags(QtCore.Qt.ItemIsEnabled|QtCore.Qt.ItemIsSelectable|QtCore.Qt.ItemIsUserCheckable)
            default = family not in SIZE_FAMILIES or self.scope.currentData() != 'combined'
            checked = self.states.get(current,{}).get(option.stable_key,default)
            item.setCheckState(0,QtCore.Qt.Checked if checked else QtCore.Qt.Unchecked)
            item.setData(0,QtCore.Qt.UserRole,len(self.items))
            item.setToolTip(0,self._description(option,label))
            self.items[option.stable_key] = item,option
        for family in CATEGORY_ORDER:
            if family in groups:
                groups[family].setExpanded(True)
        self.changing = False
        self.all_button.setEnabled(bool(self.items))
        self.none_button.setEnabled(bool(self.items))
        if not self.items:
            text = ('Select geometry first or choose all visible geometry.' if not self.session.curves and not self.session.points
                    else 'Choose a point to anchor the measured dimensions.' if datum_mode and self.datum.currentData() is None
                    else 'Choose a segment to use as the symmetry axis.' if symmetry_mode and self.axis.currentData() is None
                    else 'No suitable proposals for this selection and tolerance.')
            self.set_message(tr(text))
            return
        self._review()

    def _description(self,option,label):
        tr = self.translate
        unit = '°' if option.unit == 'angle' else ' mm'
        if option.value is not None:
            return f'{label}\n{tr("Current value")}: {option.value:.4g}{unit}'
        return f'{label}\n{tr("Current deviation")}: {option.error:.4g}{unit}'

    def _selected(self):
        return tuple(proposal for item,proposal in self.items.values() if item.checkState(0)==QtCore.Qt.Checked)

    def _changed(self,item,column):
        if not self.changing and column==0 and item.data(0,QtCore.Qt.UserRole) is not None:
            self._queue()

    def _queue(self):
        self.pending = True
        self.apply_button.setEnabled(False)
        if self.session is not None:
            self.session.clear_preview()
            self.timer.start()

    def _set_all(self,value):
        self.changing = True
        for item,_ in self.items.values():
            item.setCheckState(0,QtCore.Qt.Checked if value else QtCore.Qt.Unchecked)
        self.changing = False
        self._queue()

    def _focus(self,item,_old):
        if self.changing or self.session is None:
            return
        focused = next((p for view,p in self.items.values() if view is item),None)
        self.session.set_focus(focused)

    def _review(self):
        tr = self.translate
        self.pending = False
        result = self.session.review(self._selected()) if self.session is not None else None
        if result is None:
            self.apply_button.setEnabled(False)
            self.set_message(tr(STALE))
            return
        reports = {item.proposal.stable_key:item for item in result.decisions}
        self.changing = True
        for key,(item,option) in self.items.items():
            decision = reports.get(key)
            status = tr(decision.status) if decision else tr('Not selected')
            if decision and decision.status == READY:
                short = tr('Ready') + f' −{decision.removed}'
            else:
                short = tr(_SHORT_STATUS.get(decision.status,decision.status)) if decision else '–'
            item.setText(1,short)
            item.setToolTip(1,status)
        self.changing = False
        self.apply_button.setEnabled(bool(result.accepted))
        self.set_message(tr('Degrees of freedom: {before} → {after}. Ready: {count}.').format(
            before=result.remaining_before,after=result.remaining_after,count=len(result.accepted)))

    def confirm(self):
        if self.session is None or self.pending or not self.apply_button.isEnabled() or not self.session.current():
            if self.session is not None and not self.session.current():
                self.set_message(self.translate(STALE))
            return False
        if self.session.confirm():
            self.timer.stop()
            self._done()
            return True
        return False

    def hideEvent(self,event):
        self.timer.stop()
        super().hideEvent(event)

    def showEvent(self,event):
        super().showEvent(event)
        if self.pending and self.items and self.session is not None:
            self.timer.start()
