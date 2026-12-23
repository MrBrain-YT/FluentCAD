"""Named datum points with a live verified OCC filling preview."""
from PySide6 import QtCore, QtWidgets


def clearable_selection(form,label,selector,text):
    """One clear control per named geometry selection, never global Cancel."""
    row=QtWidgets.QWidget()
    row.setObjectName(selector.objectName()+'Row')
    layout=QtWidgets.QHBoxLayout(row)
    layout.setContentsMargins(0,0,0,0)
    layout.setSpacing(4)
    selector.setSizePolicy(QtWidgets.QSizePolicy.Expanding,QtWidgets.QSizePolicy.Fixed)
    layout.addWidget(selector,1)
    clear=QtWidgets.QToolButton(row)
    clear.setObjectName(selector.objectName()+'Clear')
    clear.setText('×')
    clear.setAccessibleName(text('Clear selection'))
    clear.setToolTip(text('Clear only this selection'))
    clear.setEnabled(selector.currentData() is not None)
    def sync(*_):
        clear.setEnabled(selector.currentData() is not None)
    def reset():
        if selector.currentData() is not None:
            selector.setCurrentIndex(0)
            selector.setFocus(QtCore.Qt.OtherFocusReason)
    selector.currentIndexChanged.connect(sync)
    clear.clicked.connect(reset)
    layout.addWidget(clear)
    form.addRow(label,row)
    buddy=form.labelForField(row)
    if buddy is not None:buddy.setBuddy(selector)
    return row,clear


class PointPatchDialog(QtWidgets.QDialog):
    title = 'Patch Rectangle to Interior Point'
    labels = ('Construction point',)
    description = ('Fits a separate B-spline face to the four straight edges and one '
                   'off-plane point. The boundary stays unchanged. The verified fitting '
                   'tolerance is 0.0001 mm; other boundaries and rails are not supported.')

    def __init__(self, candidate, boundary, points, selected, preview, parent, *, translate=None):
        super().__init__(parent)
        text = self.translate = translate or (lambda value: value)
        self.build_candidate = candidate
        self.preview = preview
        self.candidate = None
        self.setObjectName("pointPatchOperationPanel")
        self.setWindowTitle(text(self.title))
        form = QtWidgets.QFormLayout(self)
        name = QtWidgets.QLabel(boundary)
        name.setTextFormat(QtCore.Qt.PlainText)
        form.addRow(text('Boundary surface'), name)
        self.selectors = []
        self.clear_buttons=[]
        for i,label in enumerate(self.labels):
            selector = QtWidgets.QComboBox()
            selector.setObjectName(f'pointPatchSource{i}')
            selector.addItem(text('Select an interior construction point'), None)
            for name, identity in points:
                selector.addItem(name, identity)
            _,clear=clearable_selection(form,text(label),selector,text)
            self.clear_buttons.append(clear)
            self.selectors.append(selector)
        self.point = self.selectors[0]
        note = QtWidgets.QLabel(text(self.description))
        note.setWordWrap(True)
        form.addRow(note)
        self.message = QtWidgets.QLabel()
        self.message.setWordWrap(True)
        self.message.setTextFormat(QtCore.Qt.PlainText)
        form.addRow(self.message)
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        form.addRow(self.buttons)
        self.resize(460, self.sizeHint().height())
        selected = (selected,) if len(self.selectors) == 1 else selected or ()
        for i, selector in enumerate(self.selectors):
            if i < len(selected):
                selector.setCurrentIndex(max(0, selector.findData(selected[i])))
            selector.currentIndexChanged.connect(lambda _index: self.refresh_preview())
        self.refresh_preview()

    def refresh_preview(self):
        identities = tuple(selector.currentData() for selector in self.selectors)
        selected = identities[0] if len(identities) == 1 else identities
        self.message.clear()
        self.candidate = None
        preview = None
        if all(identity is not None for identity in identities):
            try:
                if len(set(identities)) != len(identities):
                    raise ValueError('Choose two distinct named construction points for Patch.')
                self.candidate, preview = self.build_candidate(selected)
            except (ValueError, RuntimeError) as exc:
                message = str(exc)
                _feature, separator, reason = message.partition(': ')
                translated = self.translate(reason) if separator else reason
                self.message.setText(translated if separator and translated != reason else self.translate(message))
        self.preview(preview, selected)
        self.buttons.button(QtWidgets.QDialogButtonBox.Ok).setEnabled(self.candidate is not None)

    def accept(self):
        if self.candidate is not None:
            super().accept()


