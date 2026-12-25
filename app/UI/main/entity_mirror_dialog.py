"""One panel for construction, selected-face and reviewed-operation mirrors."""

from dataclasses import replace
from types import SimpleNamespace

import build123d as cad
import numpy as np
import pyvista as pv
from PySide6 import QtCore, QtWidgets

from UI.main.expression_spinbox import ExpressionSpinBox
from UI.main.operation_fields import SelectionInput, compact_form
from UI.main.timeline_preview import TimelinePreview
from UI.model.ModelConverter import b123d_to_pro_mesh
from UI.model.construction_display import ExtentFrame
from UI.model.construction_pattern import DATUM_TYPES
from UI.model.entity_mirror import (CONSTRUCTION_MIRROR, MATERIAL_MIRROR, MIRROR_CHILD, WORLD_PLANES,
                                    MirroredDatums, construction_mirror_graph, resolve_mirror_plane)
from UI.model.expressions import evaluate_expression
from UI.model.feature_graph import Feature
from UI.model.feature_pattern import PATTERNABLE_FEATURES
from UI.model.geometry_references import make_reference
from UI.model.native_face_pattern import FACE_MIXED_SEEDS,face_pattern_seed_indices,prepare_face_pattern,prepare_mixed_face_pattern
from UI.model.ordered_feature_pattern import review_sequence, seed_base_id
from UI.model.transforms import body_index_for_face
from UI.model.split_body_planes import root_surface_plane_allowed
from UI.model.surface_body import SurfaceBody
from UI.model.surface_construction_axis import SURFACE_PLANE, planar_surface_selection


