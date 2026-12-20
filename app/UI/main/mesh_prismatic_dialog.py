"""Reviewed native conversion of supported mesh shapes, keeping the source."""

from uuid import uuid4

from PySide6 import QtCore, QtWidgets

from UI.main.model_change_review import review_hosted_model_change
from UI.model.ModelConverter import b123d_to_pro_mesh
from UI.model.document_mesh_axial import MeshFitDeviationError, fit_axial_mesh
from UI.model.document_mesh_faceted import MAX_FACETED_TRIANGLES
from UI.model.document_mesh_prism_fit import fit_prism_mesh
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
        layout.addRow(translate('Analytic shape'), self.mode)
        info = QtWidgets.QLabel(self)
        info.setTextFormat(QtCore.Qt.PlainText)
        info.setWordWrap(True)
        layout.addRow(info)
        helps = (
            'Use flat end caps and 2–12 matching circular stations. Cylindrical and tapered sections may be mixed.',
            'Use a convex straight outline and up to eight parallel round bores through both ends.',
        )
        self.mode.currentIndexChanged.connect(lambda value: info.setText(translate(helps[value])))
        info.setText(translate(helps[0]))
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
    if not 4 <= source.geometry.triangle_count <= MAX_FACETED_TRIANGLES:
        owner.report_status(text('Faceted conversion supports 4–1200 triangles.'))
        return False
    graph, part, units, plotter = manager.parametric_graph, manager.current_part, manager.document_units, owner.plotter
    revision = graph.to_data() if graph is not None else None
    divisor = LENGTH_UNITS[units]

    def current():
        return (getattr(owner, 'mesh_scene', None) is scene and scene.meshes is before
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
        panel = MeshPrismaticOptions(owner.window, source, units, text)
        try:
            if owner.exec_viewport_tool(panel) != QtWidgets.QDialog.Accepted:
                return False
            mode, limit = panel.options()
        finally:
            panel.deleteLater()
        require_current()
        fit = fit_axial_mesh if mode == 'axial' else fit_prism_mesh
        def calculate(cancelled):
            try:
                return fit(source, limit, cancelled=cancelled)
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
        summary = text('Verified surface deviation bound: {value:.6g} {unit}.').format(
            value=candidate.surface_bound / divisor, unit=units)
        details = _review_details(candidate, mode, text, units)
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
