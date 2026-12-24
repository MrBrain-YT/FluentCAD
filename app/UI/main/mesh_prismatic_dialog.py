"""Reviewed native conversion of supported mesh shapes, keeping the source."""

from uuid import uuid4

from PySide6 import QtCore, QtWidgets

from UI.main.model_change_review import review_hosted_model_change
from UI.model.ModelConverter import b123d_to_pro_mesh
from UI.model.document_mesh_axial import MeshFitDeviationError, fit_axial_mesh
from UI.model.document_mesh_faceted import MAX_FACETED_TRIANGLES
from UI.model.document_mesh_cone import fit_conical_mesh
from UI.model.document_mesh_reconstruction import AutomaticMeshFit,fit_automatic_mesh
from UI.model.document_mesh_prism_fit import fit_prism_mesh
from UI.model.document_mesh_polygonal_prism import fit_polygonal_prism
from UI.model.document_mesh_planar_regions import fit_planar_regions
from UI.model.document_mesh_orthogonal_fit import fit_orthogonal_regions
from UI.model.document_mesh_grouped_fit import fit_grouped_planar_regions
from UI.model.document_mesh_group_plane_fit import fit_group_planes
from UI.model.document_mesh_planar_large import MAX_PLANAR_TRIANGLES
from UI.model.document_mesh_sphere import fit_spherical_mesh
from UI.model.document_mesh_torus import fit_toroidal_mesh
from UI.model.document_units import LENGTH_UNITS
from UI.model.project_insert import append_frozen_solids


class MeshPrismaticOptions(QtWidgets.QDialog):
    def __init__(self, parent, source, units, translate):
        super().__init__(parent)
        self.setObjectName('meshPrismaticOptions')
        self.setProperty('anchorUnderCube', True)
        self.setWindowTitle(translate('Convert Mesh: Prismatic'))
        self.factor = LENGTH_UNITS[units]
        layout = QtWidgets.QFormLayout(self)
        name = QtWidgets.QLabel(source.name, self)
        name.setTextFormat(QtCore.Qt.PlainText)
        name.setWordWrap(True)
        layout.addRow(translate('Mesh body'), name)
        self.mode = QtWidgets.QComboBox(self)
        self.mode.setObjectName('meshPrismaticShape')
        self.mode.addItem(translate('Axial solid or tube'), 'axial')
        self.mode.addItem(translate('Straight prism with optional round bores'), 'prism')
        self.mode.addItem(translate('Closed sphere'), 'sphere')
        self.mode.addItem(translate('Cone with an apex'), 'cone')
        self.mode.addItem(translate('Closed ring torus'), 'torus')
        self.mode.addItem(translate('Concave polygonal prism'), 'polygonal')
        self.mode.addItem(translate('Planar regions (polyhedral solid)'), 'planar_regions')
        self.mode.addItem(translate('Orthogonal regions (fit within tolerance)'), 'orthogonal_regions')
        self.mode.addItem(translate('Planar regions by mesh face groups'), 'grouped_planar_regions')
        self.mode.addItem(translate('Fit planar face groups within tolerance'), 'fit_group_planes')
        self.mode.addItem(translate('Automatic (verified fit)'), 'automatic')
        layout.addRow(translate('Analytic shape'), self.mode)
        info = QtWidgets.QLabel(self)
        info.setTextFormat(QtCore.Qt.PlainText)
        info.setWordWrap(True)
        layout.addRow(info)
        helps = (
            'Use flat end caps and 2–12 matching circular stations. Cylindrical and tapered sections may be mixed.',
            'Use a convex straight outline and up to eight parallel round bores through both ends.',
            'Use one watertight spherical mesh. If any triangle exceeds the reviewed tolerance, no solid is created.',
            'Use a closed cone with one flat circular base and one centered point. Use Axial for a truncated cone.',
            'Use a closed torus sampled on a regular grid in both circular directions. Twisted grids are not supported.',
            'Use matching polygonal profiles on both ends. Concavities and up to eight straight through-openings are supported.',
            'Merge coplanar triangles into native faces, keeping creases and holes. Curved surfaces are not inferred.',
            'Fit near-orthogonal planar supports with at most two degrees of normal deviation. Review the maximum vertex displacement before creating a solid.',
            'Preserve authored mesh face-group boundaries as native face boundaries. Physical creases and disconnected regions remain separate.',
            'Fit each connected source group to one near-planar surface, with arbitrary stable crease angles and a verified displacement limit.',
            'Try supported analytic shapes and review the first verified fit. Does not convert to a faceted solid.',
        )
        if source.geometry.triangle_count > MAX_FACETED_TRIANGLES:
            for index in range(self.mode.count()):
                self.mode.model().item(index).setEnabled(self.mode.itemData(index) in ('planar_regions','orthogonal_regions','grouped_planar_regions','fit_group_planes'))
            self.mode.setCurrentIndex(self.mode.findData('planar_regions'))
        if not source.face_groups:
            for key in ('grouped_planar_regions','fit_group_planes'):
                self.mode.model().item(self.mode.findData(key)).setEnabled(False)
        self.mode.currentIndexChanged.connect(lambda value: info.setText(translate(helps[value])))
        info.setText(translate(helps[self.mode.currentIndex()]))
        self.limit = QtWidgets.QDoubleSpinBox(self)
        self.limit.setObjectName('meshPrismaticTolerance')
        self.limit.setDecimals(10)
        self.limit.setRange(1.e-6 / self.factor, 1.e6 / self.factor)
        self.limit.setValue(.1 / self.factor)
        self.limit.setSuffix(' ' + units)
        layout.addRow(translate('Maximum surface deviation'), self.limit)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addRow(buttons)

    def options(self):
        return self.mode.currentData(), min(1.e6, max(1.e-6, self.limit.value() * self.factor))


