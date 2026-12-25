"""Review several independent splitting planes before changing a solid."""

from dataclasses import replace
from functools import partial
from types import SimpleNamespace

import build123d as cad
from PySide6 import QtCore, QtWidgets

from UI.main.expression_spinbox import ExpressionSpinBox
from UI.main.operation_fields import ClearableChoiceInput, clear_selection_button, preview_checkbox
from UI.main.timeline_preview import TimelinePreview
from UI.main.panel_inputs import run_viewport_tool
from UI.model.ModelConverter import b123d_to_pro_mesh
from UI.model.body_visibility import resolve_solid_body_reference, solid_body_reference
from UI.model.expressions import evaluate_expression
from UI.model.component_extrude_scope import _members
from UI.model.component_split_planes import (
    COMPONENT_SPLIT_PLANES, component_split_planes_args, install_component_split_planes,
    stable_component_split_planes_edit,
)
from UI.model.component_split_scope import owned_component_split_plane

from UI.model.feature_graph import Feature
from UI.model.geometry_references import make_reference
from UI.model.operation_geometry import resolve_operation_geometry
from UI.model.split_body_planes import (
    MAX_SPLIT_PLANES, MULTI_PLANE_SPLIT, prepare_plane_partition, root_surface_plane_allowed,
)
from UI.model.surface_construction_axis import SURFACE_PLANE, planar_surface_selection
from UI.model.surface_body import SurfaceBody
from UI.model.transforms import body_index_for_face

_COLORS=('#81cce4','#dda86b','#92c18d','#c6a9e3','#e5c27f','#75d2c8','#e59ab4','#a6bff2')


