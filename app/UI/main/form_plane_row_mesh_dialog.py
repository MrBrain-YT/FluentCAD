"""Transactional independent row refinement and native ragged cage editor."""
from copy import deepcopy
from dataclasses import replace
from uuid import uuid4
from PySide6 import QtCore,QtWidgets

from UI.main.panel_inputs import run_viewport_tool
from UI.main.form_display_shortcuts import FormDisplayShortcuts
from UI.main.form_cross_edge_picker import FormCrossEdgePicker
from UI.main.bezier_control_pick import visible_control_pole
from UI.main.form_row_mesh_preview import FormRowMeshPreview
from UI.model.document_units import LENGTH_UNITS
from UI.model.form_plane import (FORM_PLANE_KIND,DEGREE,MAX_SPANS,form_chart,transform_cage,
    _LOCAL_REFINEMENTS,CREASE_FIELDS,FORM_EXTENSION_FIELDS,POINT_PAIR,POINT_PAIR_AXIS,FORM_PLANE_WEIGHTED_METRIC)
from UI.model.form_plane_row_mesh import FORM_PLANE_ROW_MESH,FORM_PLANE_ROW_MESH_AXIS,insert_row_mesh_knot
from UI.model.form_plane_output import FORM_PLANE_OUTPUT_KIND
from UI.model.feature_graph import Feature
from UI.model.form_body_preflight import inspect_form_body

ROW_MESH_TITLE='Independent Local Form Rows…'


def supports_row_mesh(args):
    if ({*(_LOCAL_REFINEMENTS-{FORM_PLANE_ROW_MESH,FORM_PLANE_ROW_MESH_AXIS,'local_row'}),*CREASE_FIELDS,*FORM_EXTENSION_FIELDS,
            'interior_point',POINT_PAIR,POINT_PAIR_AXIS,'global_knots',FORM_PLANE_WEIGHTED_METRIC}&args.keys()):
        return False
    try:chart=form_chart(args)
    except (ValueError,RuntimeError):return False
    if FORM_PLANE_ROW_MESH in args or 'local_row' in args:return True
    return any(len(along)-(2*DEGREE+1)<MAX_SPANS and any((across[r],across[r+DEGREE+1])!=(0.,1.)
                     for r in range(len(across)-DEGREE-1))
               for along,across in ((chart.u_knots,chart.v_knots),(chart.v_knots,chart.u_knots)))


class RowMeshPicker(FormCrossEdgePicker):
    def __init__(self,owner,dialog,preview):
        self.dialog,self.preview=dialog,preview;self.owner=owner;self.enabled=False
        super().__init__(owner.action_manager.plotter,getattr(owner,'mouse_navigation',None),self.is_armed,self.pick)

    def is_armed(self):
        panel=getattr(self.owner,'panel_inputs',None)
        active=getattr(panel,'active_dialog',None) is self.dialog if panel else self.dialog.isActiveWindow()
        return (self.enabled and active and self.dialog.current() and self.dialog.display.currentData()!='smooth'
                and bool(self.preview.sites))

    def hit(self,position):
        keys=tuple(self.preview.sites)
        index=visible_control_pole(self.view,position,list(self.preview.sites.values()),require_unique=True)
        return keys[index] if index is not None else None

    def disarm(self):
        self.enabled=False;self.interrupt();self.preview.mark_hover(None)
        self.dialog.pick.setText(self.dialog.tr_text('Pick Pole in Viewport'))

    def toggle(self):
        if self.enabled:self.disarm();return
        if self.dialog.display.currentData()=='smooth' or not self.dialog.current():return
        self.enabled=True;self.dialog.pick.setText(self.dialog.tr_text('Stop picking pole'))
        self.dialog.status.setText(self.dialog.tr_text('Click a visible authored control point.'))

    def pick(self,position):
        key=self.hit(position) if self.is_armed() else None
        if key is None:
            self.dialog.status.setText(self.dialog.tr_text('No unique visible authored control point.'));return
        self.disarm();self.dialog.select_key(key)

    def eventFilter(self,watched,event):
        kind=event.type();events=QtCore.QEvent.Type
        if watched is self.view:
            if (kind==events.MouseMove and self.is_armed() and event.buttons()==QtCore.Qt.NoButton
                    and getattr(self.navigation,'mode',None) is None):
                self.preview.mark_hover(self.hit(event.position()))
            elif kind in (events.Leave,events.Hide,events.Resize,events.Wheel,events.UngrabMouse,events.MouseButtonPress):
                self.preview.mark_hover(None)
        return super().eventFilter(watched,event)

    def close(self):
        self.disarm();super().close()


