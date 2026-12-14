"""Transactional viewport review of native Emboss and Deboss."""

from dataclasses import replace

import build123d as cad
from PySide6 import QtCore, QtWidgets

from UI.main.expression_spinbox import ExpressionSpinBox
from UI.main.extrude_handle import create_operation_handles
from UI.main.operation_fields import SelectionInput, compact_form
from UI.main.timeline_preview import TimelinePreview
from UI.model.ModelConverter import b123d_to_pro_mesh
from UI.model.expressions import evaluate_expression
from UI.model.feature_graph import Feature, sketch_profile_index
from UI.model.geometry_references import resolve_reference
from UI.model.native_emboss import FIELD, _cylinder, rebuild_emboss, review_support
from UI.model.transforms import body_index_for_face


class NativeEmbossDialog(QtWidgets.QDialog):
    kind = 'emboss'

    def __init__(self, manager, parent=None, *, editing=None, hidden_body_ids=(), translate=None):
        super().__init__(parent)
        self.manager, self.editing = manager, editing
        self.graph = manager.parametric_graph
        self.translate = tr = translate or (lambda text: text)
        if self.graph is None:
            raise ValueError('Create a parametric body and a closed sketch profile before using Emboss.')
        self.prefix = self.graph.before(editing.id) if editing else self.graph
        self.source, self.source_id = self.prefix.latest_solid, self.prefix.latest_solid_id
        if self.source is None:
            raise ValueError('Create a parametric body and a closed sketch profile before using Emboss.')
        self.names = self.prefix.body_names[self.source_id]
        self.features, self.results = self.prefix.features, self.prefix.results
        self.faces = tuple(self.source.faces())
        self.face_owners = {}
        self.hidden = set(hidden_body_ids)
        self.values = self.prefix.values_for()
        self.closed = False
        self.history = None
        self.handle = None
        self.role = None
        self.review_key = self.review = None
        self.payload = self.prepared = self.candidate = self.result_shape = None
        self.overlay = []
        self.profile_actors = {}
        self.source_opacity = None
        self.feature = editing or Feature.create('Emboss', 'emboss', {}, self.source_id)
        self.saved = saved = self.feature.parameters.get(FIELD, {})
        self.sketches = {step.id: result for step in self.features
                         if step.kind == 'planar_sketch' and getattr(result := self.results.get(step.id), 'profiles', ())}
        if not self.sketches:
            raise ValueError('Create a closed sketch profile before using Emboss.')
        self.sketch_names = {step.id: step.name for step in self.features if step.id in self.sketches}
        existing, _ = manager.selected_sketch_operation_inputs()
        self.selected = {key: {} for key in existing if key[0] in self.sketches}
        if editing:
            self.selected.clear()
            for item in saved['profiles']:
                identity = item['sketch_id']
                if identity in self.sketches:
                    try:
                        index = sketch_profile_index(self.sketches[identity], item)
                    except ValueError:
                        continue
                    self.selected[identity, index] = item
        self.face_index = None
        if editing:
            try:
                self.face_index = resolve_reference(saved['support'], self.source, self.source_id, body_names=self.names)
            except ValueError:
                pass
        else:
            picked = {int(i) for i in manager.selected_face_ids if self.eligible(i)}
            if len(picked) == 1:
                self.face_index, = picked
            elif not picked and self.eligible(manager.selected_face_id):
                self.face_index = int(manager.selected_face_id)
        if self.face_index is None:
            self.role = 'support'

        self.timer = QtCore.QTimer(self)
        self.timer.setInterval(125)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.refresh)
        self.setWindowTitle(tr('Edit Emboss' if editing else 'Emboss'))
        main = QtWidgets.QVBoxLayout(self)
        form = self.form = compact_form()
        main.addLayout(form)

        self.sketch_picker = QtWidgets.QComboBox()
        for identity, name in self.sketch_names.items():
            self.sketch_picker.addItem(name, identity)
        initial = next(iter(self.selected))[0] if self.selected else next(reversed(self.sketches))
        self.sketch_picker.setCurrentIndex(self.sketch_picker.findData(initial))
        form.addRow(tr('Sketch'), self.sketch_picker)
        self.profile_picker = SelectionInput(tr('Sketch Profiles'), lambda: self.toggle_pick('profiles'), self.clear_profiles)
        form.addRow(self.profile_picker)
        self.rows = QtWidgets.QListWidget()
        self.rows.setAccessibleName(tr('Sketch Profiles'))
        self.rows.setMaximumHeight(100)
        form.addRow(self.rows)
        self.face_picker = SelectionInput(tr('Support faces'), lambda: self.toggle_pick('support'), self.clear_support)
        form.addRow(self.face_picker)
        self.tangent = QtWidgets.QCheckBox(tr('Tangent Chain'))
        self.tangent.setChecked(saved.get('tangent_chain', True))
        self.tangent.setToolTip(tr('Connect adjacent coplanar faces or cylindrical faces of the same radius and axis.'))
        form.addRow(self.tangent)
        self.flip = QtWidgets.QCheckBox(tr('Flip Normal'))
        self.flip.setChecked(saved.get('flip_normal', False))
        form.addRow(self.flip)
        self.effect = QtWidgets.QComboBox()
        self.effect.addItem(tr('Emboss'), 1)
        self.effect.addItem(tr('Deboss'), -1)
        form.addRow(tr('Effect'), self.effect)
        self.fields = {}
        for label, key, initial in (('Depth', 'depth', 1.), ('Horizontal Distance', 'u', 0.),
                                    ('Vertical Distance', 'v', 0.), ('Rotation Angle', 'angle', 0.)):
            widget = self.fields[key] = ExpressionSpinBox()
            widget.setDecimals(8)
            widget.setKeyboardTracking(False)
            if key == 'angle':
                widget.setRange(-360., 360.)
                widget.setSuffix('°')
            else:
                widget.setRange(-1.e7, 1.e7)
                widget.set_length_unit(manager.document_units)
            widget.load_parameter(saved.get(key, initial), self.values)
            form.addRow(tr(label), widget)
        self.sync_effect()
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
        main.addWidget(self.buttons)
        self.sketch_picker.currentIndexChanged.connect(self.change_sketch)
        self.rows.itemChanged.connect(self.change_profile)
        self.effect.currentIndexChanged.connect(self.change_effect)
        for checkbox in (self.tangent, self.flip, self.preview):
            checkbox.toggled.connect(self.queue)
        for field in self.fields.values():
            field.valueChanged.connect(self.queue)
            field.editingFinished.connect(self.queue)
        self.fields['depth'].valueChanged.connect(self.sync_effect)
        self.input_actor = manager.plotter.actors.get('main_part')
        self.finished.connect(self.cleanup)
        try:
            if editing:
                self.history = TimelinePreview(manager)
                self.history.show_solid(self.source_id, pickable=True)
                self.input_actor = self.history.actor
            self.sync_rows()
            self.refresh()
            try:
                self.handle = create_operation_handles(self, [(self.fields[key], key, key == 'angle')
                                                              for key in ('depth', 'u', 'v', 'angle')])
            except (AttributeError, RuntimeError, ValueError):
                # Native handle support is optional; the same controls accept exact numeric input.
                self.handle = None
        except BaseException:
            self.cleanup()
            raise

    def eligible(self, index):
        if index is None or not 0 <= index < len(self.faces) or self.faces[index].geom_type not in (
                cad.GeomType.PLANE, cad.GeomType.CYLINDER):
            return False
        if index not in self.face_owners:
            self.face_owners[index] = body_index_for_face(self.source, index)
        owner = self.face_owners[index]
        return owner is not None and owner < len(self.names) and self.names[owner] not in self.hidden

    def sync_effect(self, *_):
        with QtCore.QSignalBlocker(self.effect):
            self.effect.setCurrentIndex(self.effect.findData(-1 if self.fields['depth'].value() < 0. else 1))

    def change_effect(self, *_):
        field = self.fields['depth']
        value = field.value()
        sign = self.effect.currentData()
        if value == 0.:
            field.setValue(float(sign))
        elif value * sign < 0.:
            expression = field.stored_expression()
            if expression:
                field.load_parameter(f'-({expression})', self.values)
            else:
                field.setValue(-value)
        self.queue()

    def sync_rows(self):
        identity = self.sketch_picker.currentData()
        with QtCore.QSignalBlocker(self.rows):
            self.rows.clear()
            for i, face in enumerate(self.sketches[identity].profiles):
                text = self.translate('Profile {number} · {area:.3g} mm²').format(number=i + 1, area=face.area)
                item = QtWidgets.QListWidgetItem(text, self.rows)
                item.setData(QtCore.Qt.UserRole, i)
                item.setCheckState(QtCore.Qt.Checked if (identity, i) in self.selected else QtCore.Qt.Unchecked)

    def change_sketch(self, *_):
        self.sync_rows()
        if self.role == 'profiles':
            self.show_profile_actors()
        self.queue()

    def change_profile(self, item):
        identity = self.sketch_picker.currentData()
        key = identity, item.data(QtCore.Qt.UserRole)
        if item.checkState() == QtCore.Qt.Checked:
            self.selected.setdefault(key, {})
        else:
            self.selected.pop(key, None)
        self.update_profile_colors()
        self.queue()

    def clear_profiles(self):
        self.selected.clear()
        self.sync_rows()
        self.update_profile_colors()
        self.queue()

    def clear_support(self):
        self.face_index = None
        self.role = 'support'
        self.clear_profile_actors()
        self.queue()

    def update_profile_colors(self):
        for actor, key in self.profile_actors.items():
            prop = actor.GetProperty()
            prop.SetColor(*((.92, .59, .25) if key in self.selected else (.27, .61, .85)))

    def clear_profile_actors(self):
        for actor in self.profile_actors:
            self.manager.plotter.remove_actor(actor, render=False)
        self.profile_actors.clear()

    def show_profile_actors(self):
        self.clear_profile_actors()
        identity = self.sketch_picker.currentData()
        for index, face in enumerate(self.sketches[identity].profiles):
            mesh = b123d_to_pro_mesh(face)
            if mesh.n_points:
                actor = self.manager.plotter.add_mesh(mesh, name=f'emboss_profile_{self.feature.id}_{index}',
                                                      opacity=.6, reset_camera=False, render=False)
                self.profile_actors[actor] = identity, index
        self.update_profile_colors()

    def toggle_pick(self, role):
        self.role = None if self.role == role else role
        if self.role == 'profiles':
            self.show_profile_actors()
        else:
            self.clear_profile_actors()
        self.queue()

    def cancel_geometry_pick(self):
        if self.role is None:
            return False
        self.role = None
        self.clear_profile_actors()
        self.queue()
        return True

    def scene_click(self):
        if self.role == 'profiles':
            picker = self.manager._pick_actor(self.profile_actors)
            if picker is None or picker.GetActor() not in self.profile_actors:
                return
            identity, index = self.profile_actors[picker.GetActor()]
            key = identity, index
            if key in self.selected:
                self.selected.pop(key)
            else:
                try:
                    self.selected[key] = self.manager.profile_selection_parameters(
                        self.sketches[identity], index, picker.GetPickPosition())
                except ValueError as exc:
                    self.message.setText(self.translate(str(exc)))
                    return
            self.sync_rows()
            self.update_profile_colors()
            self.queue()
            return
        if self.role != 'support' or self.input_actor is None:
            return
        index, _ = self.manager._get_face_under_mouse(self.input_actor)
        if self.eligible(index):
            self.face_index = int(index)
            self.role = None
            self.queue()
        else:
            self.message.setText(self.translate('Choose a visible planar or cylindrical face.'))

    def queue(self, *_):
        if not self.closed:
            self.ok.setEnabled(False)
            self.timer.start()

    def params(self):
        if self.face_index is None or not self.eligible(self.face_index):
            raise ValueError('Choose a visible planar or cylindrical face.')
        if not self.selected:
            raise ValueError('Choose one or more closed sketch profiles.')
        keys = (self.face_index, self.tangent.isChecked())
        if self.review_key != keys:
            self.review = review_support(self.source, self.source_id, self.names, keys[0], tangent=keys[1])
            self.review_key = keys
        target, support, chain = self.review
        profiles = [{'sketch_id': identity, **(selection or self.manager.profile_selection_parameters(
            self.sketches[identity], index))} for (identity, index), selection in self.selected.items()]
        return {'depth': self.value('depth'), 'u': self.value('u'), 'v': self.value('v'), 'angle': self.value('angle'),
                'profiles': profiles, 'target': target, 'support': support, 'chain': chain,
                'tangent_chain': keys[1], 'flip_normal': self.flip.isChecked()}

    def value(self, key):
        return self.fields[key].stored_expression() or self.fields[key].value()

    def clear_overlay(self):
        for name in self.overlay:
            self.manager.plotter.remove_actor(name, render=False)
        self.overlay.clear()
        if self.source_opacity is not None:
            self.input_actor.GetProperty().SetOpacity(self.source_opacity)
            self.source_opacity = None

    def add_overlay(self, mesh, name, **style):
        if mesh.n_points:
            name = self.feature.id + '_' + name
            self.overlay.append(name)
            self.manager.plotter.add_mesh(mesh, name=name, pickable=False, reset_camera=False, render=False, **style)

    def render_support(self, count):
        if self.input_actor is not None and self.face_index is not None:
            self.add_overlay(self.manager._face_mesh({self.face_index}, self.input_actor), 'support',
                             color='#789fe6', opacity=.25)
        self.face_picker.set_selection(self.translate('{count} faces selected').format(count=count),
                                       self.face_index is not None, picking=self.role == 'support')

    def operation_handle_available(self):
        return not self.closed and self.role is None and self.prepared is not None and self.preview.isChecked()

    def operation_handle_frame(self, key):
        patch = self.prepared.patches[0]
        center = patch.center()
        if patch.geom_type == cad.GeomType.CYLINDER:
            origin, v, radius = _cylinder(patch)
            delta = center - origin
            axial = delta.dot(v)
            radial = delta - v * axial
            if radial.length <= 1.e-9:
                point = patch.outer_wire().edges()[0].position_at(.5)
                radial = point - origin - v * (point - origin).dot(v)
            radial = radial.normalized()
            normal = radial * self.prepared.radial_sign
            center = origin + v * axial + radial * radius
            u = v.cross(radial).normalized()
        else:
            normal = self.prepared.supports[0].normal_at()
            plane = self.sketches[next(iter(self.selected))[0]].plane
            u, v = plane.x_dir, plane.y_dir
        return tuple(center), tuple({'depth': normal, 'u': u, 'v': v, 'angle': normal}[key])

    def refresh(self):
        self.timer.stop()
        self.ok.setEnabled(False)
        self.payload = self.prepared = None
        self.clear_overlay()
        self.profile_picker.set_selection(self.translate('{count} profiles selected').format(count=len(self.selected)),
                                          bool(self.selected), picking=self.role == 'profiles')
        self.render_support(int(self.face_index is not None))
        try:
            args = self.params()
            number = lambda value: evaluate_expression(str(value), self.values)
            prepared = rebuild_emboss(self.source, self.source_id, args, self.results, self.names, number)
            self.face_picker.set_selection(self.translate('{count} faces selected').format(count=len(prepared.supports)),
                                           True, picking=self.role == 'support')
            if self.preview.isChecked():
                owner = self.names.index(prepared.target)
                if self.input_actor is not None:
                    self.source_opacity = self.input_actor.GetProperty().GetOpacity()
                    self.input_actor.GetProperty().SetOpacity(min(.28, self.source_opacity))
                self.add_overlay(b123d_to_pro_mesh(prepared.shape.solids()[owner]), 'emboss_preview',
                                 color='#50c9bb' if number(args['depth']) > 0 else '#e9b576',
                                 opacity=.82, smooth_shading=True)
            self.prepared = prepared
            self.payload = replace(self.feature, parameters={FIELD: args})
            self.message.clear()
            self.ok.setEnabled(True)
        except (ValueError, KeyError, TypeError, RuntimeError) as exc:
            self.message.setText(self.translate(str(exc)))
        if self.handle is not None:
            self.handle.sync(render=False)
        self.manager.plotter.render()

    def accept(self):
        if self.timer.isActive():
            self.refresh()
        if self.payload is None or not self.ok.isEnabled():
            return
        try:
            if self.manager.parametric_graph is not self.graph:
                raise ValueError('The model changed. Reopen Emboss.')
            self.candidate = (self.graph if self.editing == self.payload else self.graph.replacing(self.payload)
                              if self.editing else self.graph.inserting(len(self.features), [self.payload]))
            self.result_shape = self.candidate.results[self.feature.id]
        except (ValueError, KeyError, RuntimeError) as exc:
            self.message.setText(self.translate(str(exc)))
            return
        super().accept()

    def cleanup(self, *_):
        self.closed = True
        self.timer.stop()
        if self.handle is not None:
            self.handle.close()
            self.handle = None
        self.clear_overlay()
        self.clear_profile_actors()
        if self.history is not None:
            self.history.close()
            self.history = None
        self.manager.plotter.render()