class MultiPlaneSplitDialog(QtWidgets.QDialog):
    kind='split_body_planes'

    def __init__(self, owner, graph, editing, translate):
        super().__init__(owner.window)
        self.owner,self.manager=owner,owner.action_manager
        self.graph,self.editing,self.text=graph,editing,translate
        self.revision=graph.to_data()
        self.document=getattr(getattr(owner,'documents',None),'current',None)
        self.prefix=graph.before(editing.id) if editing else graph
        self.source_id=self.prefix.latest_solid_id
        self.source=self.prefix.latest_solid
        if self.source is None:
            raise ValueError('Create a parametric solid before splitting it.')
        self.names=self.prefix.body_names[self.source_id]
        self.bodies=tuple(self.source.solids())
        self.opening_occurrence = getattr(self.manager, 'active_component_occurrence', None)
        saved = editing.parameters.get(COMPONENT_SPLIT_PLANES) if editing else None
        self.occurrence = (self.opening_occurrence if editing is None else saved['occurrence'] if saved else None)
        if self.opening_occurrence is not None and self.opening_occurrence != self.occurrence:
            raise ValueError('Activate the original component or Root to edit this Split Body.')
        self.component = None
        self.owned_indices = None
        if self.occurrence is not None:
            self.component, members = _members(self.prefix, self.occurrence, self.names, self.source)
            self.owned_indices = frozenset(i for i, _ in members)
            if not self.owned_indices:
                raise ValueError('Component Split Body requires a body owned by this occurrence.')
        self.start=editing or Feature.create(translate('Split Body by Planes'),'split_body',{},self.source_id)
        self.setWindowTitle(translate('Edit Split Body by Planes' if editing else 'Split Body by Planes'))
        self.value=self.partition=None
        self.preview_actors=[]
        self.original_actor=self.manager.plotter.actors.get('main_part')
        self.original_visible=self.original_actor.GetVisibility() if self.original_actor is not None else None
        self.history=TimelinePreview(self.manager) if editing else None

        main=QtWidgets.QVBoxLayout(self)
        form=QtWidgets.QFormLayout()
        main.addLayout(form)
        self.target=QtWidgets.QComboBox()
        self.target.setObjectName('splitPlanesTarget')
        self.target.addItem(translate('Select a target body'),None)
        hidden=set(getattr(owner,'hidden_extrude_body_ids',lambda: ())() or ()) if not editing else set()
        browser=getattr(owner,'model_browser',None)
        visible=[]
        for i,name in enumerate(self.names):
            if name in hidden or self.owned_indices is not None and i not in self.owned_indices:
                continue
            row=getattr(browser,'object_rows',{}).get(name)
            label=row.text(0) if row is not None else f'{translate("Body")} {i+1}'
            self.target.addItem(label,i)
            visible.append(i)
        if editing:
            authored=resolve_solid_body_reference(editing.parameters['target'],self.bodies,self.names)
        else:
            authored=getattr(self.manager,'selected_body_index',lambda:None)()
            if authored not in visible:
                authored=visible[0] if len(visible)==1 else None
        self.target.setCurrentIndex(max(0,self.target.findData(authored)))
        self.target_input = ClearableChoiceInput(self, translate, 'Body to split', self.target)
        self.target_input.setEnabled(saved is None)
        form.addRow(translate('Body to split'), self.target_input)

        self.catalog=QtWidgets.QComboBox()
        self.catalog.setObjectName('splitPlanesCatalog')
        self.catalog.addItem(translate('Select a splitting plane'),None)
        for label,normal in (('XY',[0,0,1]),('XZ',[0,1,0]),('YZ',[1,0,0])):
            self.catalog.addItem(label,{'kind':'plane','origin':[0,0,0],'normal':normal})
        for step in self.prefix.features:
            scope = {'component': self.component, 'occurrence': self.occurrence}
            if (isinstance(self.prefix.results.get(step.id),cad.Plane)
                    and (self.occurrence is None or owned_component_split_plane(step, scope))):
                self.catalog.addItem(step.name,{'kind':'plane','feature_id':step.id})
        for i,face in enumerate(self.source.faces() if self.occurrence is None else ()):
            if face.geom_type!=cad.GeomType.PLANE:
                continue
            local=body_index_for_face(self.source,i)
            if local not in visible:
                continue
            self.catalog.addItem(f'{translate("Body")} {local+1} · {translate("Face")} {i+1}',i)
        self.surface_tools = {}
        self.saved_surface_tools = tuple(row['plane'] for row in editing.parameters[MULTI_PLANE_SPLIT]['tools']
                                         if row['plane'].get('kind') == SURFACE_PLANE) if editing else ()
        if self.occurrence is None:
            for display in self.manager.visible_independent_surface_sources():
                native = self.prefix.results.get(display.identity)
                if (not isinstance(native, SurfaceBody) or native.face.geom_type != cad.GeomType.PLANE
                        or not root_surface_plane_allowed(self.prefix.features, display.identity)):
                    continue
                selection = planar_surface_selection(SimpleNamespace(identity=display.identity, native=native))
                self.surface_tools[display.identity] = display
                label = self.prefix.feature_name(display.identity)
                self.catalog.addItem(translate('Extend surface as plane: {name}').format(name=label), selection)
                self.catalog.setItemData(self.catalog.count() - 1, translate(
                    'Cut with the mathematical plane of this surface, not just the visible patch.'),
                    QtCore.Qt.ToolTipRole)
            for selection in self.saved_surface_tools:
                if self._catalog_index(selection) < 0:
                    label = self.prefix.feature_name(selection['reference']['feature_id']) or '—'
                    self.catalog.addItem(translate('Saved surface plane: {name}').format(name=label), selection)
        self.catalog_input = ClearableChoiceInput(self, translate, 'Splitting plane', self.catalog)
        form.addRow(translate('Splitting plane'), self.catalog_input)
        self.offset=ExpressionSpinBox()
        self.offset.setObjectName('splitPlanesOffset')
        self.offset.setRange(-1.e6,1.e6)
        self.offset.setDecimals(5)
        self.offset.setKeyboardTracking(False)
        self.variables=self.prefix.values_for()
        self.offset.load_parameter(0.,self.variables)
        self.offset.set_length_unit(self.manager.document_units)
        form.addRow(translate('Plane offset'),self.offset)

        row=QtWidgets.QHBoxLayout()
        self.add=QtWidgets.QPushButton(translate('Add Plane'))
        self.replace=QtWidgets.QPushButton(translate('Replace Selected Plane'))
        self.remove=QtWidgets.QPushButton(translate('Remove Plane'))
        for control in (self.add,self.replace,self.remove):
            row.addWidget(control)
        main.addLayout(row)
        self.rows=QtWidgets.QListWidget()
        self.rows.setAccessibleName(translate('Reviewed splitting planes'))
        self.rows.setMaximumHeight(112)
        review = QtWidgets.QHBoxLayout()
        review.addWidget(self.rows, 1)
        self.clear_planes = clear_selection_button(self, translate, 'Reviewed splitting planes', self._clear_planes)
        review.addWidget(self.clear_planes, 0, QtCore.Qt.AlignTop)
        main.addLayout(review)
        self.tools=[]
        for record in editing.parameters[MULTI_PLANE_SPLIT]['tools'] if editing else ():
            self.tools.append(record)
            self.rows.addItem(self._label(record))
        self.info=QtWidgets.QLabel(translate('Use two to six planes to split the selected body in one operation.'))
        self.info.setWordWrap(True)
        main.addWidget(self.info)
        self.error=QtWidgets.QLabel()
        self.error.setTextFormat(QtCore.Qt.PlainText)
        self.error.setWordWrap(True)
        main.addWidget(self.error)
        self.show_preview = preview_checkbox(self, translate, self._toggle_preview)
        main.addWidget(self.show_preview)
        self.buttons=QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok|QtWidgets.QDialogButtonBox.Cancel)
        self.ok=self.buttons.button(QtWidgets.QDialogButtonBox.Ok)
        main.addWidget(self.buttons)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        self.target.currentIndexChanged.connect(lambda *_: self.refresh())
        self.catalog.currentIndexChanged.connect(lambda *_: self._sync_controls())
        self.rows.currentRowChanged.connect(self._select_row)
        self.add.clicked.connect(partial(self._save_plane,False))
        self.replace.clicked.connect(partial(self._save_plane,True))
        self.remove.clicked.connect(self._remove_plane)
        if self.history is not None:
            self.history.show_solid(self.source_id,pickable=False)
        self.refresh()

    def _active(self):
        return (self.manager.parametric_graph is self.graph and self.graph.to_data()==self.revision
                and getattr(self.manager, 'active_component_occurrence', None) == self.opening_occurrence
                and getattr(getattr(self.owner,'documents',None),'current',None) is self.document)

    def _label(self, record):
        index=self._catalog_index(record['plane'])
        title=self.catalog.itemText(index) if index>=0 else self.text('Unavailable saved plane')
        return f'{title} · {record["offset"]}'

    def _catalog_index(self, selection):
        key=selection
        if isinstance(selection,dict) and selection.get('kind')=='face':
            try:
                key,_=resolve_operation_geometry(selection,self.source,self.source_id,self.names)
            except ValueError:
                return -1
        return next((i for i in range(1,self.catalog.count()) if self.catalog.itemData(i)==key),-1)

    def _select_row(self,i):
        if 0<=i<len(self.tools):
            record=self.tools[i]
            self.catalog.setCurrentIndex(max(0,self._catalog_index(record['plane'])))
            self.offset.load_parameter(record['offset'],self.variables)
        self._sync_controls()

    def _sync_controls(self):
        choice=self.catalog.currentIndex()>0
        row=0<=self.rows.currentRow()<len(self.tools)
        editing_owned = self.occurrence is not None and self.editing is not None
        self.add.setEnabled(choice and len(self.tools)<MAX_SPLIT_PLANES and not editing_owned)
        current = self.catalog.currentData()
        same_reference = row and current == self.tools[self.rows.currentRow()]['plane']
        self.replace.setEnabled(choice and row and (not editing_owned or same_reference))
        self.remove.setEnabled(row and not editing_owned)
        self.clear_planes.setEnabled(bool(self.tools) and not editing_owned)

    def _clear_planes(self):
        if not self.clear_planes.isEnabled():
            return
        self.tools.clear()
        with QtCore.QSignalBlocker(self.rows):
            self.rows.clear()
        self.refresh()

    def _save_plane(self, replacing, _checked=False):
        selection=self.catalog.currentData()
        if type(selection) is int:
            try:
                ref=make_reference(self.source_id,self.source,'face',selection,self.names,body_frame=True)
            except ValueError as error:
                self.error.setText(self.text(str(error)))
                return False
            selection={'kind':'face','reference':ref}
        if not isinstance(selection,dict) or not self.offset.hasAcceptableInput():
            return False
        self.offset.interpretText()
        expr=self.offset.stored_expression()
        record={'plane':selection,'offset':self.offset.value() if expr is None else expr}
        i=self.rows.currentRow()
        if any(record==item for j,item in enumerate(self.tools) if not replacing or j!=i):
            self.error.setText(self.text('This plane and offset are already in the list.'))
            return False
        if replacing and 0<=i<len(self.tools):
            self.tools[i]=record
            self.rows.item(i).setText(self._label(record))
        elif not replacing and len(self.tools)<MAX_SPLIT_PLANES:
            self.tools.append(record)
            self.rows.addItem(self._label(record))
            self.rows.setCurrentRow(len(self.tools)-1)
        else:
            return False
        self.refresh()
        return True

    def _remove_plane(self):
        i=self.rows.currentRow()
        if 0<=i<len(self.tools):
            self.tools.pop(i)
            self.rows.takeItem(i)
            self.refresh()

    def clear(self, *, render=True):
        plotter=self.manager.plotter
        for actor in self.preview_actors:
            plotter.remove_actor(actor,render=False)
        self.preview_actors=[]
        if self.history is not None and self.history.actor is not None:
            self.history.actor.SetVisibility(True)
        if self.original_actor is not None and plotter.actors.get('main_part') is self.original_actor and self.history is None:
            self.original_actor.SetVisibility(self.original_visible)
        if render:
            plotter.render()

    def _show(self, partition):
        plotter=self.manager.plotter
        target=partition.target_index
        count=len(partition.signatures)
        for i,body in enumerate(partition.shape.solids()):
            inside=target<=i<target+count
            original_index=i if i<target else i-count+1
            if (not inside and self.history is None and self._body_is_hidden(original_index)):
                continue
            actor=plotter.add_mesh(b123d_to_pro_mesh(body),name=f'multi-plane-split-preview-{i}',
                                   color=_COLORS[(i-target)%len(_COLORS)] if inside else '#9aabb7',
                                   opacity=.88 if inside else .52,pickable=False,
                                   reset_camera=False,render=False)
            actor.UseBoundsOff()
            self.preview_actors.append(actor)
        source_actor=self.history.actor if self.history is not None else self.original_actor
        if source_actor is not None:
            source_actor.SetVisibility(False)

    def _body_is_hidden(self,i):
        hidden=getattr(self.owner,'hidden_extrude_body_ids',lambda: ())() or ()
        return self.names[i] in hidden

    def _toggle_preview(self):
        if not self._active():
            self.refresh()
            return
        self.clear(render=False)
        if self.show_preview.isChecked() and self.partition is not None:
            self._show(self.partition)
        self.manager.plotter.render()

    def _validate_surface_tools(self):
        current = {item.identity: item for item in self.manager.visible_independent_surface_sources()}
        for row in self.tools:
            selection = row['plane']
            if selection.get('kind') != SURFACE_PLANE or selection in self.saved_surface_tools:
                continue
            source = selection['reference']['feature_id']
            witness = self.surface_tools.get(source)
            if witness is None or not witness.corresponds(current.get(source)):
                raise ValueError('The selected support surface changed or is hidden. Select it again.')

    def refresh(self):
        self._sync_controls()
        self.ok.setEnabled(False)
        self.value=self.partition=None
        self.clear(render=False)
        self.error.clear()
        if not self._active():
            self.error.setText(self.text('The source model changed. Reopen Split Body by Planes.'))
        elif self.target.currentData() is None or len(self.tools)<2:
            self.error.setText(self.text('Choose one solid body and add at least two splitting planes.'))
        else:
            try:
                self._validate_surface_tools()
                base=self.target.currentData()
                number=lambda expr: evaluate_expression(expr,self.variables) if isinstance(expr,str) else float(expr)
                partition=prepare_plane_partition(self.source,self.source_id,self.names,base,list(self.tools),
                                                   self.prefix.results,number)
                target = solid_body_reference(self.bodies, self.names, base)
                recipe = {'tools': list(self.tools), 'cells': list(partition.signatures),
                          'normals': [list(plane.z_dir) for plane in partition.planes]}
                args = {'target': target, MULTI_PLANE_SPLIT: recipe}
                if self.occurrence is not None:
                    if base not in self.owned_indices:
                        raise ValueError('Choose a body owned by the active component.')
                    record = {'component': self.component, 'occurrence': self.occurrence, 'body': self.names[base]}
                    args = component_split_planes_args(record, target, recipe)
                    if self.editing is not None:
                        args = stable_component_split_planes_edit(self.editing.parameters, args)
                        normals = args[MULTI_PLANE_SPLIT]['normals']
                        if any(plane.z_dir.dot(cad.Vector(normal)) <= 1.e-7
                               for plane, normal in zip(partition.planes, normals, strict=True)):
                            raise ValueError('The splitting plane reversed its reviewed side. Review the split again.')
                self.value=replace(self.start,parameters=args)
                self.partition = partition
                if self.show_preview.isChecked():
                    self._show(partition)
                self.error.setText(self.text('{count} closed solids in this split.').format(count=len(partition.signatures)))
                self.ok.setEnabled(True)
            except (ValueError,RuntimeError) as error:
                self.value=self.partition=None
                self.clear(render=False)
                self.error.setText(self.text(str(error)))
        self.manager.plotter.render()

    def accept(self):
        if self.value is not None and self._active():
            try:
                self._validate_surface_tools()
            except ValueError:
                self.refresh()
                return
            super().accept()

    def close_preview(self):
        self.clear(render=False)
        if self.history is not None:
            self.history.close()
        self.manager.plotter.render()


