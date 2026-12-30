"""Explicit selection and review of a two-dimensional exact Form mosaic."""
from PySide6 import QtCore,QtWidgets

from UI.main.form_bridge_chain_dialog import _ChainPreview
from UI.main.form_bridge_quilt_preview import FormBridgeQuiltRejectionPreview
from UI.main.panel_inputs import run_viewport_tool
from UI.main.shell_region_picker import SurfaceActorPicker
from UI.model.feature_graph import Feature
from UI.model.form_bridge_quilt import FormQuiltRejected
from UI.model.form_plane import FORM_PLANE_KIND
from UI.model.form_plane_mosaic import (FORM_MOSAIC_KIND,infer_mosaic_recipe,mosaic_unavailable_sources,
    build_form_mosaic)


class MosaicCanvasPicker:
    def __init__(self,owner,dialog,graph,choices,checks,button,status,current,tr,clear_preview):
        self.owner,self.dialog,self.graph=owner,dialog,graph
        self.manager,self.scene=owner.action_manager,owner.surface_body_scene
        self.choices,self.checks,self.button,self.status=choices,checks,button,status
        self.current,self.tr,self.clear_preview=current,tr,clear_preview
        self.callback=self.pick
        self.picker=SurfaceActorPicker(self.manager)
        self.button.toggled.connect(self.toggle)
        dialog.setProperty('cancelPickBeforeClose',True)
        dialog.cancel_geometry_pick=self.cancel

    def sources(self):
        if not self.current() or self.scene.timeline_end is not None:
            return None
        if (meshes:=getattr(self.owner,'document_meshes',None)) is not None and meshes():
            return None
        sources=self.scene.selection_sources(self.graph)
        shown={key for key,_,visible in self.scene.rows if visible}
        return sources if 1<=len(sources)<=64 and shown=={source.identity for source in sources} else None

    def toggle(self,enabled):
        if not enabled:
            self.release()
            return
        self.clear_preview()
        if (self.sources() is None or self.manager.operation_scene_click is not None or self.manager.interaction_locked):
            self.cancel(); self.status.setText(self.tr('Show original Form Planes or use the original chart list.'))
            return
        self.manager.operation_scene_click=self.callback
        self.manager.interaction_locked=True
        self.manager.clear_scene_hover()
        self.status.setText(self.tr('Click inside a visible original Form Plane. Click again to remove it.'))

    def release(self):
        if self.manager.operation_scene_click is self.callback:
            self.manager.operation_scene_click=None
            self.manager.interaction_locked=False

    def cancel(self):
        if not self.button.isChecked():
            return False
        with QtCore.QSignalBlocker(self.button):
            self.button.setChecked(False)
        self.release()
        return True

    def pick(self):
        sources=self.sources()
        if sources is None or self.owner.panel_inputs.active_dialog is not self.dialog:
            self.cancel();self.status.setText(self.tr('The visible Form Planes changed. Reopen the selection.'));return
        hit=self.picker.at_pointer(tuple(source.actor for source in sources),self.manager.plotter.actors.get('main_part'))
        source=next((source for source in sources if hit is not None and source.actor is hit[0]),None)
        if source is None or source.identity not in self.choices:
            self.status.setText(self.tr('No visible available original Form Plane was picked.'));return
        edges=tuple(source.native.face.edges())
        scale=getattr(self.manager.plotter,'devicePixelRatioF',lambda:1.)()
        if self.manager._nearest_edge(edges,tuple(range(len(edges))),tolerance=5.*scale) is not None:
            self.status.setText(self.tr('Pick inside the chart, away from its shared seam.'));return
        checkbox=self.checks[source.identity]
        checkbox.setChecked(not checkbox.isChecked())


