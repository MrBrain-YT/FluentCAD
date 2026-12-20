"""Native face picking and exact contact review below the navigation cube."""
from dataclasses import replace

import build123d as cad
import numpy as np
import pyvista as pv
from PySide6 import QtCore, QtWidgets

from UI.main.panel_inputs import run_viewport_tool
from UI.model.component_graph import SLIDER_JOINT_KIND
from UI.model.document_units import LENGTH_UNITS
from UI.model.feature_graph import Feature
from UI.model.geometry_references import resolve_reference
from UI.model.tangent_contact_geometry import CONE, CYLINDER, PLANE, SPHERE, ROUND_MODES, face_kind
from UI.model.tangent_relationship import (TANGENT_KIND, live_tangent_position, make_tangent_face_reference,
                                           prepare_tangent_relationship, read_tangent_relationship)

_FOUNDATION_ERROR = 'The assembly changed. Reopen Slider Tangency.'
_REVIEW_PATH = 'tangent-relationship-preview'
_POINT_PATH = 'tangent-relationship-contact'


class TangentOverlay:
    """Color the reviewed exact solids and contact witness without pick side effects."""

    def __init__(self, plotter, current, mesh_for, manager):
        self.plotter, self.current, self.mesh_for = plotter, current, mesh_for
        self.manager = manager
        self.stock_view = None

    def _hide_previewed_stock(self, indices):
        actor = self.plotter.actors.get('main_part')
        current = self.manager.current_part
        if not indices or actor is None or current is None or not actor.GetVisibility():
            return
        moving = set(indices)
        # A face shared by both groups must remain on the stationary solid.
        mask, fixed = set(), set()
        for index in range(len(current.solids())):
            faces = self.manager.solid_body_face_ids(index)
            (mask if index in moving else fixed).update(faces)
        unique = mask - fixed
        mapper = actor.GetMapper()
        original = mapper.GetInput()
        if original is None or not unique:
            return
        mesh = pv.wrap(original)
        cell_faces = np.asarray(mesh.cell_data.get('face_id', ()))
        if len(cell_faces) != mesh.n_cells:
            return
        outside = np.flatnonzero(~np.isin(cell_faces, tuple(unique)))
        subset = mesh.extract_cells(outside).extract_surface(algorithm='dataset_surface') if len(outside) else pv.PolyData()
        mapper.SetInputData(subset)
        self.stock_view = mapper, original, subset

    def clear(self, render=True):
        if self.stock_view is not None:
            mapper, original, subset = self.stock_view
            if mapper.GetInput() is subset:
                mapper.SetInputData(original)
            self.stock_view = None
        self.plotter.remove_actor(_REVIEW_PATH, render=False)
        self.plotter.remove_actor(_POINT_PATH, render=False)
        if render:
            self.plotter.render()

    def update(self, candidate, position, indices):
        self.clear(render=False)
        try:
            if not self.current():
                return
            solids = candidate.latest_solid.solids()
            if indices:
                self._hide_previewed_stock(indices)
                part = cad.Compound(children=[solids[index] for index in indices])
                mesh = self.mesh_for(part)
                actor = self.plotter.add_mesh(mesh, name=_REVIEW_PATH, color='#e9ac60', opacity=.92,
                                              reset_camera=False, pickable=False, render=False)
                actor.UseBoundsOff()
            if position.contact.line:
                start, end = position.contact.line
                marker = pv.Line(tuple(start), tuple(end))
                style = {'line_width': 6., 'render_lines_as_tubes': True}
            else:
                # An exact-center render glyph can still be seen when the
                # native contact point is occluded by both touching skins.
                marker = pv.Sphere(radius=.35, center=tuple(position.contact.point), theta_resolution=16, phi_resolution=12)
                style = {}
            actor = self.plotter.add_mesh(marker, name=_POINT_PATH, color='#57e3d1', reset_camera=False,
                                          pickable=False, render=False, **style)
            actor.UseBoundsOff()
        finally:
            self.plotter.render()


def _body_label(graph, reference):
    from UI.model.component_graph import component_occurrence_projection

    creations, _, owners = component_occurrence_projection(graph)
    owner = owners.get(reference['body_id'])
    members = {row.occurrence.identity: row.definition.name for row in creations.values()}
    return members.get(owner)


def _translated_refs(ref, new_source_id):
    return {**ref, 'feature_id': new_source_id, 'local': {**ref['local'], 'feature_id': new_source_id}}