class FormRowMeshDialog(QtWidgets.QDialog):
    def __init__(self,owner,initial,current,review,preview,prepare_finish,*,can_finish):
        super().__init__(owner.window)
        self.owner,self.current,self.review,self.preview,self.prepare_finish=owner,current,review,preview,prepare_finish
        self.tr_text=getattr(getattr(owner,'shell_language',None),'text',str)
        self.initial=deepcopy(initial);self.draft=deepcopy(initial);self.candidate=self.approved=None
        self.generation=0;self.selection=None;self.picker=None;self.failed=False;self.finished_surface=False
        self.setObjectName('formPlaneRowMeshTool');tr=self.tr_text;self.setWindowTitle(tr(ROW_MESH_TITLE))
        scale=LENGTH_UNITS[owner.action_manager.document_units];self.scale=scale
        layout=QtWidgets.QVBoxLayout(self);note=QtWidgets.QLabel(tr('Refine original rows independently. Exact insertion preserves the surface; move only an authored control point.'));note.setWordWrap(True);layout.addWidget(note)
        form=QtWidgets.QFormLayout();form.setRowWrapPolicy(QtWidgets.QFormLayout.WrapLongRows);layout.addLayout(form)
        self.display=QtWidgets.QComboBox()
        for key,label in (('cage','Box Display'),('frame','Control Frame Display'),('smooth','Smooth Display')):self.display.addItem(tr(label),key)
        self.display.setCurrentIndex(1);form.addRow(tr('Display Mode'),self.display)
        self.axis=QtWidgets.QComboBox()
        for value,label in (('u','U rows'),('v','V columns')):self.axis.addItem(tr(label),value)
        self.axis.setCurrentIndex(self.axis.findData(initial.get(FORM_PLANE_ROW_MESH_AXIS,'u')))
        form.addRow(tr('Local refinement direction'),self.axis)
        self.insertion_row=QtWidgets.QComboBox();self.station=QtWidgets.QDoubleSpinBox();self.station.setRange(.01,99.99);self.station.setDecimals(4);self.station.setValue(31.);self.station.setSuffix(' %')
        self.insert=QtWidgets.QPushButton(tr('Insert exact local row knot'));form.addRow(tr('Original sequence for insertion'),self.insertion_row);form.addRow(tr('Internal knot'),self.station);form.addRow(self.insert)
        self.row=QtWidgets.QComboBox();self.pole=QtWidgets.QComboBox();self.mode=QtWidgets.QComboBox()
        for key,label in (('vertex','Control point'),('u_edge','U edge'),('u_row','U row')):self.mode.addItem(tr(label),key)
        self.pick=QtWidgets.QPushButton(tr('Pick Pole in Viewport'));form.addRow(tr('Original control sequence'),self.row);form.addRow(tr('Selection'),self.mode);form.addRow(tr('Authored control point'),self.pole);form.addRow(self.pick)
        self.vectors=[]
        for axis in 'XYZ':
            spin=QtWidgets.QDoubleSpinBox();spin.setRange(-100000./scale,100000./scale);spin.setDecimals(5);self.vectors.append(spin);form.addRow(tr('Local offset {axis}').format(axis=axis),spin)
        self.move=QtWidgets.QPushButton(tr('Move selected controls'));form.addRow(self.move)
        self.status=QtWidgets.QLabel();self.status.setWordWrap(True);layout.addWidget(self.status)
        self.keep=QtWidgets.QPushButton(tr('Keep last verified shape'));self.keep.setVisible(False);layout.addWidget(self.keep)
        buttons=QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok|QtWidgets.QDialogButtonBox.Cancel)
        self.confirm=buttons.button(QtWidgets.QDialogButtonBox.Ok);self.finish=buttons.addButton(tr('Finish Form'),QtWidgets.QDialogButtonBox.ActionRole);self.can_finish=can_finish
        self.finish.setVisible(can_finish);layout.addWidget(buttons)
        self.insert.clicked.connect(self.insert_knot);self.move.clicked.connect(self.move_controls)
        self.axis.currentIndexChanged.connect(lambda _:self.refresh_rows());self.row.currentIndexChanged.connect(self.refresh_poles);self.mode.currentIndexChanged.connect(self.refresh_poles)
        self.pole.currentIndexChanged.connect(self.select_numeric);self.display.currentIndexChanged.connect(self.change_display)
        for spin in self.vectors:spin.valueChanged.connect(self.sync)
        self.keep.clicked.connect(self.keep_verified);buttons.accepted.connect(self.accept);buttons.rejected.connect(self.reject);self.finish.clicked.connect(self.finish_form)
        self.refresh_rows();self.sync()

    def refresh_rows(self,row=None):
        chart=form_chart(self.draft);axis=self.axis.currentData()
        frozen=FORM_PLANE_ROW_MESH in self.draft or 'local_row' in self.draft
        self.axis.setEnabled(not frozen)
        if frozen:
            with QtCore.QSignalBlocker(self.axis):self.axis.setCurrentIndex(self.axis.findData(self.draft.get(FORM_PLANE_ROW_MESH_AXIS,'u')))
            axis=self.axis.currentData()
        across=chart.v_knots if axis=='u' else chart.u_knots
        # Before the first V insertion the coarse cage is still the ordinary
        # U-oriented FormChart; permit insertion but not selection by a wrong index.
        self.axis_ready=axis=='u' or frozen
        self.mode.setItemText(1,self.tr_text('U edge' if axis=='u' else 'V edge'))
        self.mode.setItemText(2,self.tr_text('U row' if axis=='u' else 'V column'))
        with QtCore.QSignalBlocker(self.row),QtCore.QSignalBlocker(self.insertion_row):
            self.row.clear();self.insertion_row.clear()
            if self.axis_ready:
                for r,controls in enumerate(chart.control_rows):self.row.addItem(f'{r+1} ({len(controls)})',r)
            for r in range(len(across)-DEGREE-1):
                if (across[r],across[r+DEGREE+1])!=(0.,1.):self.insertion_row.addItem(str(r+1),r)
            if row is not None:self.row.setCurrentIndex(self.row.findData(row));self.insertion_row.setCurrentIndex(self.insertion_row.findData(row))
        self.refresh_poles()

    def refresh_poles(self):
        if self.picker:self.picker.disarm()
        self.selection=None;chart=form_chart(self.draft);row=self.row.currentData()
        with QtCore.QSignalBlocker(self.pole):
            self.pole.clear();self.pole.addItem(self.tr_text('Choose a fresh control point'),None)
            if row is not None:
                count=len(chart.control_rows[row])-(1 if self.mode.currentData()=='u_edge' else 0)
                for i in range(count):self.pole.addItem(str(i+1),i)
        self.preview.mark_selected(None,self.mode.currentData());self.reset_vectors();self.sync()

    def reset_vectors(self):
        for spin in self.vectors:
            with QtCore.QSignalBlocker(spin):spin.setValue(0.)

    def select_numeric(self):
        row,pole=self.row.currentData(),self.pole.currentData()
        self.selection=(self.generation,row,pole,self.mode.currentData()) if row is not None and pole is not None else None
        self.reset_vectors();self.preview.mark_selected((row,pole) if self.selection else None,self.mode.currentData());self.sync()

    def select_key(self,key):
        row,pole=key
        self.row.setCurrentIndex(self.row.findData(row));item=self.pole.findData(pole)
        if item>=0:
            self.pole.setCurrentIndex(item);self.select_numeric()
        else:self.status.setText(self.tr_text('Choose the start point of a control edge or face.'))

    def sync(self):
        current=self.current();verified=self.candidate is not None and not self.failed and current
        self.confirm.setEnabled(verified and self.draft!=self.initial);self.finish.setEnabled(verified and self.can_finish and FORM_PLANE_ROW_MESH in self.draft)
        self.insert.setEnabled(current and not self.failed and self.insertion_row.currentData() is not None)
        self.row.setEnabled(self.axis_ready);self.pole.setEnabled(self.axis_ready);self.mode.setEnabled(self.axis_ready)
        self.move.setEnabled(verified and self.axis_ready and self.selection is not None and self.selection[0]==self.generation and any(spin.value() for spin in self.vectors))
        self.pick.setEnabled(verified and self.axis_ready and self.picker is not None and self.display.currentData()!='smooth')
        self.keep.setVisible(self.failed)

    def change_display(self):
        if self.picker and self.display.currentData()=='smooth':self.picker.disarm()
        self.preview.set_mode(self.display.currentData());self.preview.plotter.render();self.sync()

    def verify(self,args):
        if not self.current():raise ValueError('The Form Plane changed. Reopen the independent local row editor.')
        candidate=self.review(args,self.display.currentData())
        self.candidate=candidate;self.draft=deepcopy(args);self.failed=False
        chart=form_chart(args);count=sum(len(row) for row in chart.control_rows)
        self.status.setText(self.tr_text('Verified native surface: {count} authored controls.').format(count=count));self.sync()

    def fail(self,error):
        self.failed=True;self.status.setText(self.tr_text(str(error)));self.sync()

    def keep_verified(self):
        self.failed=False;self.reset_vectors();self.status.setText(self.tr_text('Last verified shape retained.'));self.sync()

    def insert_knot(self):
        try:
            row=self.insertion_row.currentData();proposal=insert_row_mesh_knot(self.draft,row,self.station.value()/100.,axis=self.axis.currentData())
            self.verify(proposal)
            # Even exact no-op insertion changes authored pole indices.
            self.generation+=1;self.refresh_rows(row)
        except (ValueError,RuntimeError) as error:self.fail(error)

    def move_controls(self):
        if not self.current() or self.failed or self.selection is None or self.selection[0]!=self.generation:return
        _,row,pole,mode=self.selection
        try:
            proposal=transform_cage(self.draft,row,pole,mode,translation=[spin.value()*self.scale for spin in self.vectors],
                                    rotation_axis='z',degrees=0.,factor=1.)
            self.verify(proposal);self.reset_vectors();self.preview.mark_selected((row,pole),mode);self.sync()
        except (ValueError,RuntimeError) as error:self.fail(error)

    def accept(self):
        if self.candidate is not None and not self.failed and self.current() and self.draft!=self.initial:
            self.approved=self.candidate;super().accept()

    def finish_form(self):
        if self.candidate is None or self.failed or not self.current() or not self.can_finish:return
        try:self.approved=self.prepare_finish(self.candidate);self.finished_surface=True;super().accept()
        except (ValueError,RuntimeError) as error:self.fail(error)


