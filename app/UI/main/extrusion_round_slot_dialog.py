"""Preview a trimmed extrusion before writing one history feature."""
from dataclasses import replace

from PySide6 import QtCore, QtWidgets

from UI.model.feature_graph import Feature
from UI.model.trim_extrusion_round_slot import TRIM_EXTRUSION_ROUND_SLOT_KIND, extrusion_round_slot_trim


class ExtrusionRoundSlotDialog(QtWidgets.QDialog):
    def __init__(self,parent,name,bounds,*,state,build,draw,translate):
        super().__init__(parent)
        self.build,self.draw,self.translate = build,draw,translate
        self.candidate = None
        self.setObjectName('extrusionRoundSlotDialog')
        self.setProperty('anchorUnderCube',True)
        self.setWindowTitle(translate('Round Slot on Extrusion'))
        layout=QtWidgets.QFormLayout(self)
        source=QtWidgets.QLabel(name)
        source.setTextFormat(QtCore.Qt.PlainText)
        layout.addRow(translate('Surface'),source)
        note=QtWidgets.QLabel(translate('U and V are native surface coordinates, not distances in millimeters.'))
        note.setWordWrap(True)
        layout.addRow(note)
        u0,u1,v0,v1=bounds
        width=min(u1-u0,v1-v0)
        limits=(
            ('u','Center U',u0,u1,(u0+u1)*.5),
            ('v','Center V',v0,v1,(v0+v1)*.5),
            ('angle','Angle in UV (degrees)',-180.,180.,0.),
            ('length','Distance between arc centers (UV)',0.,max(u1-u0,v1-v0),width*.24),
            ('radius','End radius (UV)',0.,width*.5,width*.12),
        )
        self.fields={}
        for key,label,low,high,default in limits:
            value=QtWidgets.QDoubleSpinBox()
            value.setObjectName(f'extrusionRoundSlot_{key}')
            value.setDecimals(9 if key!='angle' else 6)
            value.setRange(low,high)
            value.setSingleStep(5. if key=='angle' else max(1.e-9,(high-low)*.02))
            value.setKeyboardTracking(False)
            value.setValue(state.get(key,default))
            self.fields[key]=value
            layout.addRow(translate(label),value)
        self.message=QtWidgets.QLabel()
        self.message.setTextFormat(QtCore.Qt.PlainText)
        self.message.setWordWrap(True)
        layout.addRow(self.message)
        self.buttons=QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addRow(self.buttons)
        self.refresh_timer=QtCore.QTimer(self)
        self.refresh_timer.setSingleShot(True)
        self.refresh_timer.setInterval(100)
        self.refresh_timer.timeout.connect(self.refresh)
        for field in self.fields.values():
            field.valueChanged.connect(self.queue_refresh)
        self.finished.connect(self.refresh_timer.stop)
        self.resize(440,self.sizeHint().height())

    def queue_refresh(self,_value=None):
        self.candidate=None
        self.buttons.button(QtWidgets.QDialogButtonBox.Ok).setEnabled(False)
        self.refresh_timer.start()

    def refresh(self):
        self.refresh_timer.stop()
        self.candidate=None
        rim=None
        self.message.clear()
        try:
            self.candidate,rim=self.build({key:field.value() for key,field in self.fields.items()})
        except (ValueError,RuntimeError) as error:
            original=str(error)
            _,separator,reason=original.partition(': ')
            translated=self.translate(reason) if separator else reason
            self.message.setText(translated if translated!=reason else self.translate(original))
        self.draw(rim)
        self.buttons.button(QtWidgets.QDialogButtonBox.Ok).setEnabled(self.candidate is not None)

    def accept(self):
        # Rebuild against the original document even if an earlier preview was valid.
        self.refresh()
        if self.candidate is not None:
            super().accept()


def open_extrusion_round_slot(owner, *, surface_id=None, edit_id=None):
    if not owner._direct_model_allowed():
        return False
    manager=owner.action_manager
    graph=manager.parametric_graph
    if graph is None or manager.active_component_occurrence is not None:
        return False
    translate=getattr(getattr(owner,'shell_language',None),'text',lambda value:value)
    editing=graph.feature_step(edit_id) if edit_id is not None else None
    if edit_id is not None:
        if editing is None or editing.kind!=TRIM_EXTRUSION_ROUND_SLOT_KIND or edit_id not in graph.results:
            return False
        surface_id=editing.input_id
    source=graph.results.get(surface_id)
    actor_id=edit_id if editing is not None else surface_id
    scene=getattr(owner,'surface_body_scene',None)
    actors=getattr(scene,'actors',{})
    if (actor:=actors.get(actor_id)) is None or not actor.GetVisibility():
        owner.report_status(translate('Show the selected surface in the Browser before editing its slot.'))
        return False
    try:
        bounds=extrusion_round_slot_trim(source)
    except (ValueError,RuntimeError) as error:
        owner.report_status(translate(str(error)))
        return False
    baseline=owner._model_edit_baseline(manager,graph)

    def current():
        return (baseline() and manager.active_component_occurrence is None
                and getattr(owner,'surface_body_scene',None) is scene
                and scene.actors.get(actor_id) is actor and actor.GetVisibility())

    name=translate('Round Slot on Extrusion')
    stale='The model changed while editing the surface.'
    def build(params):
        if not current():
            raise ValueError(stale)
        if editing is None:
            step=Feature.create(name,TRIM_EXTRUSION_ROUND_SLOT_KIND,params,surface_id)
            candidate=graph.inserting(len(graph.features),[step])
        else:
            step=replace(editing,parameters=params)
            candidate=graph if step==editing else graph.replacing(step)
        result=candidate.results.get(step.id)
        if result is None or candidate.blocked.keys()-graph.blocked.keys():
            raise ValueError(candidate.blocked.get(step.id,'Could not construct an exact round-slot boundary.'))
        return candidate,result.face.inner_wires()[0]

    plotter=manager.plotter
    preview_actor=None
    def draw(rim):
        nonlocal preview_actor
        if preview_actor is not None:
            plotter.remove_actor(preview_actor,render=False)
            preview_actor=None
        if rim is not None and current():
            edges=iter(rim.edges())
            mesh=manager.sketch_edge_mesh(next(edges))
            for edge in edges:
                mesh=mesh.merge(manager.sketch_edge_mesh(edge),merge_points=False)
            preview_actor=plotter.add_mesh(mesh,name='extrusion-round-slot-preview',color='#f2b864',
                                           line_width=4.,lighting=False,pickable=False,reset_camera=False,render=False)
            preview_actor.UseBoundsOff()
        plotter.render()

    dialog=ExtrusionRoundSlotDialog(owner.window,graph.feature_name(surface_id),bounds,
                                    state=editing.parameters if editing else {},build=build,draw=draw,translate=translate)
    try:
        dialog.refresh()
        if owner.exec_viewport_tool(dialog)!=QtWidgets.QDialog.Accepted or dialog.candidate is None:
            return False
        if not current():
            owner.report_status(translate(stale))
            return False
        if dialog.candidate is graph:
            return False
        draw(None)
        manager.install_parametric_graph(dialog.candidate,allow_empty=True,preserve_camera=True)
    finally:
        draw(None)
        dialog.deleteLater()
    owner.report_status(translate('Round slot updated. The source surface was kept.'))
    return True