class TangentRelationshipDialog(QtWidgets.QDialog):
    def __init__(self, graph, manager, current, preview, clear_preview, parent=None, *, editing=None,
                 follower_id=None, translate=str):
        super().__init__(parent)
        self.setWindowTitle(translate('Edit Tangent Relationship' if editing else 'Tangent Relationship'))
        self.setObjectName('tangentRelationshipDialog')
        self.setProperty('anchorUnderCube', True)
        self.setProperty('cancelPickBeforeClose', True)
        self.graph, self.manager, self.current = graph, manager, current
        self.preview, self.clear_preview, self.tr_text = preview, clear_preview, translate
        self.editing = editing
        self.prefix = graph.before(editing.id) if editing else graph
        self.source_id = self.prefix.latest_solid_id
        self.units = manager.document_units
        self.factor = LENGTH_UNITS[self.units]
        self.picking = None
        self.candidate = None
        self.position = None
        self.references = {'moving_face': None, 'support_face': None}
        saved = read_tangent_relationship(editing.parameters) if editing is not None else None
        if saved is not None:
            self.references.update(moving_face=saved.moving_face, support_face=saved.support_face)
        layout = QtWidgets.QVBoxLayout(self)
        explain = QtWidgets.QLabel(translate('Choose a Slider and two tangent faces. Only the follower travels; '
                                             'a supporting Slider or Revolute can drive the contact.'))
        explain.setWordWrap(True)
        layout.addWidget(explain)
        form = QtWidgets.QFormLayout()
        self.follower = QtWidgets.QComboBox()
        self.follower.addItem(translate('Select a Slider'), None)
        for step in self.prefix.steps_of_kind(SLIDER_JOINT_KIND):
            if step.id in self.prefix.results and not step.suppressed:
                self.follower.addItem(step.name, step.id)
        index = self.follower.findData(saved.follower if saved else follower_id)
        if index <= 0 and self.follower.count() == 2:
            index = 1
        self.follower.setCurrentIndex(max(0, index))
        form.addRow(translate('Follower Slider'), self.follower)
        self.pick_buttons = {}
        self.labels = {}
        for role, name in (('moving_face', 'Follower face'), ('support_face', 'Supporting face')):
            cell = QtWidgets.QWidget()
            row = QtWidgets.QHBoxLayout(cell)
            row.setContentsMargins(0, 0, 0, 0)
            label = QtWidgets.QLabel()
            label.setTextFormat(QtCore.Qt.TextFormat.PlainText)
            label.setWordWrap(True)
            choose = QtWidgets.QPushButton(translate('Select'))
            choose.setCheckable(True)
            choose.clicked.connect(lambda _checked=False, key=role: self.begin_pick(key))
            clear = QtWidgets.QToolButton()
            clear.setText('×')
            clear.setAccessibleName(translate('Clear selection'))
            clear.clicked.connect(lambda _checked=False, key=role: self.clear_face(key))
            row.addWidget(label, 1)
            row.addWidget(choose)
            row.addWidget(clear)
            form.addRow(translate(name), cell)
            self.pick_buttons[role] = choose
            self.labels[role] = label
        self.side = QtWidgets.QComboBox()
        for label, value in (('Nearest side at the initial pose', None),
                             ('Positive Slider side', 'positive'), ('Negative Slider side', 'negative')):
            self.side.addItem(translate(label), value)
        if saved:
            self.side.setCurrentIndex(max(0, self.side.findData(saved.branch)))
        form.addRow(translate('Round contact side'), self.side)
        self.driver = QtWidgets.QLabel()
        self.driver.setWordWrap(True)
        self.driver.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        form.addRow(translate('Support drive'), self.driver)
        self.fit = QtWidgets.QLabel()
        form.addRow(translate('Contact fit'), self.fit)
        layout.addLayout(form)

        self.message = QtWidgets.QLabel()
        self.message.setWordWrap(True)
        self.message.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        layout.addWidget(self.message)
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.StandardButton.Ok
                                                  | QtWidgets.QDialogButtonBox.StandardButton.Cancel)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        self.review_button = self.buttons.addButton(translate('Preview'), QtWidgets.QDialogButtonBox.ButtonRole.ActionRole)
        self.review_button.clicked.connect(self.review)
        layout.addWidget(self.buttons)
        self.follower.currentIndexChanged.connect(self._selection_changed)
        self.side.currentIndexChanged.connect(self._selection_changed)
        if not saved:
            self._apply_preselection()
        self._selection_changed()

    @property
    def picking_geometry(self):
        return bool(self.picking)

    def _apply_preselection(self):
        selected = tuple(self.manager.selected_face_ids)
        joint = self.prefix.feature_step(self.follower.currentData())
        if len(selected) != 2 or joint is None:
            return
        try:
            refs = [self._reference(index) for index in selected]
            moving, fixed = ([ref for ref in refs if ref['body_id'] in joint.parameters['members']],
                             [ref for ref in refs if ref['body_id'] not in joint.parameters['members']])
            if len(moving) == len(fixed) == 1:
                if self._kind(moving[0]) in (SPHERE, CYLINDER, CONE) and self._kind(fixed[0]) in (PLANE, SPHERE, CYLINDER):
                    self.references.update(moving_face=moving[0], support_face=fixed[0])
        except (ValueError, RuntimeError):
            return

    def _reference(self, index):
        ref = make_tangent_face_reference(self.graph, index)
        if self.source_id != self.graph.latest_solid_id:
            ref = _translated_refs(ref, self.source_id)
        self._kind(ref)
        return ref

    def _kind(self, ref):
        if ref is None:
            return None
        source = self.prefix.latest_solid
        index = resolve_reference(ref, source, self.source_id, body_names=self.prefix.body_names[self.source_id])
        return face_kind(source.faces()[index])

    def _selection_changed(self, *_):
        self.candidate = self.position = None
        self.clear_preview()
        self.buttons.button(QtWidgets.QDialogButtonBox.StandardButton.Ok).setEnabled(False)
        self.driver.clear()
        self.fit.clear()
        kinds = []
        for role, label in self.labels.items():
            ref = self.references[role]
            button = self.pick_buttons[role]
            with QtCore.QSignalBlocker(button):
                button.setChecked(self.picking == role)
            if ref is None:
                label.setText(self.tr_text('Not selected'))
                kinds.append(None)
            else:
                try:
                    kind = self._kind(ref)
                except (ValueError, RuntimeError):
                    kind = None
                kinds.append(kind)
                local = self.tr_text({'plane': 'Planar', 'sphere': 'Spherical', 'cylinder': 'Cylindrical', 'cone': 'Conical'}.get(kind, 'Unavailable'))
                owner = _body_label(self.prefix, ref)
                label.setText(f'{owner} · {local}' if owner else local)
        self.side.setEnabled(tuple(kinds) in ROUND_MODES)
        self.review_button.setEnabled(bool(all(kinds) and self.follower.currentData() and not self.picking))
        self.message.setText(self.tr_text({
            'moving_face': 'Click a spherical, cylindrical or conical face on the selected Slider occurrence.',
            'support_face': 'Click a planar, spherical or cylindrical face on another assembly body.',
        }.get(self.picking, 'Review the tangent position before committing.')))

    def begin_pick(self, role):
        self.picking = None if self.picking == role else role
        self._selection_changed()

    def clear_face(self, role):
        self.references[role] = None
        self.picking = role
        self._selection_changed()

    def cancel_geometry_pick(self):
        if not self.picking:
            return False
        self.picking = None
        self._selection_changed()
        return True

    def use_index(self, index):
        if not self.current():
            raise ValueError(_FOUNDATION_ERROR)
        role = self.picking
        if role not in self.references:
            return False
        ref = self._reference(index)
        mode = self._kind(ref)
        joint = self.prefix.feature_step(self.follower.currentData())
        if joint is None:
            raise ValueError('Select a Slider before choosing either face.')
        follower_body = ref['body_id'] in joint.parameters['members']
        if (role == 'moving_face' and (not follower_body or mode not in (SPHERE, CYLINDER, CONE))
                or role == 'support_face' and (follower_body or mode not in (PLANE, SPHERE, CYLINDER))):
            raise ValueError('The face does not match the selected tangent role.')
        self.references[role] = ref
        self.picking = None
        self._selection_changed()
        return True

    def scene_click(self):
        if not self.picking:
            return
        index, _ = self.manager._get_face_under_mouse()
        if index < 0:
            return
        try:
            self.use_index(index)
        except (ValueError, RuntimeError) as error:
            self.message.setText(self.tr_text(str(error)))

    def review(self):
        self.candidate = self.position = None
        self.clear_preview()
        self.buttons.button(QtWidgets.QDialogButtonBox.StandardButton.Ok).setEnabled(False)
        try:
            if not self.current():
                raise ValueError(_FOUNDATION_ERROR)
            branch = self.side.currentData() if self.side.isEnabled() else None
            source, parameters = prepare_tangent_relationship(
                self.graph, self.follower.currentData(), self.references['moving_face'],
                self.references['support_face'], branch, editing=self.editing)
            updated = (replace(self.editing, input_id=source, parameters=parameters, suppressed=False)
                       if self.editing else Feature.create(self.tr_text('Tangent Relationship'), TANGENT_KIND, parameters, source))
            ready = (self.graph.replacing(updated) if self.editing
                     else self.graph.inserting(len(self.graph.features), [updated]))
            if updated.id not in ready.results:
                raise ValueError(ready.blocked.get(updated.id, 'The tangent position could not be rebuilt.'))
            position = live_tangent_position(ready, updated.id)
            self.preview(ready, position, position.indices)
            self.position = position
            # Editing a deliberately suppressed relation must not enable it.
            self.candidate = (self.graph.replacing(replace(updated, suppressed=True))
                              if self.editing is not None and self.editing.suppressed else ready)
        except (ValueError, RuntimeError) as error:
            self.clear_preview()
            self.message.setText(self.tr_text(str(error)))
            return False
        position = self.position
        title = ready.feature_name(position.driver) if position.driver else self.tr_text('Fixed support')
        self.driver.setText(title)
        self.fit.setText(self.tr_text('Internal contact' if position.recipe.fit == 'internal' else 'External contact'))
        self.message.setText(self.tr_text('Tangent position: {travel} {unit}; axial correction: {delta} {unit}.').format(
            travel=f'{position.travel / self.factor:.7g}', delta=f'{position.contact.delta / self.factor:+.7g}',
            unit=self.tr_text(self.units)))
        self.buttons.button(QtWidgets.QDialogButtonBox.StandardButton.Ok).setEnabled(True)
        return True

    def accept(self):
        if self.current() and self.candidate is not None and not self.picking:
            super().accept()
        elif not self.current():
            self.review()


