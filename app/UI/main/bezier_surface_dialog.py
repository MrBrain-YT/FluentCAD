"""Hosted authoring for a bounded native Bézier face and interior rail patch."""
from dataclasses import replace

from PySide6 import QtCore, QtWidgets

from UI.main.panel_inputs import run_viewport_tool
from UI.main.point_patch_dialog import RailPatchDialog
from UI.model.ModelConverter import b123d_to_pro_mesh
from UI.model.bezier_surface import BEZIER_SURFACE_KIND, DEFAULT_BEZIER
from UI.model.component_graph import COMPONENT_CONTEXT_UNSUPPORTED
from UI.model.document_units import LENGTH_UNITS
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.rail_patch import RAIL_PATCH_KIND, RAIL_SIDES, rail_arguments
from UI.model.multi_rail_patch import MULTI_RAILS,RAIL_POINTS,NATIVE_RAILS,multi_rail_arguments,rail_point_arguments
from UI.model.surface_body import rectangular_surface_edges


def _translate(owner):
    return getattr(getattr(owner, 'shell_language', None), 'text', lambda text: text)


def _allowed(owner):
    if not owner._direct_model_allowed():
        return False
    if getattr(owner.action_manager, 'active_component_occurrence', None):
        owner.report_status(_translate(owner)(COMPONENT_CONTEXT_UNSUPPORTED))
        return False
    return True


def _preview(owner, name, face):
    plotter = owner.plotter
    plotter.remove_actor(name, render=False)
    if face is not None:
        plotter.add_mesh(b123d_to_pro_mesh(face), name=name, color='#efb281', opacity=.72,
                         pickable=False, reset_camera=False, render=False)
    plotter.render()


def open_bezier_surface(owner, *, edit_id=None):
    if not _allowed(owner):
        return False
    manager = owner.action_manager
    original, part = manager.parametric_graph, manager.current_part
    if original is None and part is not None or original is not None and original.latest_solid is not part:
        return False
    graph = original if original is not None else FeatureGraph()
    saved = next((step for step in graph.features if step.id == edit_id and step.kind == BEZIER_SURFACE_KIND), None)
    if edit_id is not None and (saved is None or saved.id not in graph.results):
        return False
    initial = saved.parameters if saved is not None else DEFAULT_BEZIER
    tr = _translate(owner)
    unit = manager.document_units
    scale = LENGTH_UNITS[unit]
    dialog = QtWidgets.QDialog(owner.window)
    dialog.setWindowTitle(tr('Bézier Surface'))
    form = QtWidgets.QFormLayout(dialog)
    note = QtWidgets.QLabel(tr('Sixteen heights on a rectangular XY grid. Rows run along V; columns run along U.'))
    note.setWordWrap(True)
    form.addRow(note)
    limits = []
    for name, mm, lo, hi in zip(('X', 'Y', 'Z', 'U span', 'V span'), (*initial['origin'], *initial['span']),
                                 (-1.e6, -1.e6, -1.e6, .01, .01), (1.e6, 1.e6, 1.e6, 1.e4, 1.e4)):
        entry = QtWidgets.QDoubleSpinBox()
        entry.setDecimals(8)
        entry.setRange(lo / scale, hi / scale)
        entry.setValue(mm / scale)
        entry.setSuffix(' ' + unit)
        form.addRow(tr(name), entry)
        limits.append(entry)
    grid = QtWidgets.QGridLayout()
    heights = []
    for idx, value in enumerate(initial['heights']):
        j, i = divmod(idx, 4)
        entry = QtWidgets.QDoubleSpinBox()
        entry.setDecimals(7)
        entry.setRange(-1.e4 / scale, 1.e4 / scale)
        entry.setValue(value / scale)
        entry.setAccessibleName(f'V{j + 1} U{i + 1} ({unit})')
        grid.addWidget(entry, j, i)
        heights.append(entry)
    form.addRow(tr('Pole heights') + ' (' + unit + ')', grid)
    message = QtWidgets.QLabel()
    message.setWordWrap(True)
    message.setTextFormat(QtCore.Qt.PlainText)
    form.addRow(message)
    result = None
    preview_name = 'bezier-authoring-preview'

    def intact():
        return manager.parametric_graph is original and manager.current_part is part

    def rebuild(*, show):
        nonlocal result
        result = None
        _preview(owner, preview_name, None)
        try:
            if not intact():
                raise ValueError('The model changed while editing the surface.')
            vals = [field.value() * scale for field in limits]
            args = {'origin': vals[:3], 'span': vals[3:],
                    'heights': [field.value() * scale for field in heights]}
            if saved is None:
                step = Feature.create(tr('Bézier Surface'), BEZIER_SURFACE_KIND, args)
                updated = graph.inserting(len(graph.features), [step])
            else:
                step = replace(saved, parameters=args)
                updated = graph.replacing(step)
            if step.id not in updated.results or updated.latest_solid is not part:
                raise ValueError('The Bézier face could not be created without changing the solid.')
            if show:
                _preview(owner, preview_name, updated.results[step.id].face)
            result = updated
            message.clear()
        except (ValueError, RuntimeError) as exc:
            message.setText(tr(str(exc)))
        return result is not None

    def accept():
        if rebuild(show=False):
            dialog.accept()

    buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
    buttons.accepted.connect(accept)
    buttons.rejected.connect(dialog.reject)
    button = buttons.addButton(tr('Preview'), QtWidgets.QDialogButtonBox.ActionRole)
    button.clicked.connect(lambda: rebuild(show=True))
    for field in (*limits, *heights):
        field.valueChanged.connect(lambda: _preview(owner, preview_name, None))
    form.addRow(buttons)
    try:
        if (run_viewport_tool(owner, dialog) != QtWidgets.QDialog.Accepted or result is None
                or not intact() or graph.to_data() == result.to_data()):
            return False
        manager.install_parametric_graph(result, allow_empty=True, preserve_camera=True,
                                         initial_undo=graph if original is None else None)
        return True
    finally:
        _preview(owner, preview_name, None)
        dialog.deleteLater()