class EntityMirrorDialog(QtWidgets.QDialog):
    kind = 'entity_mirror'

    def __init__(self, manager, parent=None, *, editing=None, selection=(), hidden_body_ids=(), translate=None):
        super().__init__(parent)
        self.manager, self.editing = manager, editing
        self.graph = manager.parametric_graph
        self.translate = tr = translate or (lambda text: text)
        if self.graph is None:
            raise ValueError('Create a parametric solid or construction object before using Mirror.')
        self.prefix = self.graph.before(editing.id) if editing else self.graph
        self.features, self.results = self.prefix.features, self.prefix.results
        self.values = self.prefix.values_for()
        self.source_id = self.prefix.latest_solid_id
        self.source = self.prefix.latest_solid
        self.names = self.prefix.body_names.get(self.source_id, ())
        self.solid_faces = tuple(self.source.faces()) if self.source is not None else ()
        self.hidden = set(hidden_body_ids)
        self.overlay = []
        self.history = None
        self.role = None
        self.closed = False
        self.review_key = self.review = None
        self.live = self.result_shape = self.candidate = None
        self.feature = editing or Feature.create('Mirror selected objects', MATERIAL_MIRROR, {})
        saved = self.feature.parameters
        support = saved.get('support', {'kind': 'world', 'plane': 'YZ'})
        self.plane_face = support if support.get('kind') == 'face' else None
        self.saved_surface = support if support.get('kind') == SURFACE_PLANE else None
        self.surface_tools = {}
        self.indices = set()
        self.pickable_datum_rows = {}
        self.timer = QtCore.QTimer(self)
        self.timer.setInterval(100)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.refresh)
        self.setWindowTitle(tr('Edit Mirror' if editing else 'Mirror selected objects'))

        root = QtWidgets.QVBoxLayout(self)
        form = self.form = compact_form()
        root.addLayout(form)

        self.object_type = QtWidgets.QComboBox()
        if self.source is not None:
            for label, code in (('Bodies', 'bodies'), ('Operations', 'features'), ('Faces', 'faces')):
                self.object_type.addItem(tr(label), code)
        self.object_type.addItem(tr('Construction objects'), 'construction')
        form.addRow(tr('Object type'), self.object_type)

        chosen = set(selection)
        source_rows = [(step.name, step.id) for step in self.features
                       if isinstance(self.results.get(step.id), DATUM_TYPES.get(step.kind, ()))]

        self.datums = QtWidgets.QListWidget()
        self.datums.setMaximumHeight(115)
        self.datums.setAccessibleName(tr('Construction objects'))
        saved_datums = set(saved.get('seeds', ())) if editing else chosen
        for name, identity in source_rows:
            self.pickable_datum_rows[identity] = self.add_choice(self.datums, name, identity, saved_datums)
        form.addRow(tr('Construction objects'), self.datums)

        self.bodies = QtWidgets.QListWidget()
        self.bodies.setMaximumHeight(115)
        self.bodies.setAccessibleName(tr('Bodies to Mirror'))
        chosen_bodies = set(saved.get('bodies', ()))
        if not editing:
            body_count = len(self.source.solids()) if self.source is not None else 0
            chosen_bodies = {self.names[index] for index in selection if type(index) is int and 0 <= index < body_count}
            if body_count == 1 and self.names and self.names[0] is not None:
                chosen_bodies.add(self.names[0])
        for index, identity in enumerate(self.names, 1):
            if identity is not None and self.names.count(identity) == 1 and identity not in self.hidden:
                self.add_choice(self.bodies, tr('Body {number}').format(number=index), identity, chosen_bodies)
        form.addRow(tr('Bodies to Mirror'), self.bodies)
        self.body_operation = QtWidgets.QComboBox()
        for label, key in (('New Body', 'new_body'), ('Join', 'join')):
            self.body_operation.addItem(tr(label), key)
        self.body_operation.setCurrentIndex(self.body_operation.findData(saved.get('operation', 'new_body')))
        form.addRow(tr('Operation'), self.body_operation)

        self.operations = QtWidgets.QListWidget()
        self.operations.setMaximumHeight(115)
        self.operations.setAccessibleName(tr('Operations to Mirror'))
        saved_operations = {item['step_id'] for item in saved.get('steps', ())} if editing else chosen
        for step in self.features:
            if (step.kind in PATTERNABLE_FEATURES and seed_base_id(step) in self.results
                    and step.id in self.results and hasattr(self.results[step.id], 'solids')):
                self.add_choice(self.operations, step.name, step.id, saved_operations)
        form.addRow(tr('Operations to Mirror'), self.operations)

        picked = (face_pattern_seed_indices(self.source, self.source_id, self.names, saved.get('seed_faces'))
                  if saved.get('selection') == 'faces' else manager.selected_face_ids or
                  ({manager.selected_face_id} if manager.selected_face_id >= 0 else set()))
        self.indices = {i for i in picked if self.visible_face(i)}
        self.face_input = SelectionInput(tr('Faces to Mirror'), lambda: self.toggle_pick('faces'), self.clear_faces)
        form.addRow(self.face_input)
        self.face_hint = QtWidgets.QLabel(tr('Select complete walls and the floor or top of a local recess or protrusion.'))
        self.face_hint.setWordWrap(True)
        form.addRow(self.face_hint)
        self.mixed_regions=QtWidgets.QCheckBox(tr('Mixed recesses and protrusions'))
        self.mixed_regions.setObjectName('mixedFaceMirror')
        self.mixed_regions.setToolTip(tr('Review disconnected complete cuts and joins on the same body, then reflect them together.'))
        self.mixed_regions.setChecked(FACE_MIXED_SEEDS in saved)
        form.addRow(self.mixed_regions)

        self.support = QtWidgets.QComboBox()
        options = [(name, {'kind': 'world', 'plane': name}) for name in WORLD_PLANES]
        options.extend((step.name, {'kind': 'plane', 'feature_id': step.id}) for step in self.features
                       if step.kind == 'datum_plane' and isinstance(self.results.get(step.id), cad.Plane))
        for label, value in options:
            self.support.addItem(tr(label) if value['kind'] == 'world' else label, value)
        if self.source is not None or self.plane_face is not None:
            self.support.addItem(tr('Planar face'), 'face')
        for display in manager.visible_independent_surface_sources():
            native = self.results.get(display.identity)
            if (not isinstance(native, SurfaceBody) or native.face.geom_type != cad.GeomType.PLANE
                    or not root_surface_plane_allowed(self.features, display.identity)):
                continue
            selection = planar_surface_selection(SimpleNamespace(identity=display.identity, native=native))
            self.surface_tools[display.identity] = display
            self.support.addItem(tr('Mirror across surface plane: {name}').format(
                name=self.prefix.feature_name(display.identity)), selection)
        if self.saved_surface is not None and self.support.findData(self.saved_surface) < 0:
            self.support.addItem(tr('Saved surface plane: {name}').format(
                name=self.prefix.feature_name(self.saved_surface['reference']['feature_id']) or '—'), self.saved_surface)
        if editing is None:
            try:
                selected = manager.project_selection.selected_native_surfaces()
            except ValueError:
                selected = ()
            if len(selected) == 1 and (display := self.surface_tools.get(selected[0].identity)) is not None:
                if selected[0].corresponds(display):
                    support = planar_surface_selection(SimpleNamespace(
                        identity=display.identity, native=self.results[display.identity]))
        self.support.setCurrentIndex(self.support.findData('face' if self.plane_face is not None else support))
        form.addRow(tr('Mirror Plane'), self.support)
        self.plane_input = SelectionInput(tr('Mirror Plane'), lambda: self.toggle_pick('plane'), self.clear_plane)
        form.addRow(self.plane_input)

        self.offset = ExpressionSpinBox()
        self.offset.setDecimals(8)
        self.offset.setRange(-1.e8, 1.e8)
        self.offset.set_length_unit(manager.document_units)
        self.offset.load_parameter(saved.get('offset', 0.), self.values)
        form.addRow(tr('Plane Offset'), self.offset)
        self.preview = QtWidgets.QCheckBox(tr('Preview'))
        self.preview.setChecked(True)
        form.addRow(self.preview)
        self.message = QtWidgets.QLabel()
        self.message.setWordWrap(True)
        form.addRow(self.message)

        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        self.ok = self.buttons.button(QtWidgets.QDialogButtonBox.Ok)
        root.addWidget(self.buttons)

        if editing:
            initial = 'construction' if editing.kind == CONSTRUCTION_MIRROR else saved['selection']
        else:
            initial = ('construction' if chosen.intersection(self.pickable_datum_rows) or self.source is None
                       else 'features' if self.selected(self.operations) else 'faces' if self.indices
                       else 'bodies')
        self.object_type.setCurrentIndex(self.object_type.findData(initial))
        self.object_type.setEnabled(not editing and self.object_type.count() > 1)
        self.object_type.currentIndexChanged.connect(self.change_mode)
        self.support.currentIndexChanged.connect(self.change_support)
        self.datums.itemChanged.connect(self.queue)
        self.operations.itemChanged.connect(self.queue)
        self.bodies.itemChanged.connect(self.queue)
        self.body_operation.currentIndexChanged.connect(self.queue)
        self.offset.valueChanged.connect(self.queue)
        self.offset.editingFinished.connect(self.queue)
        self.preview.toggled.connect(self.queue)
        self.mixed_regions.toggled.connect(self.queue)
        self.input_actor = manager.plotter.actors.get('main_part')
        self.finished.connect(self.cleanup)
        try:
            if editing and self.source is not None:
                self.history = TimelinePreview(manager)
                self.history.show_solid(self.source_id, pickable=True)
                self.input_actor = self.history.actor
            self.refresh()
        except BaseException:
            self.cleanup()
            raise

    @staticmethod
    def add_choice(widget, name, identity, chosen):
        item = QtWidgets.QListWidgetItem(name, widget)
        item.setData(QtCore.Qt.UserRole, identity)
        item.setCheckState(QtCore.Qt.Checked if identity in chosen else QtCore.Qt.Unchecked)
        return item

    @staticmethod
    def selected(widget):
        return [widget.item(index).data(QtCore.Qt.UserRole) for index in range(widget.count())
                if widget.item(index).checkState() == QtCore.Qt.Checked]

    def visible_face(self, index):
        if self.source is None or not 0 <= index < len(self.solid_faces):
            return False
        owner = body_index_for_face(self.source, index)
        return owner is not None and owner < len(self.names) and self.names[owner] not in self.hidden

    def change_mode(self, *_):
        self.role = None
        self.queue()

    def change_support(self, *_):
        if self.support.currentData() == 'face' and self.plane_face is None:
            self.role = 'plane'
        elif self.role == 'plane':
            self.role = None
        self.queue()

    def toggle_pick(self, role):
        self.role = None if self.role == role else role
        self.queue()

    def cancel_geometry_pick(self):
        if self.role is None:
            return False
        self.role = None
        self.queue()
        return True

    def clear_faces(self):
        self.indices.clear()
        self.queue()

    def clear_plane(self):
        self.plane_face = None
        self.role = 'plane'
        self.queue()

    def queue(self, *_):
        if not self.closed:
            self.ok.setEnabled(False)
            self.timer.start()

    def pick_face(self):
        if self.input_actor is None:
            return None
        index, _ = self.manager._get_face_under_mouse(self.input_actor)
        return index if self.visible_face(index) else None

    def scene_click(self):
        mode = self.object_type.currentData()
        if self.role is None and mode == 'construction':
            actors = {actor: identity for identity in self.pickable_datum_rows
                      if (actor := self.manager.plotter.actors.get(self.manager.datum_actor_name(identity))) is not None}
            picker = self.manager._pick_actor(actors, tolerance=.007)
            identity = actors.get(picker.GetActor()) if picker is not None else None
            if identity is not None:
                row = self.pickable_datum_rows[identity]
                row.setCheckState(QtCore.Qt.Unchecked if row.checkState() == QtCore.Qt.Checked else QtCore.Qt.Checked)
            return
        if self.role not in ('faces', 'plane') and mode != 'faces':
            return
        index = self.pick_face()
        if index is None:
            return
        if self.role == 'plane':
            if self.solid_faces[index].geom_type != cad.GeomType.PLANE:
                self.message.setText(self.translate('Mirror requires a planar face.'))
                return
            try:
                self.plane_face = {'kind': 'face', 'reference': self.ref(index)}
            except ValueError as exc:
                self.message.setText(self.translate(str(exc)))
                return
            self.role = None
        else:
            self.indices.symmetric_difference_update({index})
        self.queue()

    def ref(self, index):
        ref = make_reference(self.source_id, self.source, 'face', index, self.names, body_frame=True)
        if ref.get('version') != 3 or ref.get('body_frame') is not True:
            raise ValueError('Select an exact face on a named body.')
        return ref

    def validate_surface_support(self, support):
        if support.get('kind') != SURFACE_PLANE or support == self.saved_surface:
            return
        identity = support['reference']['feature_id']
        witness = self.surface_tools.get(identity)
        if witness is None or not any(witness.corresponds(item)
                                      for item in self.manager.visible_independent_surface_sources()):
            raise ValueError('The selected support surface changed or is hidden. Select it again.')

    def parameters(self):
        mode = self.object_type.currentData()
        support = self.support.currentData()
        if support == 'face':
            support = self.plane_face
        if support is None:
            raise ValueError('Choose a planar face, construction plane or origin plane.')
        self.validate_surface_support(support)
        args = {'support': support, 'offset': self.offset.stored_expression() or self.offset.value()}
        if mode == 'construction':
            return replace(self.feature, kind=CONSTRUCTION_MIRROR, input_id=None,
                           parameters={**args, 'seeds': self.selected(self.datums)})
        if mode == 'bodies':
            return replace(self.feature, kind=MATERIAL_MIRROR, input_id=self.source_id,
                           parameters={**args, 'selection': mode, 'bodies': self.selected(self.bodies),
                                       'operation': self.body_operation.currentData()})
        if mode == 'features':
            key = ('features', tuple(self.selected(self.operations)))
            if key != self.review_key:
                self.review = review_sequence(self.features, key[1], self.results, self.prefix.body_names)
                self.review_key = key
            target = self.review[0].solid_name
            args.update(steps=[item.record() for item in self.review])
        elif mode == 'faces':
            key=('faces',tuple(sorted(self.indices)),self.mixed_regions.isChecked())
            if key!=self.review_key:
                seed=prepare_mixed_face_pattern(self.source,key[1]) if key[2] else prepare_face_pattern(self.source,key[1])
                self.review=seed,[self.ref(index) for index in key[1]]
                self.review_key=key
            reviewed, picked = self.review
            target = self.names[reviewed.owner]
            args.update(seed_faces=picked, seed_operation=reviewed.operation, seed_regions=len(reviewed.material))
            if key[2]:
                args[FACE_MIXED_SEEDS]=reviewed.record(key[1])
        else:
            raise ValueError('Choose objects to mirror.')
        if target is None or target in self.hidden:
            raise ValueError('Choose an available named target body.')
        return replace(self.feature, kind=MATERIAL_MIRROR, input_id=self.source_id,
                       parameters={**args, 'target': target, 'selection': mode})

    def sync_fields(self):
        mode = self.object_type.currentData()
        face = self.support.currentData() == 'face'
        for field in (self.face_input, self.face_hint, self.mixed_regions):
            self.form.setRowVisible(field, mode == 'faces')
        self.form.setRowVisible(self.datums, mode == 'construction')
        self.form.setRowVisible(self.bodies, mode == 'bodies')
        self.form.setRowVisible(self.body_operation, mode == 'bodies')
        self.form.setRowVisible(self.operations, mode == 'features')
        self.form.setRowVisible(self.plane_input, face)
        self.face_input.set_selection(self.translate('{count} faces selected').format(count=len(self.indices)),
                                      bool(self.indices), picking=self.role == 'faces')
        self.plane_input.set_selection(self.translate('Planar face'), self.plane_face is not None, picking=self.role == 'plane')

    def clear_preview(self):
        for name in self.overlay:
            self.manager.plotter.remove_actor(name, render=False)
        self.overlay.clear()

    def add_overlay(self, mesh, name, **style):
        if mesh.n_points:
            name = self.feature.id + '_' + name
            self.overlay.append(name)
            self.manager.plotter.add_mesh(mesh, name=name, pickable=False, reset_camera=False, render=False, **style)

    def draw_datum(self, datum, name, color):
        if isinstance(datum, cad.Vector):
            mesh = pv.PolyData(np.asarray([tuple(datum)]))
            style = dict(point_size=10., render_points_as_spheres=True)
        else:
            points = ExtentFrame.from_datum(datum).standard()
            if isinstance(datum, cad.Plane):
                mesh = pv.PolyData(points, faces=[4, 0, 1, 2, 3])
                style = dict(opacity=.24, show_edges=True)
            else:
                mesh = pv.PolyData(points, lines=[2, 0, 1])
                style = dict(line_width=2.)
        self.add_overlay(mesh, name, color=color, **style)

    def refresh(self):
        self.timer.stop()
        self.ok.setEnabled(False)
        self.sync_fields()
        self.clear_preview()
        self.live = None
        try:
            feature = self.parameters()
            draft = self.prefix.inserting(len(self.features), [feature])
            result = draft.results.get(feature.id)
            if result is None:
                raise ValueError(draft.blocked.get(feature.id, 'Mirror could not rebuild.'))
            if self.preview.isChecked():
                args = feature.parameters
                plane = resolve_mirror_plane(args['support'], args['offset'], self.results,
                                             self.prefix.body_names, lambda value: evaluate_expression(str(value), self.values))
                self.draw_datum(plane, 'support', '#8ca7e7')
                if isinstance(result, MirroredDatums):
                    for key, datum in result.datums.items():
                        self.draw_datum(datum, 'datum_' + key, '#52c9bb')
                else:
                    result_names = draft.body_names[feature.id]
                    if args['selection'] == 'bodies':
                        names = (result_names[len(self.names):] if args['operation'] == 'new_body' else args['bodies'])
                    else:
                        names = (args['target'],)
                    for i, name in enumerate(names):
                        self.add_overlay(b123d_to_pro_mesh(result.solids()[result_names.index(name)]), 'result_' + str(i),
                                         color='#52c9bb', opacity=.4, smooth_shading=True)
            self.live = feature
            self.message.clear()
            self.ok.setEnabled(True)
        except (ValueError, KeyError, TypeError, RuntimeError) as exc:
            self.clear_preview()
            self.message.setText(self.translate(str(exc)))
            if self.object_type.currentData() == 'faces' and self.indices and self.preview.isChecked():
                self.add_overlay(b123d_to_pro_mesh(cad.Compound([self.solid_faces[i] for i in sorted(self.indices)])),
                                 'faces', color='#ffc26c', opacity=.65)
        self.manager.plotter.render()

    def accept(self):
        if self.timer.isActive():
            self.refresh()
        if self.live is None or not self.ok.isEnabled():
            return
        try:
            if self.manager.parametric_graph is not self.graph:
                raise ValueError('The model changed. Reopen Mirror.')
            self.validate_surface_support(self.live.parameters['support'])
            if self.live == self.editing:
                self.candidate = self.graph
            elif self.live.kind == CONSTRUCTION_MIRROR:
                self.candidate = construction_mirror_graph(self.graph, self.live)
            elif self.editing:
                self.candidate = self.graph.replacing(self.live)
            else:
                self.candidate = self.graph.inserting(len(self.features), [self.live])
            self.result_shape = self.candidate.results[self.feature.id]
        except (ValueError, KeyError, RuntimeError) as exc:
            self.message.setText(self.translate(str(exc)))
            return
        super().accept()

    def visible_new_instances(self):
        prior = {item.id for item in self.graph.features}
        return [item.id for item in self.candidate.features if item.input_id == self.feature.id
                and item.parameters.get('method') == MIRROR_CHILD and item.id not in prior
                and item.id in self.candidate.results]

    def cleanup(self, *_):
        self.closed = True
        self.timer.stop()
        self.clear_preview()
        if self.history is not None:
            self.history.close()
            self.history = None
        self.manager.plotter.render()