def _review_details(candidate, mode, text, units):
    divisor = LENGTH_UNITS[units]
    if mode == 'axial':
        caption = text('Axial stations')
        rows = []
        for station in candidate.stations:
            values = dict(z=station.axial_mm / divisor, outer=2. * station.outer_mm / divisor, unit=units)
            if station.inner_mm is None:
                line = text('Z {z:.6g}: outer Ø{outer:.6g} {unit}')
            else:
                values['inner'] = 2. * station.inner_mm / divisor
                line = text('Z {z:.6g}: outer Ø{outer:.6g}, bore Ø{inner:.6g} {unit}')
            rows.append(line.format(**values))
    elif mode == 'sphere':
        caption = text('Spherical fit')
        x, y, z = (value / divisor for value in candidate.center)
        rows = [text('Center: X {x:.6g}, Y {y:.6g}, Z {z:.6g} {unit}').format(x=x, y=y, z=z, unit=units),
                text('Diameter: {value:.6g} {unit}').format(value=2. * candidate.radius / divisor, unit=units)]
    elif mode == 'cone':
        caption = text('Conical fit')
        x, y, z = (value / divisor for value in candidate.apex)
        rows = [text('Apex: X {x:.6g}, Y {y:.6g}, Z {z:.6g} {unit}').format(x=x, y=y, z=z, unit=units),
                text('Base diameter: {value:.6g} {unit}').format(value=2. * candidate.radius / divisor, unit=units),
                text('Height: {value:.6g} {unit}').format(value=candidate.height / divisor, unit=units),
                text('Verified rings: {count}').format(count=candidate.rings)]
    elif mode == 'torus':
        caption = text('Toroidal fit')
        x, y, z = (value / divisor for value in candidate.center)
        rows = [text('Center: X {x:.6g}, Y {y:.6g}, Z {z:.6g} {unit}').format(x=x, y=y, z=z, unit=units),
                text('Major radius: {value:.6g} {unit}').format(value=candidate.major_radius / divisor, unit=units),
                text('Tube radius: {value:.6g} {unit}').format(value=candidate.minor_radius / divisor, unit=units),
                text('Verified periodic grid: {major} × {minor}').format(major=candidate.major_stations,
                                                                         minor=candidate.minor_stations)]
    elif mode == 'polygonal':
        caption = text('Polygonal prism cross-section')
        rows = [text('{count} straight sides · {height:.6g} {unit} high').format(
            count=candidate.outer_sides, height=candidate.height / divisor, unit=units)]
        rows.extend(text('Opening {index}: {sides} straight sides').format(index=i, sides=sides)
                    for i, sides in enumerate(candidate.openings, 1))
    elif mode in ('planar_regions','orthogonal_regions','grouped_planar_regions','fit_group_planes'):
        caption = text('Verified planar regions')
        rows = [text('{triangles} source triangles → {faces} planar faces').format(
            triangles=candidate.source_triangles, faces=candidate.planar_faces),
            text('Removed internal seams: {count}').format(count=candidate.removed_seams),
            text('Openings in planar faces: {count}').format(count=candidate.openings)]
        if mode in ('grouped_planar_regions','fit_group_planes'):
            rows.extend(text('Group {group}: {faces} native faces · {triangles} triangles · {area:.6g} {unit}²').format(
                group=group+1,faces=faces,triangles=triangles,area=area/divisor**2,unit=units)
                for group,faces,triangles,area in candidate.group_summary())
        if mode in ('orthogonal_regions','fit_group_planes'):
            rows.extend((text('Maximum source vertex movement: {value:.6g} {unit}').format(
                value=candidate.vertex_displacement/divisor, unit=units),
                text('Maximum source normal deviation: {value:.6g}°').format(value=candidate.normal_deviation_deg)))
        if mode=='fit_group_planes':
            rows.extend(text('Group {group} area: {before:.6g} → {after:.6g} {unit}²').format(
                group=group+1,before=before/divisor**2,after=after/divisor**2,unit=units)
                for group,before,after in candidate.area_comparison())
    else:
        caption = text('Prism cross-section')
        rows = [text('{count} straight sides · {height:.6g} {unit} high').format(
            count=candidate.sides, height=candidate.height / divisor, unit=units)]
        rows.extend(text('Bore {index}: Ø{diameter:.6g} {unit}').format(
            index=i, diameter=bore.diameter / divisor, unit=units) for i, bore in enumerate(candidate.bores, 1))
    rows.extend((text('Source mesh volume: {value:.6g} {unit}³').format(
                    value=candidate.mesh_volume / divisor**3, unit=units),
                 text('Fitted solid volume: {value:.6g} {unit}³').format(
                    value=candidate.solid_volume / divisor**3, unit=units)))
    return caption, rows