def open_tangent_relationship(owner, *, edit_id=None, follower_id=None):
    if not owner._direct_model_allowed():
        return False
    manager = owner.action_manager
    translate = getattr(getattr(owner, 'shell_language', None), 'text', str)
    if manager.active_component_occurrence is not None:
        owner.report_status(owner._component_context_notice())
        return False
    graph = manager.parametric_graph
    if graph is None or graph.latest_solid is None or manager.current_part is not graph.latest_solid:
        owner.report_status(translate('Open a parametric assembly before creating a tangent relationship.'))
        return False
    editing = graph.feature_step(edit_id) if edit_id else None
    if edit_id and (editing is None or editing.kind != TANGENT_KIND):
        return False

    from UI.model.ModelConverter import b123d_to_pro_mesh

    def current():
        return (baseline() and manager.document_units == units and manager.active_component_occurrence is None)

    units = manager.document_units
    baseline = owner._model_edit_baseline(manager, graph)
    overlay = TangentOverlay(owner.plotter, current, b123d_to_pro_mesh, manager)
    dialog = None
    locked, previous_click = manager.interaction_locked, manager.operation_scene_click
    try:
        dialog = TangentRelationshipDialog(graph, manager, current, overlay.update, overlay.clear,
                                            owner.window, editing=editing, follower_id=follower_id, translate=translate)
        manager.interaction_locked = True
        manager.operation_scene_click = dialog.scene_click
        accepted = run_viewport_tool(owner, dialog) == QtWidgets.QDialog.DialogCode.Accepted
        if not accepted or dialog.candidate is None:
            return False
        if not current():
            raise ValueError(_FOUNDATION_ERROR)
        manager.interaction_locked = locked
        overlay.clear()
        if dialog.candidate.to_data() == graph.to_data():
            return False
        if manager.install_parametric_graph(dialog.candidate, preserve_camera=True) is False:
            return False
        owner.report_status(translate('Tangent relationship saved. The original joints remain editable.'))
        return True
    except (ValueError, RuntimeError) as error:
        owner.report_status(translate(str(error)))
        return False
    finally:
        manager.operation_scene_click = previous_click
        manager.interaction_locked = locked
        overlay.clear()
        if dialog is not None:
            dialog.deleteLater()
