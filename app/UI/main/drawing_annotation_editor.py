"""Stage native A4 annotation rows, review the whole sheet, then commit once."""

from copy import deepcopy
from dataclasses import replace
from uuid import uuid4

from PySide6 import QtCore, QtWidgets

from UI.main.drawing_annotation_canvas import DrawingAnnotationCanvas
from UI.main.drawing_dimension_dialog import sheet_dimensions, validate_drawing_sheet
from UI.main.external_component_commands import _document_context, _translate
from UI.model.drawing_annotation_anchors import drawing_anchors, projection_frame, resolve_drawing_anchor
from UI.model.drawing_annotations import (
    ANNOTATION_MODES, CHILD_VIEW_KINDS, CIRCULAR_MODES, DRAWING_ANNOTATIONS_KIND,
    LINEAR_MODES, MAX_ANNOTATIONS, MAX_TARGETS, SERIES_MODES, rebuild_drawing_annotations,
)
from UI.model.drawing_base_view import DRAWING_BASE_VIEW_KIND
from UI.model.drawing_detail_view import DetailDrawingView
from UI.model.drawing_section_view import AssociatedSectionView
from UI.model.drawing_svg import drawing_sheet_rows
from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies

MODES={
    'horizontal':'Horizontal dimension','vertical':'Vertical dimension','aligned':'Aligned dimension',
    'chain':'Chain dimensions','baseline':'Baseline dimensions','ordinate':'Ordinate coordinates',
    'radius':'Radius','diameter':'Diameter','angle':'Angular dimension','table':'Circular feature table','note':'Sheet note','title':'Title block',
}
SIDES={'bottom':'Bottom','top':'Top','left':'Left','right':'Right','near':'First side','far':'Opposite side'}
ANCHOR_KIND={'vertex':'Vertex','circle':'Circle centre'}


