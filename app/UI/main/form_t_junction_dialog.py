"""Explicit long/short Form chart ownership and verified native T-shell review."""
import pyvista as pv
from PySide6 import QtCore,QtWidgets

from UI.main.form_bridge_chain_dialog import _ChainPreview
from UI.main.form_bridge_quilt_preview import FormBridgeQuiltRejectionPreview
from UI.main.panel_inputs import run_viewport_tool
from UI.main.shell_region_picker import SurfaceActorPicker
from UI.model.feature_graph import Feature
from UI.model.form_bridge_quilt import FormQuiltRejected
from UI.model.form_plane import FORM_PLANE_KIND
from UI.model.form_plane_mosaic import mosaic_unavailable_sources
from UI.model.form_t_junction import FORM_T_JUNCTION_KIND,build_form_t_junction


class TJunctionPreview(_ChainPreview):
    name='form-t-junction-preview'
    seams_name='form-t-junction-seams'

    def __init__(self,manager,scene):
        super().__init__(manager.plotter,scene);self.manager=manager

    def show(self,shell):
        super().show(shell)
        shared=tuple(edge for edge in shell.shell.edges() if sum(any(edge.is_same(candidate) for candidate in face.edges())
                                                                      for face in shell.source_faces)==2)
        if len(shared)!=3:raise ValueError('The verified T junction lost its three original shared seams.')
        mesh=pv.merge([self.manager.sketch_edge_mesh(edge) for edge in shared],merge_points=False)
        actor=self.plotter.add_mesh(mesh,name=self.seams_name,color='#ffcf75',line_width=4.,lighting=False,
                                   pickable=False,reset_camera=False,render=False)
        actor.UseBoundsOff()

    def reset(self):
        self.plotter.remove_actor(self.seams_name,render=False);super().reset()


class TJunctionRolePicker:
    def __init__(self,owner,dialog,graph,choices,combos,buttons,status,current,tr,clear_preview):
        self.owner,self.dialog,self.graph=owner,dialog,graph
        self.manager,self.scene=owner.action_manager,owner.surface_body_scene
        self.choices,self.combos,self.buttons,self.status=choices,combos,buttons,status
        self.current,self.tr,self.clear_preview=current,tr,clear_preview
        self.picker=SurfaceActorPicker(self.manager);self.callback=self.pick;self.role=None
        for i,button in enumerate(buttons):button.toggled.connect(lambda enabled,role=i:self.toggle(role,enabled))
        dialog.setProperty('cancelPickBeforeClose',True);dialog.cancel_geometry_pick=self.cancel

    def sources(self):
        if not self.current() or self.scene.timeline_end is not None:return None
        if (meshes:=getattr(self.owner,'document_meshes',None)) is not None and meshes():return None
        sources=self.scene.selection_sources(self.graph);shown={key for key,_,visible in self.scene.rows if visible}
        return sources if 1<=len(sources)<=64 and shown=={source.identity for source in sources} else None

    def toggle(self,role,enabled):
        if not enabled:
            if self.role==role:self.cancel()
            return
        self.cancel();self.clear_preview()
        if self.sources() is None or self.manager.operation_scene_click is not None or self.manager.interaction_locked:
            with QtCore.QSignalBlocker(self.buttons[role]):self.buttons[role].setChecked(False)
            self.status.setText(self.tr('Show original Form Planes or use the original chart list.'));return
        self.role=role
        with QtCore.QSignalBlocker(self.buttons[role]):self.buttons[role].setChecked(True)
        self.manager.operation_scene_click=self.callback;self.manager.interaction_locked=True;self.manager.clear_scene_hover()
        self.status.setText(self.tr('Pick the visible original chart for the armed T junction role.'))

    def cancel(self):
        active=self.role is not None
        for button in self.buttons:
            with QtCore.QSignalBlocker(button):button.setChecked(False)
        self.role=None
        if self.manager.operation_scene_click is self.callback:
            self.manager.operation_scene_click=None;self.manager.interaction_locked=False
        return active

    def pick(self):
        sources=self.sources()
        if self.role is None or sources is None or self.owner.panel_inputs.active_dialog is not self.dialog:
            self.cancel();self.status.setText(self.tr('The visible Form Planes changed. Reopen the selection.'));return
        hit=self.picker.at_pointer(tuple(source.actor for source in sources),self.manager.plotter.actors.get('main_part'))
        source=next((x for x in sources if hit is not None and x.actor is hit[0]),None)
        if source is None or source.identity not in self.choices:
            self.status.setText(self.tr('No visible available original Form Plane was picked.'));return
        edges=tuple(source.native.face.edges());scale=getattr(self.manager.plotter,'devicePixelRatioF',lambda:1.)()
        if self.manager._nearest_edge(edges,tuple(range(len(edges))),tolerance=5.*scale) is not None:
            self.status.setText(self.tr('Pick inside the chart, away from its shared seam.'));return
        role=self.role;self.cancel();index=self.combos[role].findData(source.identity)
        if index>=0:self.combos[role].setCurrentIndex(index)


