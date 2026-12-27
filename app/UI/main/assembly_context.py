"""Review source-local context points before writing the explicitly selected file."""

import build123d as cad
import numpy as np
import pyvista as pv
from PySide6 import QtCore, QtWidgets

from UI.main.external_edit_in_place import _require_source_closed
from UI.main.panel_inputs import run_viewport_tool
from UI.model.assembly_context import begin_context, eligible_assembly_references
from UI.model.document_units import LENGTH_UNITS
from UI.model.external_edit_in_place import save_reviewed_source


def context_reference_caption(label, geometry, tr):
    if isinstance(geometry, cad.Plane):
        xyz, caption = geometry.origin, tr('Plane: {name}').format(name=label)
    elif isinstance(geometry, cad.Axis):
        xyz, caption = geometry.position, tr('Axis: {name}').format(name=label)
    elif isinstance(geometry,cad.Edge):
        if geometry.geom_type == cad.GeomType.CIRCLE and geometry.is_closed:
            xyz = geometry.arc_center
            caption = tr('Circle: {name}').format(name=label)
        else:
            kind = 'Arc: {name}' if geometry.geom_type == cad.GeomType.CIRCLE else 'Segment: {name}'
            xyz, caption = geometry.position_at(0.), tr(kind).format(name=label)
    else:
        xyz, caption = geometry, label
    return f'{caption} ({", ".join(f"{n:.6g}" for n in xyz)} mm)'