class TwoPointPatchDialog(PointPatchDialog):
    title = 'Patch Rectangle to Two Interior Points'
    labels = ('First construction point', 'Second construction point')
    description = ('Fits a separate B-spline face to the four straight edges and two off-plane points. '
                   'Both point distances are checked independently to 0.0001 mm. '
                   'Their projections must be separated by at least 15% of the shorter side. '
                   'The boundary stays unchanged; rails are not supported.')


class TriangularPointPatchDialog(PointPatchDialog):
    title = 'Patch Triangle to Interior Point'
    description = ('Moves the interior of the triangular surface through one named point, '
                   'preserving its three exact boundary curves.')


class TriangularTwoPointPatchDialog(TwoPointPatchDialog):
    title = 'Patch Triangle to Two Interior Points'
    description = ('Moves the interior of the triangular surface through two separated named points, '
                   'preserving its three exact boundary curves.')


class RailPatchDialog(QtWidgets.QDialog):
    title = 'Patch Rectangle to Interior Rail'

    def __init__(self, candidate, boundary, options, selected, preview, parent, *,
                 translate=None, point_options=(), selected_points=(), triangular=False):
        super().__init__(parent)
        text=self.translate=translate or str
        self.build_candidate=candidate
        self.preview=preview
        self.candidate=None
        self.setObjectName('railPatchOperationPanel')
        self.setWindowTitle(text('Patch Triangle to Interior Rail' if triangular else self.title))
        self.setProperty('anchorUnderCube',True)
        form=QtWidgets.QFormLayout(self)
        label=QtWidgets.QLabel(boundary)
        label.setTextFormat(QtCore.Qt.PlainText)
        form.addRow(text('Boundary surface'),label)
        self.count=QtWidgets.QSpinBox()
        self.count.setObjectName('railPatchCount')
        self.count.setRange(1,2 if triangular else 8)
        self.count.setValue(len(selected or ()) or 1)
        form.addRow(text('Interior rail count'),self.count)
        self.selectors=[]
        self.rail_rows=[]
        self.clear_buttons=[]
        for i in range(8):
            selector=QtWidgets.QComboBox()
            selector.setObjectName(f'railPatchSource{i}')
            selector.addItem(text('Select a compatible cubic rail'),None)
            for name,identity in options:
                selector.addItem(name,identity)
            if selected and i<len(selected):
                selector.setCurrentIndex(next((j for j in range(selector.count())
                                               if selector.itemData(j)==selected[i]),0))
            row,clear=clearable_selection(form,text('Interior rail {number}').format(number=i+1),selector,text)
            self.rail_rows.append(row);self.clear_buttons.append(clear)
            self.selectors.append(selector)
        self.point=self.selectors[0]
        self.point_count=QtWidgets.QSpinBox()
        self.point_count.setObjectName('railPatchPointCount')
        self.point_count.setRange(0,min(2 if triangular else 4,len(point_options)))
        self.point_count.setValue(len(selected_points))
        self.point_count.setEnabled(bool(point_options))
        form.addRow(text('Interior construction point count'),self.point_count)
        self.point_selectors=[]
        self.point_rows=[]
        self.point_clear_buttons=[]
        for i in range(4):
            selector=QtWidgets.QComboBox()
            selector.setObjectName(f'railPatchPoint{i}')
            selector.addItem(text('Select an interior construction point'),None)
            for name,identity in point_options:
                selector.addItem(name,identity)
            if i<len(selected_points):
                selector.setCurrentIndex(max(0,selector.findData(selected_points[i])))
            row,clear=clearable_selection(form,text('Interior construction point {number}').format(number=i+1),selector,text)
            self.point_rows.append(row);self.point_clear_buttons.append(clear)
            self.point_selectors.append(selector)
        self.note=QtWidgets.QLabel(text(
            'Choose one or two compatible cubic rails across the triangle and up to two interior points. The three boundary curves stay fixed.'
            if triangular else 'Exact cubic Bézier or Form Plane rails may span opposite edges of the rectangle. '
            'Use up to four rails in each direction; crossing rails must agree at the intersection. '
            'Up to four construction points may shape the surface without changing the rails.'))
        self.note.setWordWrap(True)
        form.addRow(self.note)
        self.message=QtWidgets.QLabel()
        self.message.setWordWrap(True)
        self.message.setTextFormat(QtCore.Qt.PlainText)
        form.addRow(self.message)
        self.buttons=QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok|QtWidgets.QDialogButtonBox.Cancel)
        form.addRow(self.buttons)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)

        def visibility(*_):
            for i,row in enumerate(self.rail_rows):
                form.setRowVisible(row,i<self.count.value())
            for i,row in enumerate(self.point_rows):
                form.setRowVisible(row,i<self.point_count.value())
            self.refresh_preview()
        self.count.valueChanged.connect(visibility)
        self.point_count.valueChanged.connect(visibility)
        for selector in (*self.selectors,*self.point_selectors):
            selector.currentIndexChanged.connect(self.refresh_preview)
        visibility()

    def refresh_preview(self,*_):
        selected=tuple(selector.currentData() for selector in self.selectors[:self.count.value()])
        points=tuple(selector.currentData() for selector in self.point_selectors[:self.point_count.value()])
        self.candidate=None
        self.message.clear()
        face=None
        if all(value is not None for value in (*selected,*points)):
            try:
                if len(set(selected))!=len(selected):
                    raise ValueError('Choose distinct interior rails.')
                if len(set(points))!=len(points):
                    raise ValueError('Choose one to four distinct interior construction points.')
                self.candidate,face=self.build_candidate(selected,points)
            except (ValueError,RuntimeError) as error:
                message=str(error)
                _,sep,reason=message.partition(': ')
                translated=self.translate(reason) if sep else reason
                self.message.setText(translated if sep and translated!=reason else self.translate(message))
        self.preview(face,selected)
        self.buttons.button(QtWidgets.QDialogButtonBox.Ok).setEnabled(self.candidate is not None)

    def accept(self):
        if self.candidate is not None:
            super().accept()