def open_form_t_junction(owner):
    if not owner._direct_model_allowed():return False
    manager=owner.action_manager;graph=manager.parametric_graph;tr=getattr(getattr(owner,'shell_language',None),'text',str)
    message=tr('Open a root design with three available original Form Planes.')
    if graph is None or manager.active_component_occurrence is not None:owner.report_status(message);return False
    reserved=mosaic_unavailable_sources(graph.features)
    choices={step.id:step for step in graph.features if step.kind==FORM_PLANE_KIND and not step.suppressed
             and step.id in graph.results and step.id not in reserved}
    if len(choices)<3:owner.report_status(message);return False
    baseline=owner._model_edit_baseline(manager,graph);scene=owner.surface_body_scene;plotter=manager.plotter
    def current():return baseline() and manager.active_component_occurrence is None and owner.surface_body_scene is scene and manager.plotter is plotter
    dialog=QtWidgets.QDialog(owner.window);dialog.setObjectName('formTJunctionTool');dialog.setWindowTitle(tr('Finish Form T Junction…'))
    layout=QtWidgets.QFormLayout(dialog);layout.setRowWrapPolicy(QtWidgets.QFormLayout.WrapLongRows)
    note=QtWidgets.QLabel(tr('Choose one long chart, then the two shorter original charts in increasing transverse order. Review the exact shared seams before finishing.'));note.setWordWrap(True);layout.addRow(note)
    combos=[];pick_buttons=[]
    for i,role in enumerate(('Long original chart','First short original chart','Second short original chart')):
        combo=QtWidgets.QComboBox();combo.setObjectName(f'formTJunctionChart{i+1}');combo.addItem(tr('Choose an original chart'),None)
        for key,step in choices.items():combo.addItem(f'{step.name} · {key[:6]}',key)
        button=QtWidgets.QPushButton(tr('Pick original chart'));button.setObjectName(f'formTJunctionPick{i+1}');button.setCheckable(True);button.setAutoDefault(False)
        row=QtWidgets.QHBoxLayout();row.addWidget(combo,1);row.addWidget(button);layout.addRow(tr(role),row);combos.append(combo);pick_buttons.append(button)
    direction=QtWidgets.QComboBox();direction.setObjectName('formTJunctionDirection')
    for key in ('u+','u-','v+','v-'):direction.addItem(key.upper(),key)
    layout.addRow(tr('Long chart side'),direction)
    review_button=QtWidgets.QPushButton(tr('Review exact T junction'));review_button.setObjectName('reviewFormTJunction');review_button.setAutoDefault(False);layout.addRow(review_button)
    status=QtWidgets.QLabel();status.setObjectName('formTJunctionStatus');status.setWordWrap(True);status.setTextFormat(QtCore.Qt.PlainText);layout.addRow(status)
    buttons=QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok|QtWidgets.QDialogButtonBox.Cancel);accept=buttons.button(QtWidgets.QDialogButtonBox.Ok);layout.addRow(buttons)
    preview=TJunctionPreview(manager,scene);diagnostic=FormBridgeQuiltRejectionPreview(plotter);draft=approved_draft=None
    def ids():return [combo.currentData() for combo in combos]
    def ready():return all(ids()) and len(set(ids()))==3
    def reset():
        nonlocal draft
        draft=None;accept.setEnabled(False);preview.reset();diagnostic.clear()
    def invalidate(*_):
        reset();review_button.setEnabled(current() and ready());status.setText(tr('Review the exact T junction before applying.' if ready() else 'Choose three distinct original Form charts.'));manager.refresh_camera_clipping();plotter.render()
    canvas=TJunctionRolePicker(owner,dialog,graph,choices,combos,pick_buttons,status,current,tr,invalidate)
    def changed(*_):canvas.cancel();invalidate()
    def review():
        nonlocal draft
        canvas.cancel();reset()
        if not current() or not ready():invalidate();return
        params={'owners':ids(),'direction':direction.currentData()}
        try:
            feature=Feature.create(tr('Open Form T Junction'),FORM_T_JUNCTION_KIND,params)
            candidate=graph.inserting(len(graph.features),[feature])
            if reason:=candidate.blocked.get(feature.id):
                try:build_form_t_junction(params,graph.features,graph.results)
                except FormQuiltRejected as error:
                    if str(error)==reason:
                        operands={key:(choices[key].name,graph.results[key].face) for key in ids()}
                        # These are original charts, not the finished split result.
                        status.setText(diagnostic.show(error.issue,operands,tr));return
                except (ValueError,RuntimeError):pass
                raise ValueError(reason)
            if (feature.id not in candidate.results or candidate.blocked.keys()-graph.blocked.keys()
                    or any(issues.keys()-graph.link_issues.get(key,{}).keys() for key,issues in candidate.link_issues.items())):
                raise ValueError('A dependent feature would be unavailable.')
            shell=candidate.results[feature.id];preview.show(shell)
            status.setText(tr('Exact Form T junction: {faces} charts, {seams} shared seams, {free} free sides.').format(faces=len(shell.source_ids),seams=len(shell.shell.edges())-len(shell.free_edges),free=len(shell.free_edges)))
            draft=candidate;accept.setEnabled(True)
        except (ValueError,RuntimeError) as error:preview.reset();status.setText(tr(str(error)))
        finally:manager.refresh_camera_clipping();plotter.render()
    def finish():
        nonlocal approved_draft
        if draft is None or not current():invalidate();return
        approved_draft=draft;dialog.accept()
    for combo in (*combos,direction):combo.currentIndexChanged.connect(changed)
    review_button.clicked.connect(review);buttons.accepted.connect(finish);buttons.rejected.connect(dialog.reject)
    try:
        invalidate();approved=run_viewport_tool(owner,dialog)==QtWidgets.QDialog.Accepted
    finally:
        canvas.cancel();reset();manager.refresh_camera_clipping();plotter.render();dialog.deleteLater()
    if not approved or approved_draft is None or not current() or not owner._direct_model_allowed():return False
    if manager.install_parametric_graph(approved_draft,allow_empty=True,preserve_camera=True) is False:return False
    owner.report_status(tr('Open Form T Junction created. All three original charts remain editable.'));return True