class AssemblyPointContextDialog(QtWidgets.QDialog):
    def __init__(self, owner, session, points, tr, *, intact=None):
        super().__init__(owner.window)
        self.setProperty('anchorUnderCube', True)
        self.setObjectName('assemblyPointContextReview')
        contains_frames = any(isinstance(value, (cad.Plane, cad.Axis, cad.Edge)) for _, value in points.values())
        create_title = 'Create Assembly Context References' if contains_frames else 'Create Assembly Context Point'
        self.setWindowTitle(tr('Refresh Assembly Context' if session.existing else create_title))
        self.session, self.points, self.tr = session, points, tr
        self.intact = intact or (lambda: True)
        self.plotter = owner.action_manager.plotter
        self.marker = 'assembly-context-reviewed-point'
        self.plane_marker = 'assembly-context-reviewed-plane'
        self.axis_marker = 'assembly-context-reviewed-axis'
        self.segment_marker = 'assembly-context-reviewed-segment'
        self.arc_marker = 'assembly-context-reviewed-arc'
        self.showing_marker = False
        self.candidate = None
        layout = QtWidgets.QVBoxLayout(self)
        self._note(layout, tr('Save changes to this source file: {path}').format(path=str(session.path)))
        self.multi = QtWidgets.QCheckBox(tr('Choose several assembly references' if contains_frames else
                                          'Choose several assembly reference points'))
        self.multi.setObjectName('assemblyContextMulti')
        self.multi.setVisible(session.existing is None and len(points) > 1)
        layout.addWidget(self.multi)
        self.pick = QtWidgets.QComboBox(self)
        self.pick.setObjectName('assemblyPointContextAnchor')
        self.point_list = QtWidgets.QListWidget()
        self.point_list.setObjectName('assemblyContextPointList')
        self.point_list.setAccessibleName(tr('Assembly references' if contains_frames else 'Assembly reference points'))
        self.point_list.setMaximumHeight(150)
        for identity, (label, geometry) in points.items():
            text = context_reference_caption(label, geometry, tr)
            self.pick.addItem(text, identity)
            item = QtWidgets.QListWidgetItem(text, self.point_list)
            item.setData(QtCore.Qt.UserRole, identity)
            item.setCheckState(QtCore.Qt.Checked if session.existing else QtCore.Qt.Unchecked)
            if session.existing:
                item.setFlags(item.flags() & ~QtCore.Qt.ItemIsUserCheckable)
        layout.addWidget(self.pick)
        layout.addWidget(self.point_list)
        self.details = self._note(layout, '')
        self._note(layout, tr('Assembly Undo restores the pinned revision, not the saved source file.'))
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Save | QtWidgets.QDialogButtonBox.Cancel)
        self.save = buttons.button(QtWidgets.QDialogButtonBox.Save)
        self.save.setText(tr('Save Source and Update Assembly'))
        self.save.setAutoDefault(False)
        buttons.button(QtWidgets.QDialogButtonBox.Cancel).setDefault(True)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.pick.currentIndexChanged.connect(self.stage)
        self.point_list.itemChanged.connect(self.stage)
        self.multi.toggled.connect(self.update_picker)
        self.update_picker()

    def update_picker(self, *_):
        multiple = self.multi.isChecked() or len(self.session.existing_points) > 1
        self.pick.setVisible(not multiple)
        self.point_list.setVisible(multiple)
        if multiple and not self.session.existing and not self.checked_anchors():
            with QtCore.QSignalBlocker(self.point_list):
                self.point_list.item(self.pick.currentIndex()).setCheckState(QtCore.Qt.Checked)
        self.stage()

    def checked_anchors(self):
        return tuple(item.data(QtCore.Qt.UserRole) for row in range(self.point_list.count())
                     if (item := self.point_list.item(row)).checkState() == QtCore.Qt.Checked)

    def _note(self, layout, text):
        label = QtWidgets.QLabel(text, self)
        label.setTextFormat(QtCore.Qt.PlainText)
        label.setWordWrap(True)
        layout.addWidget(label)
        return label

    def stage(self, *_):
        self.clear_marker()
        self.candidate = None
        self.save.setEnabled(False)
        try:
            if not self.intact():
                raise ValueError('The assembly changed. Open the external component command again.')
            multiple = self.multi.isChecked() or len(self.session.existing_points) > 1
            anchors = self.checked_anchors() if multiple else (self.pick.currentData(),)
            candidate = self.session.stage_many(anchors)
            world = [self.points[anchor][1] for anchor in anchors]
            has_planes = any(isinstance(item, cad.Plane) for item in world)
            has_axes = any(isinstance(item, cad.Axis) for item in world)
            curve_items = tuple(item for item in world if isinstance(item,cad.Edge))
            lines = tuple(item for item in curve_items if item.geom_type == cad.GeomType.LINE)
            arcs = tuple(item for item in curve_items if item.geom_type == cad.GeomType.CIRCLE)
            if candidate is None:
                message = ('The assembly context references are already up to date.' if has_planes or has_axes or curve_items else
                           'The assembly context points are already up to date.' if multiple else
                           'The assembly context point is already up to date.')
                self.details.setText(self.tr(message))
                return
            self.showing_marker = True
            spots = [item for item in world if not isinstance(item, (cad.Plane, cad.Axis, cad.Edge))]
            if spots:
                self.plotter.add_mesh(pv.PolyData(np.asarray(spots, dtype=float)), name=self.marker,
                                      color='#ffcc55', point_size=15, render_points_as_spheres=True,
                                      reset_camera=False, pickable=False, render=False)
            extent = min(50., max(2., self.session.parent.latest_solid.bounding_box().diagonal * .08))
            if has_planes:
                planes = [item for item in world if isinstance(item, cad.Plane)]
                corners = [tuple(plane.origin + plane.x_dir * (u * extent) + plane.y_dir * (v * extent))
                           for plane in planes for u, v in ((-1, -1), (1, -1), (1, 1), (-1, 1))]
                polygons = [part for i in range(len(planes)) for part in (4, 4*i, 4*i+1, 4*i+2, 4*i+3)]
                self.plotter.add_mesh(pv.PolyData(np.asarray(corners, dtype=float), np.asarray(polygons)),
                                      name=self.plane_marker, color='#ffcc55', opacity=.4, show_edges=True,
                                      reset_camera=False, pickable=False, render=False)
            if has_axes:
                axes = [item for item in world if isinstance(item, cad.Axis)]
                ends = [tuple(axis.position + axis.direction * (sign * extent))
                        for axis in axes for sign in (-1, 1)]
                segments = [part for i in range(len(axes)) for part in (2, 2 * i, 2 * i + 1)]
                mesh = pv.PolyData(np.asarray(ends, dtype=float), lines=np.asarray(segments))
                self.plotter.add_mesh(mesh, name=self.axis_marker, color='#ffcc55', line_width=4,
                                      reset_camera=False, pickable=False, render=False)
            for group, sample_count, marker in ((lines,2,self.segment_marker),(arcs,49,self.arc_marker)):
                if not group:
                    continue
                ends = [tuple(edge.position_at(i/(sample_count-1))) for edge in group for i in range(sample_count)]
                indices = [part for i in range(len(group))
                           for part in (sample_count,*range(i*sample_count,(i+1)*sample_count))]
                mesh = pv.PolyData(np.asarray(ends,dtype=float),lines=np.asarray(indices))
                self.plotter.add_mesh(mesh,name=marker,color='#ffcc55',line_width=4,
                                      reset_camera=False,pickable=False,render=False)
            self.plotter.render()
            factor = LENGTH_UNITS[self.session.units]

            def triplet(xyz):
                return ', '.join(f'{x / factor:.8g}' for x in xyz)

            if has_planes or has_axes or curve_items:
                lines = [self.tr('References in source coordinates ({units}):').format(units=self.session.units)]
                for anchor, kind, value in zip(anchors, candidate.kinds, candidate.local_geometry, strict=True):
                    name = self.points[anchor][0]
                    if kind == 'datum_plane':
                        normal = ', '.join(f'{x:.6g}' for x in value[2])
                        lines.append(self.tr('Plane {name}: origin ({origin}), normal ({normal})').format(
                            name=name, origin=triplet(value[0]), normal=normal))
                    elif kind == 'datum_axis':
                        direction = ', '.join(f'{x:.6g}' for x in value[1])
                        lines.append(self.tr('Axis {name}: origin ({origin}), direction ({direction})').format(
                            name=name, origin=triplet(value[0]), direction=direction))
                    elif kind == 'spatial_sketch':
                        if len(value) == 4:
                            normal = ', '.join(f'{x:.6g}' for x in value[2])
                            lines.append(self.tr('Circle {name}: center ({center}), radius {radius}, normal ({normal})').format(
                                name=name, center=triplet(value[0]), radius=f'{value[3]/factor:.8g}', normal=normal))
                        elif len(value) == 3:
                            lines.append(self.tr('Arc {name}: start ({start}), through ({through}), end ({end})').format(
                                name=name,start=triplet(value[0]),through=triplet(value[1]),end=triplet(value[2])))
                        else:
                            lines.append(self.tr('Segment {name}: start ({start}), end ({end})').format(
                                name=name,start=triplet(value[0]),end=triplet(value[1])))
                    else:
                        lines.append(f'{name}: {triplet(value)}')
                self.details.setText("\n".join(lines))
            elif multiple:
                lines = [self.tr('Points in source coordinates ({units}):').format(units=self.session.units)]
                lines.extend(f'{self.points[anchor][0]}: {triplet(value)}' for anchor, value in
                             zip(anchors, candidate.local_points, strict=True))
                self.details.setText("\n".join(lines))
            else:
                self.details.setText(self.tr('Point in source coordinates: {point} {units}').format(
                    point=triplet(candidate.local_point), units=self.session.units))
            self.candidate = candidate
            self.save.setEnabled(True)
        except (OSError, RuntimeError, ValueError) as exc:
            self.clear_marker()
            self.details.setText(self.tr(str(exc)))

    def clear_marker(self):
        if self.showing_marker:
            self.showing_marker = False
            self.plotter.remove_actor(self.marker, render=False)
            self.plotter.remove_actor(self.plane_marker, render=False)
            self.plotter.remove_actor(self.axis_marker, render=False)
            self.plotter.remove_actor(self.segment_marker, render=False)
            self.plotter.remove_actor(self.arc_marker, render=False)
            self.plotter.render()


