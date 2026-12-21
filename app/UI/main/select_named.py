"""Select actual project objects by name or native world-space dimensions."""
from dataclasses import dataclass
from math import isclose

from PySide6 import QtCore, QtWidgets

from UI.model.document_units import LENGTH_UNITS
from UI.model.mesh_boundary_query import mesh_dimensions
from UI.model.surface_body import SewnSurfaceBody
from UI.model.user_coordinate_system import USER_FRAME
from UI.model.volume_boundary_query import frame_signature
from UI.model.object_visibility import project_object_category


@dataclass(frozen=True)
class SearchObject:
    key: tuple
    name: str
    sizes: tuple | None = None
    surface: object = None
    shape: object = None
    mesh: object = None


def project_search_objects(owner, mode):
    manager = owner.action_manager
    part = manager.current_part
    bodies = tuple(part.solids()) if mode == 'size' and part is not None else ()
    for key, row in owner.model_browser.object_rows.items():
        kind, identity = key
        if not manager.object_visibility.visible(project_object_category(manager, key)):
            continue
        shape = None
        if mode == 'size':
            if kind != 'body' or not 0 <= identity < len(bodies):
                continue
            shape = bodies[identity]
        yield SearchObject(key, row.text(0), _size(shape), shape=shape)

    scene = getattr(owner, 'surface_body_scene', None)
    if (scene is not None and scene.plotter is manager.plotter and scene.timeline_end is None
            and getattr(owner, 'timeline_preview', None) is None):
        graph = manager.parametric_graph
        for source in scene.selection_sources(graph):
            key = 'surface_body', source.identity
            row = owner.model_browser.item_for_object_key(key)
            if row is None:
                continue
            shape = None
            if mode == 'size':
                shape = source.native.shell if isinstance(source.native, SewnSurfaceBody) else source.native.face
            yield SearchObject(key, row.text(0), _size(shape), source, shape)

    mesh_scene = getattr(owner, 'mesh_scene', None)
    if (mesh_scene is not None and mesh_scene.plotter is manager.plotter
            and getattr(owner, 'timeline_preview', None) is None):
        for source in mesh_scene.selection_sources():
            key = 'mesh', source.mesh.identity
            row = owner.model_browser.item_for_object_key(key)
            if row is not None:
                sizes = mesh_dimensions(source) if mode == 'size' else None
                yield SearchObject(key, row.text(0), sizes, mesh=source)


def _size(shape, frame=None):
    if shape is None:
        return None
    local_shape = shape if frame is None else frame.to_local_coords(shape)
    return tuple(float(value) for value in local_shape.bounding_box().size)


@dataclass(frozen=True)
class SearchFrame:
    identity: str
    label: str
    plane: object
    signature: tuple

    def current(self, graph):
        current = graph.results.get(self.identity) if graph is not None else None
        return current is self.plane and frame_signature(current) == self.signature


def _named_frames(graph):
    if graph is None:
        return
    for position, step in enumerate(graph.features, 1):
        if (step.kind == 'datum_plane' and step.parameters.get('method') == USER_FRAME
                and (plane := graph.results.get(step.id)) is not None):
            try:
                signature = frame_signature(plane)
            except ValueError:
                continue
            yield SearchFrame(step.id, f'{position}. {step.name}', plane, signature)


class SizeBounds:
    """Lazy native dimensions in the requested frame; never rotate a display AABB."""
    def __init__(self):
        self._sizes = {}

    def axes(self, item, frame):
        if frame is None:
            return item.sizes
        key = item.key, frame.identity
        if key not in self._sizes:
            self._sizes[key] = (mesh_dimensions(item.mesh, frame.plane) if item.mesh is not None
                                else _size(item.shape, frame.plane))
        return self._sizes[key]


_TYPE_LABELS = {
    'body': 'Bodies', 'mesh': 'Mesh bodies', 'surface_body': 'Surface bodies', 'component': 'Components',
    'sketch': 'Sketches', 'legacy_sketch': 'Sketches', 'origin': 'Origin',
    'datum': 'Construction', 'construction': 'Construction',
}