def open_multi_plane_split(owner, *, editing=None):
    manager=owner.action_manager
    graph=manager.parametric_graph
    tr=getattr(getattr(owner,'shell_language',None),'text',str)
    if graph is None or not owner._direct_model_allowed():
        owner.report_status(tr('Open a parametric solid for Split Body by Planes.'))
        return False
    if editing is not None and (editing.kind!='split_body' or MULTI_PLANE_SPLIT not in editing.parameters
                                or editing.suppressed or graph.feature_step(editing.id)!=editing):
        return False
    try:
        dialog=MultiPlaneSplitDialog(owner,graph,editing,tr)
    except (ValueError,RuntimeError) as error:
        owner.report_status(tr(str(error)))
        return False
    try:
        if (run_viewport_tool(owner,dialog)!=QtWidgets.QDialog.Accepted or dialog.value is None or not dialog._active()
                or not owner._direct_model_allowed() or dialog.value==editing):
            return False
        try:
            if editing:
                candidate = graph.replacing(dialog.value)
            elif dialog.occurrence is not None:
                candidate = install_component_split_planes(graph, dialog.value, dialog.value.parameters[COMPONENT_SPLIT_PLANES])
            else:
                candidate = graph.inserting(len(graph.features), [dialog.value])
        except (ValueError,RuntimeError) as error:
            owner.report_status(tr(str(error)))
            return False
        dialog.close_preview()
        return manager.install_parametric_graph(candidate, preserve_camera=True,
            component_new_body=dialog.opening_occurrence is not None and dialog.occurrence is not None) is not False
    finally:
        dialog.close_preview()
        dialog.deleteLater()