class DrawingAnnotationEditor(QtWidgets.QDialog):
    def __init__(self,owner,graph,base_id,existing,current,tr):
        super().__init__(owner.window)
        self.setObjectName('drawingAnnotationEditor')
        self.setProperty('anchorUnderCube',True)
        self.setWindowTitle(tr('Drawing Annotations'))
        self.graph,self.base_id,self.existing,self.current,self.text=graph,base_id,existing,current,tr
        self.base=graph.results[base_id]
        self.children={step.id:graph.results[step.id] for step in graph.features
                       if step.input_id==base_id and step.kind in CHILD_VIEW_KINDS and not step.suppressed
                       and step.id in graph.results}
        self.child_names={step.id:step.name for step in graph.features if step.id in self.children}
        self.saved_rows=deepcopy(existing.parameters['annotations']) if existing is not None else []
        self.rows=deepcopy(self.saved_rows)
        self.cache={}
        self.anchor_rows=[]
        self.picks=[]
        self.origin=None
        self.missing=0
        self.candidate=None
        self.reviewed=None
        self.identity=None
        self.loading=False
        self.dirty=False

        self.form=QtWidgets.QFormLayout(self)
        self.form.setRowWrapPolicy(QtWidgets.QFormLayout.WrapLongRows)
        self.rows_box=QtWidgets.QComboBox()
        self.rows_box.setObjectName('drawingAnnotationRows')
        self.form.addRow(tr('Annotations on this sheet'),self.rows_box)
        self.mode=QtWidgets.QComboBox()
        for value in ANNOTATION_MODES:
            self.mode.addItem(tr(MODES[value]),value)
        self.form.addRow(tr('Annotation type'),self.mode)
        self.view=QtWidgets.QComboBox()
        self.view.addItem(tr('Base drawing view'),None)
        for key in self.children:
            self.view.addItem(self.child_names[key],key)
        self.form.addRow(tr('Source drawing view'),self.view)

        self.anchor=QtWidgets.QComboBox()
        self.anchor.setObjectName('drawingAnnotationAnchor')
        self.add=QtWidgets.QPushButton(tr('Add anchor'))
        self.set_origin=QtWidgets.QPushButton(tr('Set table origin'))
        self.clear=QtWidgets.QPushButton(tr('Clear anchors'))
        self.form.addRow(tr('Exact drawing anchors'), self.anchor)
        self.anchor_buttons=self._buttons(self.add,self.set_origin,self.clear)
        self.form.addRow(self.anchor_buttons)
        self.anchor_status=QtWidgets.QLabel()
        self.anchor_status.setWordWrap(True)
        self.anchor_status.setTextFormat(QtCore.Qt.PlainText)
        self.form.addRow(self.anchor_status)

        self.side=QtWidgets.QComboBox()
        self.offset=self._number(MIN_GAP,55.,8.,.5,' mm')
        self.pitch=self._number(5.,20.,7.,.5,' mm')
        self.angle=self._number(-180.,180.,30.,5.,'°')
        self.form.addRow(tr('Paper side'), self.side)
        self.form.addRow(tr('Paper offset'),self.offset)
        self.form.addRow(tr('Row spacing'),self.pitch)
        self.form.addRow(tr('Leader angle'),self.angle)
        self.reflex=QtWidgets.QCheckBox(tr('Show the reflex angle'))
        self.form.addRow(self.reflex)

        self.unit=QtWidgets.QComboBox()
        for unit in ('mm','in'):
            self.unit.addItem(unit,unit)
        self.precision=QtWidgets.QSpinBox()
        self.precision.setRange(0,5)
        self.precision.setValue(2)
        self.style_widget=self._buttons(self.unit,self.precision)
        self.precision.setAccessibleName(tr('Decimal places'))
        self.form.addRow(tr('Units and precision'),self.style_widget)
        self.tolerance=QtWidgets.QComboBox()
        for label,kind in (('None','none'),('Symmetric','symmetric'),('Upper and lower deviations','deviation')):
            self.tolerance.addItem(tr(label),kind)
        self.plus=self._number(0.,20.,.1,.01,' mm',decimals=5)
        self.minus=self._number(0.,20.,.1,.01,' mm',decimals=5)
        self.plus.setAccessibleName(tr('Upper deviation in model millimetres'))
        self.minus.setAccessibleName(tr('Lower deviation in model millimetres'))
        self.form.addRow(tr('Tolerance'),self.tolerance)
        self.form.addRow(tr('Tolerance amount or upper deviation'),self.plus)
        self.form.addRow(tr('Lower deviation'),self.minus)

        self.place_x=self._number(-138.,138.,-50.,2.,' mm')
        self.place_y=self._number(-95.,95.,-28.,2.,' mm')
        self.place_x.setAccessibleName(tr('Paper X'))
        self.place_y.setAccessibleName(tr('Paper Y'))
        self.placement=self._buttons(self.place_x,self.place_y)
        self.form.addRow(tr('Paper position X/Y'),self.placement)
        self.pick_location=QtWidgets.QCheckBox(tr('Pick position on sheet'))
        self.form.addRow(self.pick_location)
        self.caption=QtWidgets.QLineEdit()
        self.caption.setMaxLength(64)
        self.form.addRow(tr('Note text'),self.caption)
        self.prefix=QtWidgets.QLineEdit('C')
        self.prefix.setMaxLength(3)
        self.first=QtWidgets.QSpinBox()
        self.first.setRange(1,900)
        self.table_tags=self._buttons(self.prefix,self.first)
        self.prefix.setAccessibleName(tr('Circular feature prefix'))
        self.first.setAccessibleName(tr('First circular feature number'))
        self.form.addRow(tr('Table labels'),self.table_tags)
        self.title_fields={}
        for name,label,length in (('title','Drawing title',37),('number','Drawing number',17),
                                  ('revision','Drawing revision',7),('author','Drawn by',31)):
            field=QtWidgets.QLineEdit()
            field.setMaxLength(length)
            self.title_fields[name]=field
            self.form.addRow(tr(label),field)
        self.title_language=QtWidgets.QComboBox()
        self.title_language.addItem(tr('Russian'),'ru')
        self.title_language.addItem(tr('English'),'en')
        self.form.addRow(tr('Title block language'),self.title_language)

        self.canvas=DrawingAnnotationCanvas()
        self.form.addRow(self.canvas)
        self.stage=QtWidgets.QPushButton(tr('Stage annotation'))
        self.remove=QtWidgets.QPushButton(tr('Remove annotation'))
        self.reset_row=QtWidgets.QPushButton(tr('Discard row edits'))
        self.form.addRow(self._buttons(self.stage,self.remove,self.reset_row))
        self.message=QtWidgets.QLabel()
        self.message.setWordWrap(True)
        self.message.setTextFormat(QtCore.Qt.PlainText)
        self.form.addRow(self.message)
        buttons=QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok|QtWidgets.QDialogButtonBox.Cancel)
        self.ok=buttons.button(QtWidgets.QDialogButtonBox.Ok)
        self.ok.setText(tr('Apply annotations'))
        self.form.addRow(buttons)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)

        self.rows_box.currentIndexChanged.connect(self._select_row)
        self.mode.currentIndexChanged.connect(self._mode_changed)
        self.view.currentIndexChanged.connect(self._view_changed)
        self.tolerance.currentIndexChanged.connect(self._change)
        self.reflex.toggled.connect(self._change)
        for widget in (self.side,self.unit,self.title_language):
            widget.currentIndexChanged.connect(self._change)
        for widget in (self.offset,self.angle,self.pitch,self.precision,self.plus,self.minus,self.place_x,self.place_y,self.first):
            widget.valueChanged.connect(self._change)
        for widget in (self.caption,self.prefix,*self.title_fields.values()):
            widget.textChanged.connect(self._change)
        self.stage.clicked.connect(self.stage_row)
        self.remove.clicked.connect(self.remove_row)
        self.reset_row.clicked.connect(lambda:self._select_row(force=True))
        self.add.clicked.connect(self._add_from_menu)
        self.set_origin.clicked.connect(self._choose_table_origin)
        self.clear.clicked.connect(self._clear_picks)
        self.pick_location.toggled.connect(self.canvas.set_paper_mode)
        self.canvas.anchorPicked.connect(self.pick_anchor)
        self.canvas.paperPicked.connect(self._place_on_paper)
        self.canvas.ambiguous.connect(lambda:self.message.setText(tr('Several anchors are close together. Choose one by coordinate.')))
        self._refresh_list(self.rows[0]['id'] if self.rows else None)
        self._review_rows(mark_ready=False)

    @staticmethod
    def _number(low,high,value,step,suffix,*,decimals=2):
        spin=QtWidgets.QDoubleSpinBox()
        spin.setDecimals(decimals)
        spin.setRange(low,high)
        spin.setValue(value)
        spin.setSingleStep(step)
        spin.setSuffix(suffix)
        spin.setKeyboardTracking(False)
        return spin

    @staticmethod
    def _buttons(*widgets):
        container=QtWidgets.QWidget()
        row=QtWidgets.QHBoxLayout(container)
        row.setContentsMargins(0,0,0,0)
        row.setSpacing(4)
        for widget in widgets:
            row.addWidget(widget)
        return container

    def _row(self,identity):
        return next((row for row in self.rows if row['id']==identity),None)

    def _refresh_list(self,identity=None):
        with QtCore.QSignalBlocker(self.rows_box):
            self.rows_box.clear()
            self.rows_box.addItem(self.text('New annotation'),None)
            for i,row in enumerate(self.rows,1):
                suffix=self.child_names.get(row.get('view_id'),self.text('Base drawing view')) if row['mode'] not in ('note','title') else ''
                caption=f"{i}. {self.text(MODES[row['mode']])}"+(f' · {suffix}' if suffix else '')
                self.rows_box.addItem(caption,row['id'])
            self.rows_box.setCurrentIndex(max(0,self.rows_box.findData(identity)))
        self._select_row(force=True)

    def _view_for(self,key):
        if key is None:
            return self.base,(0.,0.)
        child=self.children.get(key)
        if child is None:
            raise ValueError('The source drawing view is unavailable.')
        return child.child,child.offset

    def _anchors_for(self,key):
        if key not in self.cache:
            self.cache[key]=drawing_anchors(self._view_for(key)[0])
        return self.cache[key]

    def _select_row(self,*_,force=False):
        if self.dirty and not force and self.rows_box.currentData()!=self.identity:
            with QtCore.QSignalBlocker(self.rows_box):
                self.rows_box.setCurrentIndex(max(0,self.rows_box.findData(self.identity)))
            self.message.setText(self.text('Stage this annotation or discard the row edits before changing rows.'))
            return
        self.loading=True
        try:
            row=self._row(self.rows_box.currentData())
            self.identity=row['id'] if row else None
            self.mode.setCurrentIndex(max(0,self.mode.findData(row['mode'] if row else 'horizontal')))
            source=row.get('view_id') if row else None
            view_index=self.view.findData(source)
            self.view.setCurrentIndex(max(0,view_index))
            self._populate_sides()
            side=row.get('side') if row else None
            if side is not None:
                self.side.setCurrentIndex(max(0,self.side.findData(side)))
            values=row or {}
            for widget,name,default in ((self.offset,'offset',8.),(self.pitch,'pitch',7.),(self.angle,'angle',30.),
                                        (self.first,'first',1)):
                widget.setValue(values.get(name,default))
            style=values.get('style',DEFAULT_STYLE)
            self.unit.setCurrentIndex(self.unit.findData(style['unit']))
            self.precision.setValue(style['precision'])
            tolerance=style['tolerance']
            self.tolerance.setCurrentIndex(self.tolerance.findData(tolerance['kind']))
            self.plus.setValue(tolerance.get('plus',tolerance.get('amount',.1)))
            self.minus.setValue(tolerance.get('minus',.1))
            self.caption.setText(values.get('caption',''))
            self.reflex.setChecked(values.get('reflex',False))
            self.prefix.setText(values.get('prefix','C'))
            title=values.get('fields',{})
            for name,field in self.title_fields.items():
                field.setText(title.get(name,''))
            default_language='ru' if self.text('Title block')!='Title block' else 'en'
            self.title_language.setCurrentIndex(self.title_language.findData(title.get('language',default_language)))
            x,y=values.get('paper',(-50.,-28.))
            self.place_x.setValue(x)
            self.place_y.setValue(y)
            self.pick_location.setChecked(False)
            self.picks=[]
            self.origin=None
            self.missing=0
            refs=values.get('anchors',())
            try:
                # A suppressed child can be repaired from the editor, but
                # never by substituting the base view silently.
                if (source is not None and view_index<0) or (row and row['mode'] not in ('note','title')
                        and projection_frame(self._view_for(source)[0])!=row.get('frame')):
                    raise ValueError('The original drawing view or direction is unavailable.')
                catalog=self._anchors_for(source) if refs else ()
                for ref in refs:
                    try:
                        self.picks.append(resolve_drawing_anchor(catalog,ref))
                    except ValueError:
                        self.missing+=1
                if 'origin' in values:
                    try:
                        self.origin=resolve_drawing_anchor(catalog,values['origin'])
                    except ValueError:
                        self.missing+=1
            except ValueError:
                self.missing=len(refs)+int('origin' in values)
            self._populate_anchors()
        finally:
            self.loading=False
        self.dirty=False
        self._update_controls()

    def _populate_sides(self):
        choices={'horizontal':('bottom','top'),'vertical':('right','left'),'aligned':('near','far')}
        current=self.side.currentData()
        with QtCore.QSignalBlocker(self.side):
            self.side.clear()
            for name in choices.get(self.mode.currentData(),('bottom','top','left','right')):
                self.side.addItem(self.text(SIDES[name]),name)
            self.side.setCurrentIndex(max(0,self.side.findData(current)))

    def _populate_anchors(self):
        self.anchor_rows=[]
        with QtCore.QSignalBlocker(self.anchor):
            self.anchor.clear()
            self.anchor.addItem(self.text('Choose a visible anchor…'),-1)
            if self.mode.currentData() in ('note','title'):
                return
            try:
                available=self._anchors_for(self.view.currentData())
                for point in available:
                    x,y=point.xy
                    caption=f'{self.text(ANCHOR_KIND[point.kind])} ({x:.5g}, {y:.5g})'
                    if point.radius is not None:
                        caption+=f' · ⌀{2.*point.radius:.5g}'
                    self.anchor.addItem(caption,len(self.anchor_rows))
                    self.anchor_rows.append(point)
            except ValueError as exc:
                self.message.setText(self.text(str(exc)))

    def _view_changed(self,*_):
        if not self.loading:
            self.picks.clear()
            self.origin=None
            self.missing=0
            self._populate_anchors()
            self._change()

    def _mode_changed(self,*_):
        if not self.loading:
            self._populate_sides()
            self._populate_anchors()
            self._change()

    def _change(self,*_):
        if self.loading:
            return
        self.dirty=True
        self._update_controls()

    def _clear_picks(self):
        self.picks.clear()
        self.origin=None
        self.missing=0
        self._change()

    def _add_from_menu(self):
        index=self.anchor.currentData()
        if type(index) is int and 0<=index<len(self.anchor_rows):
            self.pick_anchor(self.anchor_rows[index])

    def pick_anchor(self,anchor):
        mode=self.mode.currentData()
        if mode in ('note','title') or anchor not in self.anchor_rows:
            return
        if mode in CIRCULAR_MODES or mode=='table':
            if anchor.kind!='circle':
                self.message.setText(self.text('This annotation needs a circular anchor.'))
                return
        if mode=='angle' and anchor.kind!='vertex':
            self.message.setText(self.text('An angle requires three visible vertices.'))
            return
        limit=1 if mode in CIRCULAR_MODES else 2 if mode in LINEAR_MODES else 3 if mode=='angle' else MAX_TARGETS
        if anchor in self.picks:
            self.picks.remove(anchor)
        elif len(self.picks)<limit:
            self.picks.append(anchor)
        else:
            self.message.setText(self.text('Clear an anchor before adding another.'))
            return
        self._change()

    def _choose_table_origin(self):
        index=self.anchor.currentData()
        if type(index) is int and 0<=index<len(self.anchor_rows):
            self.origin=self.anchor_rows[index]
            self._change()

    def _place_on_paper(self,value):
        x,y=value
        if (self.place_x.minimum()<=x<=self.place_x.maximum()
                and self.place_y.minimum()<=y<=self.place_y.maximum()):
            with QtCore.QSignalBlocker(self.place_x),QtCore.QSignalBlocker(self.place_y):
                self.place_x.setValue(x)
                self.place_y.setValue(y)
            self.pick_location.setChecked(False)
            self._change()

    def _update_controls(self):
        tr=self.text
        mode=self.mode.currentData()
        geom=mode not in ('note','title')
        measured=mode in LINEAR_MODES or mode in SERIES_MODES
        tolerance=mode in (*LINEAR_MODES,'chain','baseline',*CIRCULAR_MODES)
        paper=mode in ('note','table')
        any_inputs=bool(self.anchor_rows)
        for control, visible in (
                (self.view,geom),(self.anchor,geom),(self.anchor_buttons,geom),(self.anchor_status,geom),
                (self.side,measured),(self.offset,geom and mode!='table'),(self.pitch,mode in SERIES_MODES and mode!='chain'),
                (self.angle,mode in CIRCULAR_MODES),(self.reflex,mode=='angle'),(self.style_widget,geom),(self.tolerance,tolerance),
                (self.plus,tolerance and self.tolerance.currentData()!='none'),
                (self.minus,tolerance and self.tolerance.currentData()=='deviation'),
                (self.placement,paper),(self.pick_location,paper),(self.caption,mode=='note'),(self.table_tags,mode=='table')):
            self.form.setRowVisible(control,visible)
        for field in (*self.title_fields.values(),self.title_language):
            self.form.setRowVisible(field,mode=='title')
        self.unit.setEnabled(mode!='angle')
        self.set_origin.setVisible(mode=='table')
        self.add.setEnabled(any_inputs)
        self.set_origin.setEnabled(any_inputs)
        self.clear.setEnabled(bool(self.picks or self.origin or self.missing))
        if not paper and self.pick_location.isChecked():
            self.pick_location.setChecked(False)
        if self.missing:
            summary=tr('Saved anchors are unavailable. Clear the anchors, then select every anchor again.')
        else:
            summary=tr('Anchors selected: {count}.').format(count=len(self.picks))
            if mode=='angle':
                summary+=' '+tr('Pick the common vertex first, then both other ends.')
            if self.origin is not None and mode=='table':
                summary+=' '+tr('Table origin: ({x:.5g}, {y:.5g}).').format(x=self.origin.xy[0],y=self.origin.xy[1])
        self.anchor_status.setText(summary)
        self.remove.setEnabled(self.identity is not None)
        self.reset_row.setEnabled(self.dirty)
        self.ok.setEnabled(self.candidate is not None and not self.dirty)
        if self.dirty:
            self.message.setText(tr('Stage this annotation or discard the row edits before applying.'))
        view,offset=self._view_for(self.view.currentData())
        visible=self.anchor_rows if geom else ()
        self.canvas.set_picks(view,offset,visible,(*self.picks,*((self.origin,) if self.origin else ())))

    def _style(self):
        mode=self.mode.currentData()
        active=mode in (*LINEAR_MODES,'chain','baseline',*CIRCULAR_MODES)
        kind=self.tolerance.currentData() if active else 'none'
        tolerance={'kind':kind}
        if kind=='symmetric':
            tolerance['amount']=self.plus.value()
        elif kind=='deviation':
            tolerance.update(plus=self.plus.value(),minus=self.minus.value())
        return {'unit':'mm' if mode=='angle' else self.unit.currentData(),'precision':self.precision.value(),'tolerance':tolerance}

    def _record(self):
        identity=self.identity or uuid4().hex[:12]
        mode=self.mode.currentData()
        item={'id':identity,'mode':mode}
        if mode=='note':
            return {**item,'caption':self.caption.text(),'paper':[self.place_x.value(),self.place_y.value()]}
        if mode=='title':
            return {**item,'fields':{**{name:field.text() for name,field in self.title_fields.items()},
                                    'language':self.title_language.currentData()}}
        if self.missing:
            raise ValueError('Clear the unavailable anchors, then review the entire row again.')
        key=self.view.currentData()
        view,_=self._view_for(key)
        item.update(view_id=key,frame=projection_frame(view),anchors=[p.reference for p in self.picks],style=self._style())
        if mode in LINEAR_MODES:
            item.update(side=self.side.currentData(),offset=self.offset.value())
        elif mode in SERIES_MODES:
            item.update(side=self.side.currentData(),offset=self.offset.value(),pitch=self.pitch.value())
        elif mode in CIRCULAR_MODES:
            item.update(angle=self.angle.value(),offset=self.offset.value())
        elif mode=='angle':
            item.update(offset=self.offset.value(),reflex=self.reflex.isChecked())
        elif mode=='table':
            if self.origin is None:
                raise ValueError('Choose an explicit vertex or circle centre as the table origin.')
            item.update(origin=self.origin.reference,paper=[self.place_x.value(),self.place_y.value()],
                        first=self.first.value(),prefix=self.prefix.text())
        return item

    def _display(self,annotations):
        geometry=tuple(self.children.values())
        self.canvas.set_views((self.base,(0.,0.)),*((child.child,child.offset) for child in geometry))
        lines,circles,labels,exact=[],[],[],[]
        for child in geometry:
            if isinstance(child,AssociatedSectionView):
                ox,oy=child.offset
                lines.extend((child.cut_line,*child.arrows))
                lines.extend(((p[0]+ox,p[1]+oy),(q[0]+ox,q[1]+oy)) for p,q in child.hatch)
            elif isinstance(child,DetailDrawingView):
                circles.extend((child.parent_circle,child.child_circle))
        prior=sheet_dimensions(self.graph,self.base_id)
        if prior:
            lines.extend(line for item in (*prior.items,*prior.center_marks) for line in item.lines)
            labels.extend((item.caption,item.label_at) for item in prior.items)
        if annotations is not None:
            lines.extend(line for item in annotations.items for line in item.lines)
            lines.extend(line for item in annotations.items for arc in item.arcs for line in arc.preview_lines())
            exact.extend(text for item in annotations.items for text in (*item.texts,*item.ticks))
        self.canvas.set_annotations(lines=lines,circles=circles,labels=labels)
        self.canvas.set_annotation_texts(exact)

    def _prove(self,rows):
        if not self.current():
            raise ValueError('The drawing changed. Reopen Drawing Annotations.')
        annotations = rebuild_drawing_annotations(self.base,{'annotations':rows},self.children) if rows else None
        drawing_sheet_rows(self.base,self.children.values(),dimensions=sheet_dimensions(self.graph,self.base_id),
                           annotations=annotations)
        if self.existing and rows:
            step=replace(self.existing,parameters={'annotations':deepcopy(rows)})
            features=self.graph.features
            index=next(i for i,saved in enumerate(features) if saved.id==step.id)
            earlier={saved.id for saved in features[:index]}
            if feature_dependencies(step).issubset(earlier):
                candidate=self.graph.replacing(step)
            else:
                # A child view may have been added after the annotation set.
                # Move only this sheet's annotation record after its inputs.
                if any(step.id in feature_dependencies(saved) for saved in features[index+1:]):
                    raise ValueError('A downstream feature already depends on the annotation set.')
                order=tuple(saved for saved in features if saved.id!=step.id)+(step,)
                candidate=FeatureGraph(order,self.graph.parameters,previous=self.graph)
        elif self.existing:
            candidate=self.graph.without_features([self.existing])
        elif rows:
            step=Feature.create(self.text('Drawing Annotations'),DRAWING_ANNOTATIONS_KIND,
                                {'annotations':deepcopy(rows)},self.base_id)
            candidate=self.graph.inserting(len(self.graph.features),(step,))
        else:
            candidate=self.graph
        if candidate.blocked.keys()-self.graph.blocked.keys():
            raise ValueError('A reviewed annotation blocked a dependent drawing operation.')
        validate_drawing_sheet(candidate,self.base_id)
        return candidate,annotations

    def _review_rows(self,*,mark_ready=True):
        self.candidate=None
        self.reviewed=None
        try:
            result,value=self._prove(self.rows)
            if mark_ready and self.rows!=self.saved_rows:
                self.candidate=result
            self.reviewed=value
            self._display(value)
            self.message.setText(self.text('Reviewed annotations: {count}.').format(count=len(self.rows)))
        except (ValueError,TypeError,RuntimeError) as exc:
            self.message.setText(self.text(str(exc)))
            try:
                self._display(None)
            except (ValueError,RuntimeError):
                self.canvas.set_views()
                self.canvas.set_annotations()
                self.canvas.set_annotation_texts(())
        self._update_controls()

    def stage_row(self):
        try:
            add=self._record()
            existing=self._row(add['id'])
            if existing is not None:
                rows=[add if row is existing else row for row in self.rows]
            else:
                if len(self.rows)>=MAX_ANNOTATIONS:
                    raise ValueError('One sheet supports at most twenty reviewed annotations.')
                rows=[*self.rows,add]
            result,value=self._prove(rows)
        except (ValueError,TypeError,RuntimeError) as exc:
            self.message.setText(self.text(str(exc)))
            return False
        self.rows=rows
        self.candidate=result if self.rows!=self.saved_rows else None
        self.reviewed=value
        self._refresh_list(add['id'])
        self._display(value)
        self.message.setText(self.text('Reviewed annotations: {count}.').format(count=len(rows)))
        self._update_controls()
        return True

    def remove_row(self):
        if self.identity is None:
            return False
        self.rows=[row for row in self.rows if row['id']!=self.identity]
        self._refresh_list()
        self._review_rows()
        return True

    def accept(self):
        if self.candidate is not None and not self.dirty and self.current():
            super().accept()
        elif not self.current():
            self.message.setText(self.text('The drawing changed. Reopen Drawing Annotations.'))