def open_form_mosaic(owner):
    if not owner._direct_model_allowed(): return False
    manager=owner.action_manager;graph=manager.parametric_graph
    tr=getattr(getattr(owner,'shell_language',None),'text',str)
    message=tr('Open a root design with two available original Form Planes.')
    if graph is None or manager.active_component_occurrence is not None:
        owner.report_status(message);return False
    reserved=mosaic_unavailable_sources(graph.features)
    choices={step.id:step for step in graph.features if step.kind==FORM_PLANE_KIND and not step.suppressed
             and step.id in graph.results and step.id not in reserved}
    if len(choices)<2:
        owner.report_status(message);return False
    baseline=owner._model_edit_baseline(manager,graph)
    def current(): return baseline() and manager.active_component_occurrence is None
    plotter=manager.plotter
    dialog=QtWidgets.QDialog(owner.window);dialog.setObjectName('formMosaicTool')
    dialog.setWindowTitle(tr('Finish Form Mosaic…'))
    layout=QtWidgets.QFormLayout(dialog)
    label=QtWidgets.QLabel(tr('Choose original Form Planes. Review their grid and exact shared sides before finishing.'))
    label.setWordWrap(True);layout.addRow(label)
    pick=QtWidgets.QPushButton(tr('Pick original Form Planes in canvas'));pick.setObjectName('pickFormMosaicCharts');pick.setCheckable(True);pick.setAutoDefault(False)
    layout.addRow(pick)
    scroll=QtWidgets.QScrollArea();scroll.setWidgetResizable(True);scroll.setMaximumHeight(155)
    contents=QtWidgets.QWidget(); checklist=QtWidgets.QVBoxLayout(contents);checklist.setContentsMargins(2,2,2,2)
    checks={}
    for i,(key,step) in enumerate(choices.items()):
        box=QtWidgets.QCheckBox(f'{step.name} · {key[:6]}');box.setObjectName(f'formMosaicChart{i+1}');box.setProperty('formChartId',key)
        checklist.addWidget(box);checks[key]=box
    scroll.setWidget(contents);layout.addRow(scroll)
    count=QtWidgets.QLabel();count.setObjectName('formMosaicCount');layout.addRow(count)
    clear=QtWidgets.QPushButton(tr('Clear Form chart selection'));clear.setObjectName('clearFormMosaicCharts');clear.setAutoDefault(False);layout.addRow(clear)
    review_button=QtWidgets.QPushButton(tr('Review exact mosaic'));review_button.setObjectName('reviewFormMosaic');review_button.setAutoDefault(False);layout.addRow(review_button)
    route=QtWidgets.QLabel();route.setTextFormat(QtCore.Qt.PlainText);route.setWordWrap(True);route.setObjectName('formMosaicLayout');layout.addRow(route)
    status=QtWidgets.QLabel();status.setTextFormat(QtCore.Qt.PlainText);status.setWordWrap(True);status.setObjectName('formMosaicStatus');layout.addRow(status)
    buttons=QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok|QtWidgets.QDialogButtonBox.Cancel)
    accept=buttons.button(QtWidgets.QDialogButtonBox.Ok);accept.setText(tr('Finish as Open Form Mosaic'));accept.setAutoDefault(False)
    buttons.button(QtWidgets.QDialogButtonBox.Cancel).setDefault(True);layout.addRow(buttons)
    preview=_ChainPreview(plotter,owner.surface_body_scene);preview.name='form-mosaic-preview'
    diagnostic=FormBridgeQuiltRejectionPreview(plotter)
    draft=approved_draft=None
    def chosen(): return tuple(key for key,check in checks.items() if check.isChecked())
    def reset():
        nonlocal draft
        draft=None;accept.setEnabled(False);preview.reset();diagnostic.clear();route.clear()
    def invalidate(*_):
        reset(); ids=chosen(); count.setText(tr('Original charts selected: {count} of {total}.').format(count=len(ids),total=len(choices)))
        clear.setEnabled(bool(ids));review_button.setEnabled(current() and 2<=len(ids)<=16)
        status.setText(tr('Review the exact mosaic before applying.' if 2<=len(ids)<=16 else 'Choose two to sixteen original Form Plane charts for a mosaic.'))
        plotter.render()
    def clear_all():
        for check in checks.values():
            with QtCore.QSignalBlocker(check):check.setChecked(False)
        invalidate()
    canvas=MosaicCanvasPicker(owner,dialog,graph,choices,checks,pick,status,current,tr,invalidate)
    def review():
        nonlocal draft
        canvas.cancel();reset()
        if not current():status.setText(tr('The model changed while editing the surface.'));return
        ids=chosen()
        try:
            params=infer_mosaic_recipe(ids,graph.features)
            route.setText('\n'.join(tr('Grid row {row}, column {column}: {name}').format(row=tile['row']+1,column=tile['column']+1,name=choices[tile['id']].name) for tile in params['tiles']))
            feature=Feature.create(tr('Open Form Mosaic'),FORM_MOSAIC_KIND,params)
            candidate=graph.inserting(len(graph.features),[feature])
            if reason:=candidate.blocked.get(feature.id):
                try:build_form_mosaic(params,graph.features,graph.results)
                except FormQuiltRejected as error:
                    if str(error)==reason:
                        operands={key:(choices[key].name,graph.results[key].face) for key in ids}
                        status.setText(diagnostic.show(error.issue,operands,tr));return
                except (ValueError,RuntimeError):pass
                raise ValueError(reason)
            if feature.id not in candidate.results or candidate.blocked.keys()-graph.blocked.keys():
                raise ValueError('A dependent feature would be unavailable.')
            shell=candidate.results[feature.id]
            preview.show(shell)
            status.setText(tr('Exact Form mosaic: {faces} charts, {seams} shared seams, {free} free sides.').format(faces=len(shell.source_ids),seams=len(shell.shell.edges())-len(shell.free_edges),free=len(shell.free_edges)))
            draft=candidate;accept.setEnabled(True)
        except (ValueError,RuntimeError) as error:
            preview.reset();status.setText(tr(str(error)))
        finally:
            manager.refresh_camera_clipping();plotter.render()
    def finish():
        nonlocal approved_draft
        if draft is None or not current():invalidate();return
        approved_draft=draft;dialog.accept()
    for check in checks.values():check.toggled.connect(invalidate)
    clear.clicked.connect(clear_all);review_button.clicked.connect(review)
    buttons.accepted.connect(finish);buttons.rejected.connect(dialog.reject)
    try:
        invalidate();approved=run_viewport_tool(owner,dialog)==QtWidgets.QDialog.Accepted
    finally:
        canvas.cancel();canvas.release();reset();manager.refresh_camera_clipping();plotter.render();dialog.deleteLater()
    if not approved or approved_draft is None or not current() or not owner._direct_model_allowed():return False
    if manager.install_parametric_graph(approved_draft,allow_empty=True,preserve_camera=True) is False:return False
    owner.report_status(tr('Open Form Mosaic created. All original Form features remain editable.'));return True
