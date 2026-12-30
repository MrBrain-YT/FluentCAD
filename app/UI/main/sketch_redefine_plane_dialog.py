"""Native confirmation for an exact, checked sketch redefinition."""
from PySide6 import QtCore, QtWidgets

from UI.model.document_units import LENGTH_UNITS
from UI.model.sketch_redefine_plane import (
    can_review_redefine_placements, collect_redefine_support_choices, redefine_sketch_plane, redefine_sketch_plane_from_face,
    redefine_sketch_plane_from_later_datum, redefine_sketch_plane_from_origin,
    redefine_sketch_plane_from_surface, redefine_sketch_plane_from_later_surface,
)
from UI.model.sketch_plane_reprojection import can_reproject_live_links
from UI.model.sketch_reprojected_moves import ReprojectedMirror, ReprojectedScale, ReprojectedSupportMove


class _ReviewSummary(QtWidgets.QWidget):
    """Keep the entire wrapped review reachable in the outer scroll area."""

    def __init__(self):
        super().__init__()
        self.label = QtWidgets.QLabel()
        self.label.setTextFormat(QtCore.Qt.PlainText)
        self.label.setWordWrap(True)
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.label)

    def set_text(self, text):
        self.label.setText(text)
        self._fit_height()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if event.oldSize().width() != event.size().width():
            self._fit_height()

    def _fit_height(self):
        height = max(0, self.label.heightForWidth(self.width()))
        if self.minimumHeight() != height:
            self.setMinimumHeight(height)