def _category(item):
    return _TYPE_LABELS.get(item.key[0], 'Other objects')


class SearchScope:
    def __init__(self, owner, mode):
        self.owner = owner
        self.manager = owner.action_manager
        self.graph = getattr(self.manager, 'parametric_graph', None)
        self.part = self.manager.current_part
        self.units = self.manager.document_units
        self.document = getattr(getattr(owner, 'documents', None), 'current', None)
        self.scene = getattr(owner, 'surface_body_scene', None)
        self.mesh_scene = getattr(owner, 'mesh_scene', None)
        self.browser = owner.model_browser
        self.graph_revision = self.graph.to_data() if self.graph is not None else None
        self.objects = tuple(project_search_objects(owner, mode))
        self.frames = tuple(_named_frames(self.graph)) if mode == 'size' else ()

    def current(self, matches, frame=None):
        owner, manager = self.owner, self.manager
        if (owner.action_manager is not manager or owner.model_browser is not self.browser
                or getattr(manager, 'parametric_graph', None) is not self.graph or manager.current_part is not self.part
                or manager.document_units != self.units
                or manager.sketch_editing or not manager.scene_selection_enabled()
                or getattr(getattr(owner, 'documents', None), 'current', None) is not self.document
                or (self.graph is not None and self.graph.to_data() != self.graph_revision)):
            return False
        if frame is not None and not frame.current(self.graph):
            return False
        for item in matches:
            if not manager.object_visibility.visible(project_object_category(manager, item.key)):
                return False
            if item.surface is not None:
                scene = getattr(owner, 'surface_body_scene', None)
                if (scene is not self.scene or scene.timeline_end is not None
                        or getattr(owner, 'timeline_preview', None) is not None
                        or not item.surface.corresponds(scene.selection_source(self.graph, item.surface.identity))):
                    return False
                row = self.browser.item_for_object_key(item.key)
            elif item.mesh is not None:
                scene = getattr(owner, 'mesh_scene', None)
                if (scene is not self.mesh_scene or getattr(owner, 'timeline_preview', None) is not None
                        or not item.mesh.corresponds(scene.selection_source(item.mesh.mesh.identity))):
                    return False
                row = self.browser.item_for_object_key(item.key)
            else:
                row = self.browser.object_rows.get(item.key)
            if row is None or row.text(0) != item.name:
                return False
        return True