class UntrimCircularHoleDialog(PointPatchDialog):
    title = 'Untrim Selected Circular Hole'
    labels = ('Internal hole',)
    placeholder = 'Select one circular hole'
    description = ('The preview shows the circular region to restore. The original surface, '
                   'its outer boundary and every other hole are kept.')


class UntrimInternalLoopDialog(PointPatchDialog):
    title = 'Untrim Selected Inner Boundary'
    labels = ('Internal trim loop',)
    placeholder = 'Select one internal trim loop'
    description = ('The preview shows only the region to restore on the actual surface. '
                   'The original face, its outer boundary and all other holes are kept.')


class UntrimInnerLoopsDialog(QtWidgets.QDialog):
    """Review several exact internal boundaries in one transaction."""
    title='Untrim Selected Inner Boundaries'

    def __init__(self,build,source,options,_limit,preview,parent,*,translate=None):
        super().__init__(parent)
        self.translate=translate or str
        self.build=build
        self.preview=preview
        self.candidate=None
        self.setWindowTitle(self.translate(self.title))
        form=QtWidgets.QFormLayout(self)
        source_label=QtWidgets.QLabel(source)
        source_label.setTextFormat(QtCore.Qt.PlainText)
        form.addRow(self.translate('Trimmed surface'),source_label)
        self.loops=QtWidgets.QListWidget()
        self.loops.setObjectName('native-untrim-reviewed-loops')
        for label,index in options:
            row=QtWidgets.QListWidgetItem(label)
            row.setData(QtCore.Qt.UserRole,index)
            row.setFlags(row.flags()|QtCore.Qt.ItemIsUserCheckable)
            row.setCheckState(QtCore.Qt.Unchecked)
            self.loops.addItem(row)
        form.addRow(self.translate('Internal trim loops'),self.loops)
        self.message=QtWidgets.QLabel()
        self.message.setWordWrap(True)
        form.addRow(self.message)
        self.buttons=QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok|QtWidgets.QDialogButtonBox.Cancel)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        form.addRow(self.buttons)
        self.loops.itemChanged.connect(self.refresh)
        self.refresh()

    def refresh(self,*_):
        chosen=[self.loops.item(i).data(QtCore.Qt.UserRole) for i in range(self.loops.count())
                if self.loops.item(i).checkState()==QtCore.Qt.Checked]
        self.candidate=None
        region=None
        if not 2<=len(chosen)<=16:
            self.message.setText(self.translate('Select two to sixteen inner trim loops.'))
        else:
            try:
                self.candidate,region=self.build(chosen)
                self.message.setText(self.translate('The preview shows only the reviewed regions to restore.'))
            except (ValueError,RuntimeError) as error:
                message=str(error)
                _,sep,reason=message.partition(': ')
                translated=self.translate(reason)
                self.message.setText(translated if sep and translated!=reason else self.translate(message))
        self.buttons.button(QtWidgets.QDialogButtonBox.Ok).setEnabled(self.candidate is not None)
        self.preview(region,chosen)

    def accept(self):
        if self.candidate is not None:
            super().accept()