def review_assembly_context(owner, saved, context, prior, *, refresh):
    from UI.main.external_component_commands import (
        _current_path, _linked_source_allowed, _pick_source, _review_context_matches, _translate, _unchanged,
    )

    if not _linked_source_allowed(owner):
        return False

    tr = _translate(owner)
    parent = context.graph
    manager = owner.action_manager
    points = eligible_assembly_references(parent, saved.id)
    if not points:
        raise ValueError('Create a supported construction datum or sketch curve before inserting the component.')
    picked = _pick_source(owner, 'Choose the Exact Pinned Source for Assembly Context')
    if not picked:
        return False
    if not _unchanged(owner, context, prior):
        raise ValueError('The assembly changed. Open the external component command again.')
    session = begin_context(parent, saved.id, picked, _current_path(owner), refresh=refresh)
    _require_source_closed(owner, session.path)
    if session.existing is not None:
        anchors = [step.parameters['anchor'] for step in session.existing_points]
        if any(anchor not in points for anchor in anchors):
            raise ValueError('The original assembly reference is missing or unsupported.')
        points = {anchor: points[anchor] for anchor in anchors}
    dialog = AssemblyPointContextDialog(owner, session, points, tr,
                                        intact=lambda: _review_context_matches(owner, manager, context, prior))
    try:
        if run_viewport_tool(owner, dialog) != QtWidgets.QDialog.Accepted or dialog.candidate is None:
            return False
        candidate = dialog.candidate
    finally:
        dialog.clear_marker()
        dialog.deleteLater()
    if not _unchanged(owner, context, prior):
        raise ValueError('The assembly changed. Open the external component command again.')
    _require_source_closed(owner, session.path)
    save_reviewed_source(session, candidate)
    try:
        manager.install_parametric_graph(candidate.graph, preserve_camera=True)
        if manager.parametric_graph is not candidate.graph or manager.current_part is not candidate.graph.latest_solid:
            raise RuntimeError('The assembly did not install the staged revision.')
    except Exception:
        owner.report_status(tr('The source was saved, but the assembly update did not finish. '
                               'Review the assembly and use Update from File if it still shows the old revision.'))
        return False
    message = ('Saved the assembly context references and updated the pinned source revision.'
               if {'datum_plane', 'datum_axis', 'spatial_sketch'}.intersection(candidate.kinds) else
               'Saved the assembly context points and updated the pinned source revision.'
               if len(candidate.point_ids) > 1 else
               'Saved the assembly context point and updated the pinned source revision.')
    owner.report_status(tr(message))
    return True
