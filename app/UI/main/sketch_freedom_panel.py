"""Inspect remaining local sketch freedoms without editing the graph."""

from PySide6 import QtCore, QtWidgets

from UI.main.sketch_tool_settings import SketchModifierPanel


class SketchFreedomPanel(SketchModifierPanel):
    def __init__(self,session,done,translate=None):
        self.translate = translate if callable(translate) else lambda value:value
        tr = self.translate
        super().__init__(tr('Inspect Sketch Freedom'),None,done)
        self.setProperty('anchorUnderCube',True)
        self.setProperty('ownsReviewStatus',True)
        self.session = session
        self.points = QtWidgets.QCheckBox(tr('Point directions'))
        self.points.setChecked(True)
        self.radii = QtWidgets.QCheckBox(tr('Free circle radii'))
        self.radii.setChecked(True)
        self.selected = QtWidgets.QCheckBox(tr('Only selected geometry'))
        self.form.addRow(self.points)
        self.form.addRow(self.radii)
        self.form.addRow(self.selected)

        self.witnesses = QtWidgets.QTreeWidget()
        self.witnesses.setAccessibleName(tr('Local sketch freedoms'))
        self.witnesses.setHeaderLabels([tr('Geometry'),tr('Local freedom')])
        self.witnesses.setRootIsDecorated(False)
        self.witnesses.setUniformRowHeights(True)
        self.witnesses.setMinimumWidth(245)
        self.witnesses.setMaximumHeight(240)
        self.witnesses.setSelectionMode(QtWidgets.QAbstractItemView.SingleSelection)
        self.witnesses.header().setSectionResizeMode(0,QtWidgets.QHeaderView.Stretch)
        self.form.addRow(self.witnesses)

        self.points.toggled.connect(self.populate)
        self.radii.toggled.connect(self.populate)
        self.selected.toggled.connect(self.populate)
        self.witnesses.currentItemChanged.connect(self._focus)
        self.populate()

    def _label(self,witness):
        tr = self.translate
        if witness.family=='radius':
            return (tr('Circle {index}').format(index=witness.entity_index+1),tr('Radius change'))
        if len(witness.directions)==2:
            text = tr('In the sketch plane')
        else:
            x,y = witness.directions[0]
            text = tr('Direction ({x}, {y})').format(x=f'{x:.2f}',y=f'{y:.2f}')
        return witness.name,text

    def populate(self, *_):
        if self.session is None:
            return
        tr = self.translate
        if not self.session.current():
            self.set_message(tr('The sketch changed. Reopen freedom inspection.'))
            return
        items = self.session.options_for(points=self.points.isChecked(),radii=self.radii.isChecked(),
                                         selected_only=self.selected.isChecked())
        with QtCore.QSignalBlocker(self.witnesses):
            self.witnesses.clear()
            for index,witness in enumerate(items):
                line = QtWidgets.QTreeWidgetItem(self.witnesses,list(self._label(witness)))
                line.setData(0,QtCore.Qt.UserRole,index)
        text = tr('Sketch degrees of freedom: {count}.').format(count=self.session.state.degrees_of_freedom)
        if self.session.remaining:
            text += ' '+tr('Showing the first {count} visible hints.').format(count=len(items))
        elif not items:
            text += ' '+tr('No visible hints match these filters.')
        self.set_message(text)

    def _focus(self,item,_old):
        if self.session is None:
            return
        index = item.data(0,QtCore.Qt.UserRole) if item else None
        self.session.focus_on(self.session.options[index] if type(index) is int else None)