class SketchRedefinePlaneDialog(QtWidgets.QDialog):
    operation_panel_preferred_width = 480

    def __init__(self, graph, sketch_id, parent=None, *, units='mm', preview=None, translate=str,
                 protected_ids=(), visible_surface_ids=(), component_occurrence=None):
        super().__init__(parent)
        self.translate = translate
        self.setWindowTitle(translate('Redefine Sketch Plane'))
        self.setMinimumWidth(440)
        self.graph, self.sketch_id = graph, sketch_id
        from UI.model.lost_sketch_support import has_lost_sketch_support
        self.recovering_lost_support=has_lost_sketch_support(graph,sketch_id)
        self.component_occurrence = component_occurrence
        component = component_occurrence is not None
        self.plan = None
        self.units = units
        self.preview = preview
        if self.preview is not None:
            self.finished.connect(lambda _result: self.preview(None))
        self.protected_ids = frozenset(protected_ids)
        reviewed = collect_redefine_support_choices(
            graph, sketch_id, visible_surface_ids=visible_surface_ids, protected_ids=self.protected_ids,
            component_occurrence=component_occurrence, allow_reorient=True, allow_coplanar=True)
        self.choices = reviewed.datums
        self.face_choices = {choice.key:choice for choice in reviewed.faces}
        self.origin_choices = {choice.key:choice for choice in reviewed.origins}
        self.surface_choices = {choice.key:choice for choice in reviewed.surfaces}
        self.later_choices = {choice.identifier:choice for choice in reviewed.later_datums}
        self.later_surface_choices = {choice.key:choice for choice in reviewed.later_surfaces}
        choices = (*self.choices, *self.face_choices.values(), *self.origin_choices.values(),
                   *self.later_choices.values(), *self.surface_choices.values(), *self.later_surface_choices.values())
        if not choices:
            raise ValueError('No compatible sketch support is available.')
        features = {step.id: step for step in graph.features}
        current = features.get(features[sketch_id].input_id)
        form = QtWidgets.QFormLayout(self)
        form.setRowWrapPolicy(QtWidgets.QFormLayout.WrapLongRows)
        support_label=current.name if current else translate('Sketch datum plane')
        if self.recovering_lost_support:support_label+=' ('+translate('Unavailable')+')'
        current_support = QtWidgets.QLabel(support_label)
        current_support.setTextFormat(QtCore.Qt.PlainText)
        current_support.setWordWrap(True)
        form.addRow(translate('Current support'), current_support)
        self.allow_reorient = QtWidgets.QCheckBox(translate('Allow rotated or tilted planes'))
        self.allow_reorient.setVisible(any(choice.rotation for choice in choices))
        self.allow_reorient.setToolTip(translate('Keep the same local sketch coordinates and move the geometry into the new frame.'))
        form.addRow(self.allow_reorient)
        self.allow_coplanar = QtWidgets.QCheckBox(translate('Allow shifting within the same plane'))
        self.allow_coplanar.setObjectName('sketchRedefineAllowCoplanar')
        self.allow_coplanar.setVisible(any(choice.in_plane_shift for choice in choices))
        self.allow_coplanar.setToolTip(translate(
            'Keep local sketch coordinates and move the geometry to a different origin on the same plane.'))
        form.addRow(self.allow_coplanar)
        self.use_face = QtWidgets.QCheckBox(translate('Use a planar face from before the sketch'))
        self.use_face.setObjectName('sketchRedefineUseEarlierFace')
        self.use_face.setVisible(bool(self.face_choices))
        self.use_face.setChecked(bool(self.face_choices) and not self.choices)
        self.use_face.setToolTip(translate(
            'Use a face from the solid as it existed before this sketch. Later geometry is not eligible.'))
        form.addRow(self.use_face)
        self.use_surface = QtWidgets.QCheckBox(translate('Use an earlier independent planar surface'))
        self.use_surface.setObjectName('sketchRedefineUseEarlierSurface')
        self.use_surface.setVisible(bool(self.surface_choices))
        self.use_surface.setChecked(bool(self.surface_choices) and not self.choices and not self.face_choices)
        self.use_surface.setToolTip(translate('The sketch remains linked to this named surface and follows later edits.'))
        form.addRow(self.use_surface)
        self.use_origin = QtWidgets.QCheckBox(translate('Use a model origin plane'))
        self.use_origin.setObjectName('sketchRedefineUseOrigin')
        self.use_origin.setVisible(bool(self.origin_choices))
        self.use_origin.setChecked(bool(self.origin_choices) and not self.choices and not self.face_choices and not self.surface_choices)
        self.use_origin.setToolTip(translate('Choose the native XY, XZ or YZ frame without a pre-existing datum.'))
        form.addRow(self.use_origin)
        self.use_later = QtWidgets.QCheckBox(translate('Move an independent later datum before this sketch'))
        self.use_later.setObjectName('sketchRedefineUseLaterDatum')
        self.use_later.setVisible(bool(self.later_choices))
        self.use_later.setToolTip(translate(
            'Preview one explicit Timeline move. The selected datum keeps its existing identity.'))
        form.addRow(self.use_later)
        self.use_later_surface = QtWidgets.QCheckBox(translate('Move an independent later surface before this sketch'))
        self.use_later_surface.setObjectName('sketchRedefineUseLaterSurface')
        self.use_later_surface.setVisible(bool(self.later_surface_choices))
        self.use_later_surface.setToolTip(translate('Only the selected surface moves in the Timeline; its existing sketch stays put.'))
        form.addRow(self.use_later_surface)
        self.allow_reproject = QtWidgets.QCheckBox(translate('Reproject linked geometry onto the new plane'))
        self.allow_reproject.setToolTip(translate(
            'Keep live links. Affected profiles and extrusions may change size; review the preview before applying.'))
        if self.recovering_lost_support:
            self.allow_reproject.setVisible(False)
        elif component:
            from UI.model.component_origin_redefine import can_reproject_component_origins

            self.allow_reproject.setVisible(can_reproject_component_origins(graph, sketch_id))
        else:
            params = features[sketch_id].parameters
            offers_reprojection = can_reproject_live_links(params)
            self.allow_reproject.setVisible(offers_reprojection)
            if offers_reprojection and any(link.get('operation') in ('include','project_surface')
                                           for link in params.get('links', ())):
                self.allow_reproject.setText(translate('Reproject planar links; keep spatial references fixed'))
                self.allow_reproject.setToolTip(translate(
                    'Planar projections rebuild on the new plane. Spatial reference curves keep their model coordinates.'))
        self.allow_reproject.toggled.connect(self.review)
        form.addRow(self.allow_reproject)
        self.allow_placements = QtWidgets.QCheckBox(translate('Review downstream Move, Scale and Mirror'))
        self.allow_placements.setVisible(not component and not self.recovering_lost_support and can_review_redefine_placements(graph, sketch_id))
        self.allow_placements.setToolTip(translate(
            'Keep the world-space placement settings and review the resulting bodies before applying.'))
        self.allow_placements.toggled.connect(self.review)
        form.addRow(self.allow_placements)
        from UI.model.sketch_native_chain_redefine import can_review_native_chain
        self.allow_native_chain = QtWidgets.QCheckBox(translate('Review isolated downstream solid operations'))
        self.allow_native_chain.setObjectName('sketchRedefineReviewNativeChain')
        self.allow_native_chain.setToolTip(translate(
            'Verify the original physical geometry references and rebuild the isolated solid history on an earlier datum.'))
        self.allow_native_chain.setVisible(not component and not self.recovering_lost_support
                                           and can_review_native_chain(graph,sketch_id))
        self.allow_native_chain.toggled.connect(self.review)
        form.addRow(self.allow_native_chain)
        self.plane = QtWidgets.QComboBox()
        self.plane.setAccessibleName(translate('New sketch plane'))
        form.addRow(translate('New support'), self.plane)
        self.review_summary = _ReviewSummary()
        self.review_label = self.review_summary.label
        form.addRow(self.review_summary)
        self.preview_enabled = QtWidgets.QCheckBox(translate('Preview in Canvas'))
        self.preview_enabled.setToolTip(translate(
            'Gold shows the current sketch, teal the proposed position, and pink the model points that stay fixed.'))
        self.preview_enabled.setChecked(True)
        self.preview_enabled.setVisible(preview is not None)
        self.preview_enabled.toggled.connect(self.update_preview)
        form.addRow(self.preview_enabled)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.confirm = buttons.button(QtWidgets.QDialogButtonBox.Ok)
        self.confirm.setText(translate('Redefine'))
        buttons.button(QtWidgets.QDialogButtonBox.Cancel).setText(translate('Cancel'))
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)
        self.plane.currentIndexChanged.connect(self.review)
        self.allow_reorient.toggled.connect(self.populate_planes)
        self.allow_coplanar.toggled.connect(self.populate_planes)
        for control in (self.use_face, self.use_origin, self.use_later, self.use_surface, self.use_later_surface):
            control.toggled.connect(lambda checked, item=control: self.switch_support(checked, item))
        self.populate_planes()

    def switch_support(self, checked, selected):
        if checked:
            for other in (self.use_face, self.use_origin, self.use_later, self.use_surface, self.use_later_surface):
                if other is not selected and other.isChecked():
                    with QtCore.QSignalBlocker(other):
                        other.setChecked(False)
        if any(control.isChecked() for control in (self.use_later,self.use_later_surface)):
            with QtCore.QSignalBlocker(self.allow_native_chain):
                self.allow_native_chain.setChecked(False)
            self.allow_native_chain.setEnabled(False)
        else:
            self.allow_native_chain.setEnabled(True)
        self.populate_planes()

    def allowed_choice(self, choice):
        return ((not choice.rotation or self.allow_reorient.isChecked())
                and (not choice.in_plane_shift or self.allow_coplanar.isChecked()))

    def populate_planes(self):
        previous = self.plane.currentData()
        with QtCore.QSignalBlocker(self.plane):
            self.plane.clear()
            if self.use_later_surface.isChecked():
                self.plane.addItem(self.translate('Choose an independent later planar surface…'), None)
                for choice in self.later_surface_choices.values():
                    if self.allowed_choice(choice):
                        self.plane.addItem(f'{choice.position}. {choice.source_name}', choice.key)
            elif self.use_later.isChecked():
                self.plane.addItem(self.translate('Choose an independent later datum…'), None)
                for choice in self.later_choices.values():
                    if self.allowed_choice(choice):
                        self.plane.addItem(f'{choice.position}. {choice.name}', choice.identifier)
            elif self.use_origin.isChecked():
                self.plane.addItem(self.translate('Choose an origin plane…'), None)
                for choice in self.origin_choices.values():
                    if self.allowed_choice(choice):
                        self.plane.addItem(self.translate('Origin · {plane}').format(plane=choice.name), choice.key)
            elif self.use_surface.isChecked():
                self.plane.addItem(self.translate('Choose an earlier planar surface…'), None)
                for choice in self.surface_choices.values():
                    if self.allowed_choice(choice):
                        self.plane.addItem(f'{choice.position}. {choice.source_name}', choice.key)
            elif self.use_face.isChecked():
                self.plane.addItem(self.translate('Choose an earlier planar face…'), None)
                for choice in self.face_choices.values():
                    if self.allowed_choice(choice):
                        label = self.translate('{source} · Face {face}').format(
                            source=choice.source_name, face=choice.index + 1)
                        self.plane.addItem(label, choice.key)
            else:
                self.plane.addItem(self.translate('Choose an earlier datum plane…'), None)
                for choice in self.choices:
                    if self.allowed_choice(choice):
                        self.plane.addItem(f'{choice.position}. {choice.name}', choice.identifier)
            self.plane.setCurrentIndex(max(0, self.plane.findData(previous)))
        self.review()

    def review(self):
        self.plan = None
        if plane := self.plane.currentData():
            try:
                options = dict(allow_reorient=self.allow_reorient.isChecked(),
                               allow_reproject=self.allow_reproject.isChecked(),
                               allow_placements=self.allow_placements.isChecked(),
                               allow_coplanar=self.allow_coplanar.isChecked())
                support = self.face_choices.get(plane) if self.use_face.isChecked() else None
                origin = self.origin_choices.get(plane) if self.use_origin.isChecked() else None
                if self.use_later_surface.isChecked():
                    source = self.later_surface_choices[plane]
                    self.plan = redefine_sketch_plane_from_later_surface(
                        self.graph, self.sketch_id, source.source_id, protected_ids=self.protected_ids,
                        support_name=self.translate('Sketch surface support'), **options)
                elif self.use_later.isChecked():
                    self.plan = redefine_sketch_plane_from_later_datum(
                        self.graph, self.sketch_id, plane, protected_ids=self.protected_ids,
                        component_occurrence=self.component_occurrence, **options)
                elif origin is not None:
                    self.plan = redefine_sketch_plane_from_origin(
                        self.graph, self.sketch_id, origin.name,
                        support_name=self.translate('Sketch origin plane {plane}').format(plane=origin.name),
                        allow_native_chain=self.allow_native_chain.isChecked(), **options)
                elif self.use_surface.isChecked():
                    source = self.surface_choices[plane]
                    self.plan = redefine_sketch_plane_from_surface(
                        self.graph, self.sketch_id, source.source_id,
                        support_name=self.translate('Sketch surface support'),
                        allow_native_chain=self.allow_native_chain.isChecked(), **options)
                elif support is not None:
                    self.plan = redefine_sketch_plane_from_face(
                        self.graph, self.sketch_id, support.source_id, support.index,
                        support_name=self.translate('Sketch face support'),
                        allow_native_chain=self.allow_native_chain.isChecked(), **options)
                else:
                    self.plan = redefine_sketch_plane(self.graph, self.sketch_id, plane,
                                                       component_occurrence=self.component_occurrence,
                                                       allow_native_chain=self.allow_native_chain.isChecked(), **options)
                if self.plan.restored_lost_support:
                    names=', '.join(self.plan.graph.feature_step(key).name for key in self.plan.recovered_ids)
                    summary=self.translate('The old sketch support is unavailable. Only the restored sketch and rebuilt geometry are shown; no old position is reconstructed. Recovered: {features}.').format(features=names)
                    if self.plan.recovered_link_ids:
                        summary+=' '+self.translate('Rebuilt {count} live links from their original sources; no saved fallback was used.').format(count=len(self.plan.recovered_link_ids))
                        from UI.model.sketch_generic_trimmed_closest import is_generic_approximate_curve_name
                        if any(is_generic_approximate_curve_name(name) for name,_ in self.plan.graph.results[self.sketch_id].linked_edges):
                            summary+=' '+self.translate('Approximate closest curves are shown as linked references, not profile boundaries.')
                    self.review_summary.set_text(summary)
                    self.confirm.setEnabled(True);self.update_preview();return
                shift = ', '.join(f'{value / LENGTH_UNITS[self.units]:+.6g}' for value in self.plan.shift)
                consumers = (*self.plan.extrusions, *self.plan.sweeps, *self.plan.revolutions, *self.plan.pipes,
                             *(item.name for item in self.plan.local_booleans))
                dependencies = (self.translate('Rebuilds: {features}').format(features=', '.join(consumers))
                                if consumers else self.translate('No dependent extrusions.'))
                rotation = (' ' + self.translate('Frame rotation: {rotation:.6g}°; plane tilt: {tilt:.6g}°.').format(
                    rotation=self.plan.rotation, tilt=self.plan.tilt) if self.plan.rotation else '')
                stationary = ('\n' + self.translate('Detached 3D curves stay at their current world positions.')
                              if self.plan.fixed_curves else '')
                if self.plan.fixed_live_curves:
                    stationary += '\n' + self.translate('Live spatial reference curves stay fixed in model coordinates.')
                    from UI.model.sketch_generic_trimmed_closest import is_generic_approximate_curve_name
                    if any(map(is_generic_approximate_curve_name,self.plan.fixed_live_curves)):
                        stationary += '\n' + self.translate('Approximate closest curves stay fixed as references, not profile boundaries.')
                    current_sketch = self.plan.graph.results[self.sketch_id]
                    if set(self.plan.fixed_live_curves) & current_sketch.interior_reference_sections:
                        stationary += '\n' + self.translate('Closed interior intersections stay fixed as references without a physical seam, not profile boundaries or Pipe paths.')
                surface_points = (*self.plan.fixed_planar_projection_points, *self.plan.fixed_cylindrical_projection_points,
                                  *self.plan.fixed_conical_projection_points, *self.plan.fixed_spherical_projection_points,
                                  *self.plan.fixed_toroidal_projection_points, *self.plan.fixed_bezier_projection_points,
                                  *self.plan.fixed_bspline_projection_points, *self.plan.fixed_numerical_projection_points)
                if len(self.plan.fixed_live_points) > len(surface_points):
                    stationary += '\n' + self.translate('Live conical corner points stay fixed in model coordinates.')
                if self.plan.fixed_planar_projection_points:
                    stationary += '\n' + self.translate('Live point projections on planar faces stay fixed in model coordinates.')
                if self.plan.fixed_cylindrical_projection_points:
                    stationary += '\n' + self.translate('Live point projections on cylindrical faces stay fixed in model coordinates.')
                if self.plan.fixed_conical_projection_points:
                    stationary += '\n' + self.translate('Live point projections on conical faces stay fixed in model coordinates.')
                if self.plan.fixed_spherical_projection_points:
                    stationary += '\n' + self.translate('Live point projections on spherical faces stay fixed in model coordinates.')
                if self.plan.fixed_toroidal_projection_points:
                    stationary += '\n' + self.translate('Live point projections on toroidal faces stay fixed in model coordinates.')
                if self.plan.fixed_live_points and self.preview is not None:
                    stationary += '\n' + self.translate(
                        'Pink markers: {count} linked model points stay fixed.').format(
                        count=len(self.plan.fixed_live_points))
                if self.plan.fixed_bspline_projection_points:
                    stationary += '\n' + self.translate('Live point projections on B-spline faces stay fixed in model coordinates.')
                if self.plan.fixed_bezier_projection_points:
                    stationary += '\n' + self.translate('Live point projections on Bézier faces stay fixed in model coordinates.')
                if self.plan.fixed_numerical_projection_points:
                    stationary += '\n' + self.translate('Live numerical closest points stay fixed in model coordinates.')
                if self.plan.fixed_detached_points:
                    stationary += '\n' + self.translate('Detached 3D points stay at their current world positions.')
                if self.plan.fixed_pipes:
                    stationary += '\n' + self.translate('Pipes that stay fixed: {features}').format(
                        features=', '.join(self.plan.fixed_pipes))
                advanced = self.plan.advanced_datum or self.plan.advanced_surface
                if advanced and advanced.stationary_pipe_ids:
                    stationary += '\n' + self.translate(
                        'The support crosses {count} Pipe entries in the Timeline; their paths stay fixed.'
                    ).format(count=len(advanced.stationary_pipe_ids))
                if self.plan.reprojected_links:
                    summary = self.translate('Native geometry and constraints are retained; live links were reprojected.')
                    if self.plan.reprojected_origin_guides:
                        summary = self.translate(
                            'Constraints retained. Construction lines following reprojected component origins: {count}.'
                        ).format(count=self.plan.reprojected_origin_guides)
                    factor = LENGTH_UNITS[self.units] ** 3
                    for row in self.plan.resized_extrusions:
                        summary += ('\n' + self.translate('{name}: {old:.6g} → {new:.6g} {unit}³').format(
                            name=row.name, old=row.old_volume / factor, new=row.new_volume / factor, unit=self.units))
                        if len(row.draft_angles) == 1:
                            summary += ' ' + self.translate('Draft preserved: {angle:.6g}°.').format(
                                angle=row.draft_angles[0])
                        elif len(row.draft_angles) == 2:
                            summary += ' ' + self.translate(
                                'Draft preserved: first side {first:.6g}°, opposite side {second:.6g}°.').format(
                                    first=row.draft_angles[0], second=row.draft_angles[1])
                        openings = sum(body.openings for body in row.bodies)
                        if openings:
                            summary += ' ' + self.translate('Through openings preserved: {count}.').format(count=openings)
                        if len(row.bodies) > 1:
                            for body in row.bodies:
                                summary += ('\n' + self.translate('Body {position}: {old:.6g} → {new:.6g} {unit}³').format(
                                    position=body.position, old=body.old_volume / factor,
                                    new=body.new_volume / factor, unit=self.units))
                else:
                    summary = self.translate('Local geometry and constraints are retained.')
                if (count := len(self.plan.owned_consumer_bodies)) > 1:
                    summary += '\n' + self.translate('Moving bodies in this component: {count}.').format(count=count)
                for move in self.plan.retained_moves:
                    if isinstance(move, ReprojectedSupportMove):
                        motion = move.motion
                        if motion.angle is None:
                            travel = ', '.join(f'{value / LENGTH_UNITS[self.units]:+.6g}'
                                               for value in motion.components)
                            summary += ('\n' + self.translate(
                                '{name}: translation along {support}, {shift} {unit}, bodies: {count}.').format(
                                    name=move.name, support=motion.support, shift=travel,
                                    unit=self.units, count=len(move.targets)))
                        else:
                            summary += ('\n' + self.translate(
                                '{name}: rotation about {support}, {angle:+.6g}°, bodies: {count}.').format(
                                    name=move.name, support=motion.support,
                                    angle=motion.angle, count=len(move.targets)))
                        continue
                    if isinstance(move, ReprojectedMirror):
                        summary += ('\n' + self.translate(
                            '{name}: reflected across {datum}, offset {offset:+.6g} {unit}, bodies: {count}.').format(
                                name=move.name, datum=move.datum, offset=move.offset / LENGTH_UNITS[self.units],
                                unit=self.units, count=len(move.targets)))
                        continue
                    if isinstance(move, ReprojectedScale):
                        center = ', '.join(f'{value / LENGTH_UNITS[self.units]:+.6g}' for value in move.center)
                        if isinstance(move.factor, tuple):
                            factors = ', '.join(f'{value:.6g}' for value in move.factor)
                            label = self.translate('{name}: scale X, Y, Z ×{factors}, center {center} {unit}, bodies: {count}.')
                        else:
                            factors = f'{move.factor:.6g}'
                            label = self.translate('{name}: uniform scale ×{factor:.6g}, center {center} {unit}, bodies: {count}.')
                        summary += '\n' + label.format(name=move.name, factor=move.factor, factors=factors, center=center,
                                                      unit=self.units, count=len(move.targets))
                        if move.frame:
                            summary += ' ' + self.translate('Coordinate system: {frame}.').format(frame=move.frame)
                        if move.center_frame and move.center_frame != move.frame:
                            summary += ' ' + self.translate('Scale center frame: {frame}.').format(
                                frame=move.center_frame)
                        continue
                    travel = ', '.join(f'{value / LENGTH_UNITS[self.units]:+.6g}' for value in move.translation)
                    summary += ('\n' + self.translate(
                        '{name}: world translation {shift} {unit}, bodies: {count}.').format(
                            name=move.name, shift=travel, unit=self.units, count=len(move.targets)))
                    if any(move.rotation):
                        angles = ', '.join(f'{value:+.6g}°' for value in move.rotation)
                        pivot = ', '.join(f'{value / LENGTH_UNITS[self.units]:+.6g}' for value in move.pivot)
                        label = ('Rotation X, Y, Z: {angles}; fixed world pivot {pivot} {unit}.'
                                 if move.identifier in self.plan.fixed_pipe_move_ids else
                                 'Rotation X, Y, Z: {angles}; pivot {pivot} {unit}.')
                        summary += ' ' + self.translate(label).format(angles=angles, pivot=pivot, unit=self.units)
                if (advanced := self.plan.advanced_datum) is not None:
                    summary += '\n' + self.translate(
                        'Timeline: move {name} from step {old} to step {new}, directly before the sketch.').format(
                            name=advanced.name, old=advanced.old_position, new=advanced.new_position)
                if self.plan.origin_plane is not None:
                    summary += '\n' + self.translate('Fixed origin plane: {plane}.').format(plane=self.plan.origin_plane)
                if self.plan.in_plane_shift:
                    summary += '\n' + self.translate('The sketch moves within its plane without changing its orientation.')
                if (advanced := self.plan.advanced_surface) is not None:
                    summary += '\n' + self.translate(
                        '{surface} moves from Timeline step {old} to {new}; its source sketch stays in place.'
                    ).format(surface=advanced.name, old=advanced.old_position, new=advanced.new_position)
                if self.plan.support_surface is not None:
                    summary += ' ' + self.translate('Purple shows the earlier planar surface.')
                if self.plan.support_face is not None:
                    summary += '\n' + self.translate(
                        'Purple shows the source face. The new sketch plane stays linked to that face.')
                shown_extrusions = (*self.plan.surface_extrusion_ids, *self.plan.face_extrusion_ids)
                if shown_extrusions and not self.plan.resized_extrusions:
                    factor = LENGTH_UNITS[self.units] ** 3
                    summary += ' ' + self.translate('Blue shows the rebuilt extrusion.')
                    for identifier in shown_extrusions:
                        previous = self.graph.results[identifier]
                        result = self.plan.graph.results[identifier]
                        summary += '\n' + self.translate('{name}: {old:.6g} → {new:.6g} {unit}³').format(
                            name=self.graph.feature_step(identifier).name, old=previous.volume / factor,
                            new=result.volume / factor, unit=self.units)
                if self.plan.moved_inline_curves:
                    summary += '\n' + self.translate(
                        'Embedded 3D curves that move with the sketch: {count}.').format(
                            count=len(self.plan.moved_inline_curves))
                next_placement = {item.input_id: item for item in self.plan.retained_moves}
                fixed_ids=set(self.plan.fixed_pipe_move_ids)
                for stage in self.plan.retained_moves:
                    if stage.identifier not in fixed_ids or stage.input_id in fixed_ids:
                        continue
                    terminal=stage
                    count=1
                    while (following:=next_placement.get(terminal.identifier)) is not None and following.identifier in fixed_ids:
                        terminal=following
                        count+=1
                    if count>1:
                        summary+='\n'+self.translate(
                            'The tube retains both world placements. Preview shows only the final position: {name}.'
                        ).format(name=terminal.name)
                bare_booleans = False
                for item in self.plan.local_booleans:
                    volume_scale = LENGTH_UNITS[self.units] ** 3
                    summary += '\n' + self.translate(
                        '{name}: stock and tool stay linked to this sketch. Volume: {old:.6g} → {new:.6g} {unit}³.'
                    ).format(name=item.name, old=item.stock_volume / volume_scale,
                             new=item.result_volume / volume_scale, unit=self.units)
                    if len(item.profile_keys) > 1:
                        for index, change in enumerate(item.tool_changes, 1):
                            summary += '\n' + self.translate(
                                'Profile {index}: material change {change:+.6g} {unit}³.'
                            ).format(index=index, change=change / volume_scale, unit=self.units)
                    length_scale = LENGTH_UNITS[self.units]
                    if item.span.mode != 'one-sided' or item.span.offset or item.draft_angles:
                        summary += ' ' + self.translate(
                            'Local tool limits: {lower:+.6g} to {upper:+.6g} {unit}; start offset {offset:+.6g} {unit}.'
                        ).format(lower=item.span.lower / length_scale, upper=item.span.upper / length_scale,
                                 offset=item.span.offset / length_scale, unit=self.units)
                    if len(item.draft_angles) == 1:
                        summary += ' ' + self.translate('Tool taper: {angle:+.6g}°.').format(angle=item.draft_angles[0])
                    elif item.draft_angles:
                        primary, opposite = item.draft_angles
                        summary += ' ' + self.translate(
                            'Tool taper: first side {primary:+.6g}°, opposite side {opposite:+.6g}°.'
                        ).format(primary=primary, opposite=opposite)
                    downstream = next_placement.get(item.identifier)
                    if downstream is None:
                        bare_booleans = True
                    else:
                        while following := next_placement.get(downstream.identifier):
                            downstream = following
                        summary += ' ' + self.translate('Final placement: {name}.').format(name=downstream.name)
                if bare_booleans:
                    summary += ' ' + self.translate('Blue shows the checked Boolean result.')
                covered = {stage.input_id for stage in (*self.plan.retained_moves, *self.plan.local_booleans)}
                if any(identifier not in covered for identifier in self.plan.rigid_consumer_ids):
                    summary += ' ' + self.translate('Blue shows the rebuilt Sweep, Revolve or Pipe bodies.')
                if self.plan.retained_moves:
                    summary += ' ' + self.translate('Blue shows the final positioned bodies.')
                if self.plan.native_chain_ids:
                    names = ', '.join(self.plan.graph.feature_step(identity).name for identity in self.plan.native_chain_ids)
                    summary += ' ' + self.translate(
                        'Verified solid history: {features}. Rebound physical references: {count}. Blue shows the final body.'
                    ).format(features=names,count=self.plan.rebound_native_references)
                offset = self.translate('Origin shift X, Y, Z: {shift} {unit}.').format(shift=shift, unit=self.units)
                self.review_summary.set_text(f'{offset}{rotation}\n{summary} {dependencies}{stationary}')
            except (ValueError, RuntimeError) as exc:
                self.review_summary.set_text(self.translate(str(exc)))
        else:
            hint = ('Enable rotation or in-plane shifting to see additional supports.' if self.plane.count() == 1 else
                    'The surface stays in place until Redefine.' if self.use_later_surface.isChecked() else
                    'The datum stays in place until Redefine.' if self.use_later.isChecked() else
                    'Choose an origin plane. Nothing moves until Redefine.' if self.use_origin.isChecked() else
                    'Choose an earlier planar surface. Nothing moves until Redefine.' if self.use_surface.isChecked() else
                    'Choose an earlier planar face. Nothing moves until Redefine.' if self.use_face.isChecked() else
                    'Choose an earlier datum plane. Nothing moves until Redefine.')
            self.review_summary.set_text(self.translate(hint))
        self.confirm.setEnabled(self.plan is not None)
        self.update_preview()

    def update_preview(self):
        if self.preview is not None:
            self.preview(self.plan if self.preview_enabled.isChecked() else None)