class SelectNamedDialog(QtWidgets.QDialog):
    def __init__(self, mode, objects, unit, parent=None, translate=lambda text: text, *, frames=()):
        super().__init__(parent)
        self.mode, self.objects = mode, tuple(objects)
        self.translate = translate
        self.divisor = LENGTH_UNITS[unit]
        self.setWindowTitle(translate('Select by Name' if mode == 'name' else 'Select by Size'))
        self.resize(450, 365)
        layout = QtWidgets.QVBoxLayout(self)
        types = tuple(dict.fromkeys(_category(item) for item in self.objects))
        self.kind = QtWidgets.QComboBox(self)
        self.kind.setObjectName('select-object-type')
        self.kind.setAccessibleName(translate('Object type'))
        self.kind.addItem(translate('All eligible objects'), None)
        for label in types:
            self.kind.addItem(translate(label), label)
        self.kind.setVisible(len(types) > 1)
        layout.addWidget(self.kind)
        self.kind.currentIndexChanged.connect(self.refresh)
        self.query = None
        self.comparison = None
        self.frame = None
        self.size_bounds = SizeBounds()
        if mode == 'name':
            self.query = QtWidgets.QLineEdit()
            self.query.setAccessibleName(translate('Object name'))
            self.query.setPlaceholderText(translate('Type part of an object name'))
            self.query.textChanged.connect(self.refresh)
            layout.addWidget(self.query)
        else:
            form = QtWidgets.QFormLayout()
            self.frame = QtWidgets.QComboBox()
            self.frame.setObjectName('select-size-frame')
            self.frame.addItem(translate('World coordinates'), None)
            for reference in frames:
                self.frame.addItem(reference.label, reference)
            form.addRow(translate('Coordinate system'), self.frame)
            form.setRowVisible(self.frame, bool(frames))
            self.axis = QtWidgets.QComboBox()
            self.axis.addItems(['X', 'Y', 'Z'])
            self.axis_label = QtWidgets.QLabel(translate('World axis'))
            form.addRow(self.axis_label, self.axis)
            self.comparison = QtWidgets.QComboBox()
            for code, label in [('at_least', 'At least'), ('at_most', 'At most'),
                                ('between', 'Between')]:
                self.comparison.addItem(translate(label), code)
            form.addRow(translate('Bounds size'), self.comparison)
            self.first = self._distance(unit)
            self.last = self._distance(unit)
            form.addRow(translate('Size'), self.first)
            form.addRow(translate('Upper limit'), self.last)
            layout.addLayout(form)
            self.frame.currentIndexChanged.connect(self.refresh)
            self.axis.currentIndexChanged.connect(self.refresh)
            self.comparison.currentIndexChanged.connect(self.refresh)
            self.first.valueChanged.connect(self.refresh)
            self.last.valueChanged.connect(self.refresh)
        self.preview = QtWidgets.QListWidget()
        self.preview.setSelectionMode(QtWidgets.QAbstractItemView.NoSelection)
        self.preview.setAccessibleName(translate('Objects that match'))
        layout.addWidget(self.preview)
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)
        self.refresh()

    @staticmethod
    def _distance(unit):
        field = QtWidgets.QDoubleSpinBox()
        field.setRange(0, 1e9)
        field.setDecimals(6)
        field.setSuffix(' ' + unit)
        return field

    def current_frame(self):
        return self.frame.currentData() if self.frame is not None else None

    def refresh(self):
        kind, frame = self.kind.currentData(), self.current_frame()
        eligible = (item for item in self.objects if kind is None or _category(item) == kind)
        if self.mode == 'name':
            term = self.query.text().casefold().strip()
            self.matches = tuple(item for item in eligible if term and term in item.name.casefold())
        else:
            compare = self.comparison.currentData()
            self.axis_label.setText(self.translate('Local axis' if frame is not None else 'World axis'))
            self.last.setEnabled(compare == 'between')
            axis = self.axis.currentIndex()
            low = self.first.value() * self.divisor
            high = self.last.value() * self.divisor

            def matches(size):
                above = size >= low or isclose(size, low, rel_tol=1e-10, abs_tol=1e-8)
                limit = low if compare == 'at_most' else high
                below = size <= limit or isclose(size, limit, rel_tol=1e-10, abs_tol=1e-8)
                return above if compare == 'at_least' else below if compare == 'at_most' else high >= low and above and below

            self.matches = tuple(item for item in eligible if matches(self.size_bounds.axes(item, frame)[axis]))
        self.preview.clear()
        for item in self.matches:
            if item.sizes is None:
                label = item.name
            else:
                sizes = ' × '.join(f'{size / self.divisor:.6g}' for size in self.size_bounds.axes(item, frame))
                label = f'{item.name}  ·  {sizes}'
            if self.kind.count() > 2 and kind is None:
                label += '  ·  ' + self.translate(_category(item))
            self.preview.addItem(label)
        self.buttons.button(QtWidgets.QDialogButtonBox.Ok).setEnabled(bool(self.matches))


def select_named_command(owner, mode):
    manager = owner.action_manager
    if manager.sketch_editing or not manager.scene_selection_enabled():
        return
    scope = SearchScope(owner, mode)
    translate = getattr(getattr(owner, 'shell_language', None), 'text', lambda text: text)
    if not scope.objects:
        owner.report_status(translate('No project objects available for this selection.'))
        return
    dialog = SelectNamedDialog(mode, scope.objects, scope.units, owner.window, translate, frames=scope.frames)
    try:
        if owner.panel_inputs.exec_dialog(dialog) != QtWidgets.QDialog.Accepted or not dialog.matches:
            return
        if not scope.current(dialog.matches, dialog.current_frame()):
            owner.report_status(translate('Objects or the active document changed. Open the selection tool again.'))
            return
        owner.select_project_objects([item.key for item in dialog.matches])
    finally:
        dialog.deleteLater()