MIN_GAP=4.
DEFAULT_STYLE={'unit':'mm','precision':2,'tolerance':{'kind':'none'}}


def open_drawing_annotations(owner, *, edit_id=None):
    tr=_translate(owner)
    manager=owner.action_manager
    pin=_document_context(owner)
    graph=pin[1]
    if graph is None or not owner._direct_model_allowed() or manager.active_component_occurrence is not None:
        return False
    existing=graph.feature_step(edit_id) if edit_id is not None else None
    if existing is not None and existing.kind!=DRAWING_ANNOTATIONS_KIND:
        return False
    bases=[step for step in graph.features if step.kind==DRAWING_BASE_VIEW_KIND and step.id in graph.results
           and not step.suppressed and (existing is None or step.id==existing.input_id)]
    if not bases:
        owner.report_status(tr('Create a base drawing view first.'))
        return False
    revision=graph.to_data()

    def current():
        return (owner.action_manager is manager and manager.active_component_occurrence is None
                and all(a is b for a,b in zip(pin,_document_context(owner),strict=True))
                and graph.to_data()==revision)

    editor=None
    try:
        if len(bases)==1:
            base=bases[0]
        else:
            captions={f'{i+1}. {step.name}':step for i,step in enumerate(bases)}
            answer,confirmed=owner.panel_inputs.getItem(owner.window,tr('Drawing Annotations'),
                                                       tr('Base drawing view'),list(captions),0,False)
            if not confirmed:
                return False
            base=captions[answer]
        if not current():
            raise ValueError('The drawing changed. Reopen Drawing Annotations.')
        active=[step for step in graph.features if step.kind==DRAWING_ANNOTATIONS_KIND
                and step.input_id==base.id and not step.suppressed]
        if len(active)>1:
            raise ValueError('This sheet already has a set of drawing annotations.')
        existing=existing if existing is not None else active[0] if active else None
        editor=DrawingAnnotationEditor(owner,graph,base.id,existing,current,tr)
        if owner.exec_viewport_tool(editor)!=QtWidgets.QDialog.Accepted or editor.candidate is None or editor.dirty:
            return False
        if not current() or not owner._direct_model_allowed():
            raise ValueError('The drawing changed. Reopen Drawing Annotations.')
        if manager.install_parametric_graph(editor.candidate,allow_empty=True,preserve_camera=True) is False:
            return False
        owner.report_status(tr('Drawing annotations saved.'))
        return True
    except (ValueError,RuntimeError) as exc:
        owner.report_status(tr(str(exc)))
        return False
    finally:
        if editor is not None:
            editor.deleteLater()
