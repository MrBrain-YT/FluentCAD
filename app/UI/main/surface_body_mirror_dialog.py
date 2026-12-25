"""Hosted repeatable New Body mirror for exact surfaces."""

from dataclasses import replace
from types import SimpleNamespace

from build123d import GeomType
from PySide6 import QtCore, QtWidgets

from UI.model.ModelConverter import b123d_to_pro_mesh
from UI.model.document_units import LENGTH_UNITS
from UI.model.feature_graph import Feature
from UI.model.geometry_references import make_reference
from UI.model.surface_body import SurfaceBody
from UI.model.surface_body_mirror import SURFACE_MIRROR_KIND
from UI.model.surface_construction_axis import SURFACE_PLANE, planar_surface_selection
from UI.model.split_body_planes import root_surface_plane_allowed


def open_surface_body_mirror(owner, *, surface_id=None, edit_id=None):
    if not owner._direct_model_allowed():
        return False
    manager = owner.action_manager
    graph = manager.parametric_graph
    if graph is None:
        return False
    editing = graph.feature_step(edit_id) if edit_id is not None else None
    if edit_id is not None:
        if editing is None or editing.kind != SURFACE_MIRROR_KIND or editing.suppressed:
            return False
        surface_id = editing.input_id
    if not isinstance(graph.results.get(surface_id), SurfaceBody):
        return False
    prefix = graph.before(editing.id) if editing else graph
    current = owner._model_edit_baseline(manager, graph)
    tr = getattr(getattr(owner, 'shell_language', None), 'text', str)
    unit = manager.document_units
    scale = LENGTH_UNITS[unit]
    plotter = owner.plotter
    dialog = QtWidgets.QDialog(owner.window)
    dialog.setObjectName('surfaceBodyMirrorTool')
    dialog.setWindowTitle(tr('Mirror Surface Body…'))
    form = QtWidgets.QFormLayout(dialog)
    label = QtWidgets.QLabel(graph.feature_name(surface_id))
    label.setTextFormat(QtCore.Qt.PlainText)
    form.addRow(tr('Surface'), label)
    supports = QtWidgets.QComboBox()
    supports.setObjectName('surfaceMirrorSupport')
    for plane in ('XY', 'XZ', 'YZ'):
        supports.addItem(plane, {'kind': 'world', 'plane': plane})
    for step in prefix.features:
        if step.kind == 'datum_plane' and step.id in prefix.results:
            supports.addItem(f'{step.name} · {step.id[:6]}', {'kind': 'plane', 'feature_id': step.id})
    shape = prefix.latest_solid
    if shape is not None and (editing is None or prefix.latest_solid_id == graph.latest_solid_id):
        indices = getattr(manager, 'selected_face_ids', ()) or (getattr(manager, 'selected_face_id', -1),)
        for index in dict.fromkeys(int(i) for i in indices):
            if not 0 <= index < len(shape.faces()) or shape.faces()[index].geom_type != GeomType.PLANE:
                continue
            try:
                ref = make_reference(prefix.latest_solid_id, shape, 'face', index,
                                     prefix.body_names.get(prefix.latest_solid_id), body_frame=True)
            except ValueError:
                continue
            if ref.get('version') == 3 and ref.get('body_frame') is True:
                ref['track_survivors'] = False
                supports.addItem(tr('Selected planar face {index}').format(index=index + 1),
                                 {'kind': 'face', 'reference': ref})
    witnesses = {}
    saved = editing.parameters['support'] if editing else None
    for display in manager.visible_independent_surface_sources():
        native = prefix.results.get(display.identity)
        if (display.identity == surface_id or not isinstance(native, SurfaceBody)
                or native.face.geom_type != GeomType.PLANE
                or not all(root_surface_plane_allowed(prefix.features, identity)
                           for identity in (surface_id, display.identity))):
            continue
        witness = SimpleNamespace(identity=display.identity, native=native)
        ref = planar_surface_selection(witness)
        witnesses[display.identity] = display
        supports.addItem(tr('Mirror across surface plane: {name}').format(name=prefix.feature_name(display.identity)), ref)
    if editing is not None:
        previous = supports.findData(saved)
        if previous < 0:
            supports.addItem(tr('Saved mirror plane'), saved)
            previous = supports.count() - 1
        supports.setCurrentIndex(previous)
    form.addRow(tr('Mirror Plane'), supports)
    offset = QtWidgets.QDoubleSpinBox()
    offset.setObjectName('surfaceMirrorOffset')
    offset.setDecimals(6)
    offset.setSuffix(f' {unit}')
    offset.setRange(-1.e6 / scale, 1.e6 / scale)
    offset.setValue(editing.parameters['offset'] / scale if editing is not None else 0.)
    form.addRow(tr('Offset'), offset)
    note = QtWidgets.QLabel()
    note.setWordWrap(True)
    note.setTextFormat(QtCore.Qt.PlainText)
    form.addRow(note)
    buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
    okay = buttons.button(QtWidgets.QDialogButtonBox.Ok)
    form.addRow(buttons)
    candidate = None
    key = 'surface-body-mirror-preview'

    def validate_selection():
        selection = supports.currentData()
        if selection.get('kind') == SURFACE_PLANE and selection != saved:
            identity = selection['reference']['feature_id']
            witness = witnesses.get(identity)
            if witness is None or not any(witness.corresponds(display)
                                          for display in manager.visible_independent_surface_sources()):
                raise ValueError('The selected support surface changed or is hidden. Select it again.')
        return selection

    def preview(*_):
        nonlocal candidate
        plotter.remove_actor(key, render=False)
        okay.setEnabled(False)
        candidate = None
        try:
            if not current() or unit != manager.document_units:
                raise ValueError('The model changed while editing the surface.')
            args = {'support': validate_selection(), 'offset': offset.value() * scale}
            step = (Feature.create(tr('Mirror Surface Body'), SURFACE_MIRROR_KIND, args, surface_id)
                    if editing is None else replace(editing, parameters=args))
            draft = graph.inserting(len(graph.features), [step]) if editing is None else graph.replacing(step)
            mirrored = draft.results.get(step.id)
            if not isinstance(mirrored, SurfaceBody) or set(draft.blocked) - set(graph.blocked):
                raise ValueError(draft.blocked.get(step.id, 'A dependent feature would be unavailable.'))
            preview_actor = plotter.add_mesh(b123d_to_pro_mesh(mirrored.face), name=key, color='#f4a62a',
                                             opacity=.7, pickable=False, reset_camera=False, render=False)
            preview_actor.UseBoundsOff()
            candidate = draft
            okay.setEnabled(True)
            note.setText(tr('The original surface is kept. The mirror stays linked.'))
        except (ValueError, RuntimeError) as error:
            note.setText(tr(str(error)))
        plotter.render()

    supports.currentIndexChanged.connect(preview)
    offset.valueChanged.connect(preview)
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    try:
        preview()
        if owner.exec_viewport_tool(dialog) != QtWidgets.QDialog.Accepted or candidate is None:
            return False
        if not current() or unit != manager.document_units:
            owner.report_status(tr('The model changed while editing the surface.'))
            return False
        try:
            validate_selection()
        except ValueError as error:
            owner.report_status(tr(str(error)))
            return False
        if candidate.to_data() == graph.to_data():
            return False
        if manager.install_parametric_graph(candidate, allow_empty=True, preserve_camera=True) is False:
            return False
    finally:
        plotter.remove_actor(key, render=True)
        dialog.deleteLater()
    owner.report_status(tr('Mirrored surface updated. The original was kept.'))
    return True