def convert_prismatic_mesh(commands):
    owner = commands.owner
    manager = owner.action_manager
    text = commands.text
    if getattr(manager, 'active_component_occurrence', None) is not None:
        owner.report_status(text('Activate the root component before converting a mesh.'))
        return False
    document_tabs = getattr(owner, 'documents', None)
    document = getattr(document_tabs, 'current', None)
    title = 'Convert Mesh: Prismatic'
    selection = commands.choose(title)
    if selection is None:
        return False
    scene, before, source = selection
    try:
        _, world_source = commands.world_edit_source(scene, source)
    except (ValueError, RuntimeError) as exc:
        owner.report_status(text(str(exc)))
        return False
    pose_witness = scene.presentation(source.identity)
    if not 4 <= source.geometry.triangle_count <= MAX_PLANAR_TRIANGLES:
        owner.report_status(text('Planar-region reconstruction supports up to 20,000 triangles.'))
        return False
    graph, part, units, plotter = manager.parametric_graph, manager.current_part, manager.document_units, owner.plotter
    revision = graph.to_data() if graph is not None else None
    divisor = LENGTH_UNITS[units]

    def current():
        return (getattr(owner, 'mesh_scene', None) is scene and scene.meshes is before
                and scene.presentation(source.identity) == pose_witness
                and owner.action_manager is manager and owner.plotter is plotter
                and manager.parametric_graph is graph and manager.current_part is part
                and (graph is None or graph.to_data() == revision)
                and getattr(owner, 'documents', None) is document_tabs
                and getattr(document_tabs, 'current', None) is document
                and getattr(manager, 'active_component_occurrence', None) is None
                and manager.document_units == units and owner._direct_model_allowed())

    def require_current():
        if not current():
            raise ValueError('The source mesh or document changed.')

    preview = None
    preview_name = f'mesh-prismatic-preview-{uuid4().hex}'
    try:
        require_current()
        panel = MeshPrismaticOptions(owner.window, world_source, units, text)
        try:
            if owner.exec_viewport_tool(panel) != QtWidgets.QDialog.Accepted:
                return False
            mode, limit = panel.options()
        finally:
            panel.deleteLater()
        require_current()
        if mode not in ('planar_regions','orthogonal_regions','grouped_planar_regions','fit_group_planes') and source.geometry.triangle_count>MAX_FACETED_TRIANGLES:
            raise ValueError('Choose planar regions for meshes with more than 1200 triangles.')
        fit = {'axial': fit_axial_mesh, 'prism': fit_prism_mesh,
               'sphere': fit_spherical_mesh, 'cone': fit_conical_mesh, 'torus': fit_toroidal_mesh,
               'polygonal': fit_polygonal_prism, 'planar_regions': fit_planar_regions, 'orthogonal_regions': fit_orthogonal_regions,
               'grouped_planar_regions':fit_grouped_planar_regions,'fit_group_planes':fit_group_planes,
               'automatic':fit_automatic_mesh}[mode]
        def calculate(cancelled):
            try:
                return fit(world_source, limit, cancelled=cancelled)
            except MeshFitDeviationError as error:
                # The worker bridge only returns text for unhandled errors.
                # Retain this typed result for localized document-unit display.
                return error

        candidate = commands.run_mesh_task(title, 'Verifying analytic mesh conversion…', calculate)
        if candidate is None:
            return False
        require_current()
        if isinstance(candidate, MeshFitDeviationError):
            owner.report_status(text('Deviation bound {bound:.6g} {unit} exceeds tolerance {limit:.6g} {unit}.').format(
                bound=candidate.bound / divisor, limit=candidate.limit / divisor, unit=units))
            return False
        automatic=isinstance(candidate,AutomaticMeshFit)
        if automatic:
            mode,candidate=candidate.mode,candidate.fit
        summary = text('Verified surface deviation bound: {value:.6g} {unit}.').format(
            value=candidate.surface_bound / divisor, unit=units)
        details = _review_details(candidate, mode, text, units)
        if automatic:
            shape={'axial':'Axial solid or tube','prism':'Straight prism with optional round bores',
                   'sphere':'Closed sphere','cone':'Cone with an apex','torus':'Closed ring torus',
                   'polygonal':'Concave polygonal prism','planar_regions':'Planar regions (polyhedral solid)'}[mode]
            summary=text('Automatic fit: {shape}.').format(shape=text(shape))+' '+summary
        geometry = b123d_to_pro_mesh(candidate.solid, .04, .15)
        preview = plotter.add_mesh(geometry, name=preview_name, color='#53c5c7', opacity=.62,
                                   pickable=False, reset_camera=False, render=False)
        preview.UseBoundsOff()
        plotter.render()
        if review_hosted_model_change(owner, identity='meshPrismaticReview', title=title, prompt=summary,
                                      explanation='The original mesh is kept.', details=details,
                                      action='Create solid', project_review=True) is not True:
            return False
        require_current()
        append_frozen_solids(manager, candidate.solid, text('Prismatic mesh fit: {name}').format(name=source.name)[:128])
    except (ValueError, RuntimeError) as error:
        owner.report_status(text(str(error)))
        return False
    finally:
        if preview is not None or preview_name in plotter.renderer.actors:
            plotter.remove_actor(preview if preview is not None else preview_name, reset_camera=False, render=False)
            plotter.render()
    owner.report_status(summary)
    return True