def open_rail_patch(owner, *, surface_id=None, edit_id=None):
    from UI.model.triangular_patch import TRIANGULAR_PATCH_BOUNDARY
    from UI.model.triangular_patch_rail import (
        TRIANGULAR_RAIL_CONSTRAINT, TRIANGULAR_RAIL_FAMILY, triangular_family_references,
    )

    if not _allowed(owner):
        return False
    manager, tr = owner.action_manager, _translate(owner)
    graph, part = manager.parametric_graph, manager.current_part
    if graph is None or graph.latest_solid is not part:
        return False
    features = graph.features
    saved = next((step for step in features if step.id == edit_id and step.kind == RAIL_PATCH_KIND), None)
    if edit_id is not None and (saved is None or saved.id not in graph.results):
        return False
    try:
        if saved is not None:
            surface_id = saved.input_id
        source = next((step for step in features if step.id == surface_id),None)
        triangular = (source is not None and source.kind == 'patch_boundary_surface'
                      and source.parameters.get(TRIANGULAR_PATCH_BOUNDARY) is True)
        if not triangular:
            rectangular_surface_edges(graph.results.get(surface_id))
        elif surface_id not in graph.results:
            raise ValueError('Choose an earlier native triangular Spatial Patch.')
        kinds = (BEZIER_SURFACE_KIND,) if triangular else (BEZIER_SURFACE_KIND,'form_plane')
        options = [(f'{step.name} · {tr(side)}', (step.id, side))
                   for step in features[:features.index(saved) if saved is not None else len(features)]
                   if step.kind in kinds and step.id in graph.results for side in RAIL_SIDES]
        if not options:
            raise ValueError('Create a cubic Bézier surface before choosing an interior rail.')
        point_options=[(step.name,step.id)
                       for step in features[:features.index(saved) if saved is not None else len(features)]
                       if step.kind=='datum_point' and step.id in graph.results]
    except ValueError as exc:
        owner.report_status(tr(str(exc)))
        return False
    preview_name = 'bezier-interior-rail-patch-preview'
    before=graph.to_data()
    document=getattr(getattr(owner,'documents',None),'current',None)

    def intact():
        return (owner.action_manager is manager and manager.parametric_graph is graph
                and manager.current_part is part and graph.to_data()==before
                and getattr(getattr(owner,'documents',None),'current',None) is document
                and manager.active_component_occurrence is None)

    def build_candidate(selection,points):
        if not intact():
            raise ValueError('The model changed while editing the surface.')
        native=any(graph.feature_step(identity).kind=='form_plane' for identity,_ in selection)
        if len(selection)==1 and (triangular or (not points and not native)):
            rail,side=selection[0]
            args={'rail_source':rail,'rail_side':side}
            if triangular:
                args[TRIANGULAR_RAIL_CONSTRAINT] = True
                if points:
                    args[RAIL_POINTS] = list(points)
        else:
            args={MULTI_RAILS:[list(reference) for reference in selection]}
            if points:
                args[RAIL_POINTS]=list(points)
            if triangular:
                args[TRIANGULAR_RAIL_FAMILY]=True
                triangular_family_references(args)
            else:
                if native:
                    args[NATIVE_RAILS]=True
                multi_rail_arguments(args)
            rail_point_arguments(args)
        step = (replace(saved, parameters=args) if saved is not None
                else Feature.create(tr('Patch Triangle to Interior Rail' if triangular else RailPatchDialog.title),
                                    RAIL_PATCH_KIND, args, surface_id))
        candidate = graph.replacing(step) if saved is not None else graph.inserting(len(features), [step])
        if (step.id not in candidate.results or candidate.latest_solid is not part
                or candidate.blocked.keys()-graph.blocked.keys()):
            raise ValueError('The rail patch could not be created without changing the solid or blocking a later feature.')
        return candidate, candidate.results[step.id].face

    selected=None
    if saved is not None:
        params = saved.parameters
        if TRIANGULAR_RAIL_FAMILY in params:
            selected = triangular_family_references(params)
        elif MULTI_RAILS in params:
            selected = multi_rail_arguments(params)
        else:
            excluded = (TRIANGULAR_RAIL_CONSTRAINT,RAIL_POINTS) if triangular else ()
            selected = (rail_arguments({key:value for key,value in params.items() if key not in excluded}),)
    dialog = RailPatchDialog(build_candidate, graph.feature_name(surface_id), options,
                             selected,
                             lambda face, _selected: _preview(owner, preview_name, face),
                             owner.window, translate=tr, point_options=point_options,
                             selected_points=rail_point_arguments(saved.parameters) if saved is not None else (),
                             triangular=triangular)
    try:
        if (run_viewport_tool(owner, dialog) != QtWidgets.QDialog.Accepted or dialog.candidate is None
                or not intact() or dialog.candidate.to_data() == graph.to_data()):
            return False
        manager.install_parametric_graph(dialog.candidate, allow_empty=True, preserve_camera=True)
        return True
    finally:
        _preview(owner, preview_name, None)
        dialog.deleteLater()