def open_form_plane_row_mesh(owner,*,edit_id):
    manager=owner.action_manager;tr=getattr(getattr(owner,'shell_language',None),'text',str)
    if not owner._direct_model_allowed() or manager.active_component_occurrence is not None:return False
    graph=manager.parametric_graph;step=graph.feature_step(edit_id) if graph is not None else None
    if step is None or step.kind!=FORM_PLANE_KIND or step.suppressed or step.id not in graph.results or not supports_row_mesh(step.parameters):
        owner.report_status(tr('Choose an editable Form Plane with independent local row support.'));return False
    baseline=owner._model_edit_baseline(manager,graph);plotter=manager.plotter;scene=getattr(owner,'surface_body_scene',None);units=manager.document_units
    outputs={item.id for item in graph.features if item.kind==FORM_PLANE_OUTPUT_KIND and item.input_id==step.id}
    frame=graph.results.get(step.input_id) if step.input_id is not None else None
    preview=FormRowMeshPreview(plotter,uuid4().hex);hidden={}
    def current():
        return baseline() and manager.document_units==units and manager.active_component_occurrence is None and manager.plotter is plotter and getattr(owner,'surface_body_scene',None) is scene
    def restore():
        preview.reset()
        if scene is not None:
            visible={key for key,_,shown in scene.visible_rows() if shown}
            for key,actor in hidden.items():
                if key in visible and scene.actors.get(key) is actor:actor.SetVisibility(True)
        hidden.clear();manager.refresh_camera_clipping();plotter.render()
    def review(args,mode):
        candidate=graph.replacing(replace(step,parameters=args)) if args!=step.parameters else graph
        if (step.id not in candidate.results or candidate.blocked.keys()-graph.blocked.keys()
                or any(issues.keys()-graph.link_issues.get(key,{}).keys() for key,issues in candidate.link_issues.items())):
            raise ValueError('The independent local rows would leave a dependent feature unresolved.')
        preview.show(candidate.results[step.id].face,args,frame,mode)
        if scene is not None:
            for key in (step.id,*outputs):
                actor=scene.actors.get(key)
                if actor is not None and actor.GetVisibility():hidden[key]=actor;actor.SetVisibility(False)
        manager.refresh_camera_clipping();plotter.render();return candidate
    def prepare_finish(candidate):
        if outputs or not current():raise ValueError('This Form already has a linked surface.')
        report=inspect_form_body(candidate,step.id)
        if not report.passed:raise ValueError(report.issue.message)
        result=Feature.create(tr('Surface from {name}').format(name=step.name),FORM_PLANE_OUTPUT_KIND,{},step.id)
        finished=candidate.inserting(len(candidate.features),[result])
        if (result.id not in finished.results or finished.blocked.keys()-graph.blocked.keys()
                or any(issues.keys()-graph.link_issues.get(key,{}).keys() for key,issues in finished.link_issues.items())):
            raise ValueError('The linked surface could not be created.')
        checked=inspect_form_body(finished,result.id)
        if not checked.passed:raise ValueError(checked.issue.message)
        return finished
    dialog=FormRowMeshDialog(owner,step.parameters,current,review,preview,prepare_finish,can_finish=not outputs)
    if isinstance(plotter,QtWidgets.QWidget):
        dialog.picker=RowMeshPicker(owner,dialog,preview);dialog.pick.clicked.connect(dialog.picker.toggle)
    keys=FormDisplayShortcuts(owner,dialog,dialog.display.setCurrentIndex)
    try:
        dialog.verify(step.parameters)
        accepted=run_viewport_tool(owner,dialog)==QtWidgets.QDialog.Accepted
    except (ValueError,RuntimeError) as error:
        owner.report_status(tr(str(error)));accepted=False
    finally:
        keys.close()
        if dialog.picker:dialog.picker.close()
        restore();dialog.deleteLater()
    if not accepted or dialog.approved is None or not current() or not owner._direct_model_allowed():return False
    if dialog.approved is graph:return False
    if manager.install_parametric_graph(dialog.approved,allow_empty=True,preserve_camera=True) is False:return False
    owner.report_status(tr('Linked surface created. The Form remains editable in history.' if dialog.finished_surface else 'Independent local Form rows saved.'));return True
