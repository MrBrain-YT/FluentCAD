"""Small world-vector editor for the reviewed point projection panel."""
import math
import re

from PySide6 import QtCore, QtWidgets


from UI.main.sketch_projection_vector_source import SketchProjectionVectorSource
from UI.model.sketch_point_ray_guide import PointRayGeometryGuide
from UI.model.sketch_planar_point_projection import PlanarPointConstructionDirection
from UI.model.sketch_projection_direction import construction_projection_directions,make_projection_direction


def point_axis_choices(graph, receiver):
    from build123d import Axis, Plane

    for feature in graph.features:
        if feature.id == receiver:
            break
        result = graph.results.get(feature.id)
        axes = (('axis',) if feature.kind == 'datum_axis' and isinstance(result, Axis)
                else ('x', 'y', 'z') if feature.kind == 'datum_plane' and isinstance(result, Plane) else ())
        for axis in axes:
            yield feature.id, feature.name, axis


def point_geometry_choices(graph,receiver):
    return [(step,guides) for step,axes in construction_projection_directions(graph,receiver)
            if (guides:=tuple(axis for axis in axes if isinstance(axis,tuple)))]


_NUMBER = re.compile(r'[+-]?(?:[0-9]+(?:[.,][0-9]*)?|[.,][0-9]+)(?:[eE][+-]?[0-9]+)?\Z')


class PointProjectionDirection(QtWidgets.QWidget):
    changed = QtCore.Signal()

    def __init__(self, translate, axes=(), guides=(), graph=None):
        super().__init__()
        self.translate = translate
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.mode = QtWidgets.QComboBox()
        self.mode.setObjectName('pointSurfaceDirectionMode')
        self.mode.setAccessibleName(translate('Projection Direction'))
        self.mode.addItem(translate('Closest Point'), 'closest')
        self.mode.addItem(translate('Along Vector'), 'vector')
        if axes:
            self.mode.addItem(translate('Along Construction Direction'), 'axis')
        self.geometry_source = None
        if guides and graph is not None:
            self.mode.addItem(translate('Along Model Geometry'), 'guide')
            self.geometry_source = SketchProjectionVectorSource(guides,graph,translate,can_copy_xyz=False,can_pick_model=True)
            self.geometry_source.feature.setItemText(0,translate('Choose a direction guide'))
        layout.addWidget(self.mode)
        self.world = QtWidgets.QWidget()
        self.world.setObjectName('pointSurfaceWorldDirection')
        layout.addWidget(self.world)
        row = QtWidgets.QHBoxLayout(self.world)
        row.setContentsMargins(0, 0, 0, 0)
        self.components = {}
        for axis, initial in zip('XYZ', ('0', '0', '-1'), strict=True):
            label = QtWidgets.QLabel(axis)
            field = QtWidgets.QLineEdit(initial)
            field.setObjectName(f'pointSurfaceDirection{axis}')
            field.setAccessibleName(translate('World {axis} component').format(axis=axis))
            field.setToolTip(translate('Enter a world-axis direction component, without units.'))
            field.setMaxLength(32)
            label.setBuddy(field)
            row.addWidget(label)
            row.addWidget(field, 1)
            self.components[axis] = field
            field.textChanged.connect(self._edited)
        self.flip = QtWidgets.QPushButton(translate('Reverse Vector'))
        self.flip.setObjectName('pointSurfaceReverseVector')
        row.addWidget(self.flip)
        self.flip.clicked.connect(self._reverse)
        self.construction = QtWidgets.QWidget()
        self.construction.setObjectName('pointSurfaceConstructionDirection')
        axis_layout = QtWidgets.QHBoxLayout(self.construction)
        axis_layout.setContentsMargins(0, 0, 0, 0)
        self.axis_choice = QtWidgets.QComboBox()
        self.axis_choice.setObjectName('pointSurfaceAxisChoice')
        self.axis_choice.setAccessibleName(translate('Construction Direction'))
        self.axis_choice.setSizeAdjustPolicy(QtWidgets.QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.axis_choice.setMinimumContentsLength(12)
        self.axis_choice.addItem(translate('Select…'), None)
        for source, name, axis in axes:
            label = (name if axis == 'axis' else translate('{name} · {axis} axis').format(name=name, axis=axis.upper()))
            self.axis_choice.addItem(label, make_projection_direction(source, axis))
        axis_layout.addWidget(self.axis_choice, 1)
        self.axis_reverse = QtWidgets.QCheckBox(translate('Reverse Vector'))
        self.axis_reverse.setObjectName('pointSurfaceAxisReverse')
        axis_layout.addWidget(self.axis_reverse)
        layout.addWidget(self.construction)
        if self.geometry_source is not None:
            layout.addWidget(self.geometry_source)
            self.geometry_source.changed.connect(self._edited)
        self.axis_choice.currentIndexChanged.connect(self._edited)
        self.axis_reverse.toggled.connect(self._edited)
        self.mode.currentIndexChanged.connect(self._edited)
        self._edited()

    def _values(self):
        values = []
        for field in self.components.values():
            value = field.text().strip()
            if _NUMBER.fullmatch(value) is None:
                raise ValueError('Enter three finite XYZ components for the projection vector.')
            number = float(value.replace(',', '.'))
            if not math.isfinite(number) or abs(number) > 1.e6:
                raise ValueError('Enter three finite XYZ components for the projection vector.')
            values.append(number)
        if math.hypot(*values) <= 1.e-10:
            raise ValueError('Enter a nonzero world XYZ direction vector.')
        return tuple(values)

    def vector(self):
        return self._values() if self.mode.currentData() == 'vector' else None

    def input_for(self, graph):
        if self.mode.currentData() == 'guide':
            reference = self.geometry_source.reference()
            if reference is None or self.geometry_source.choice_error:
                raise ValueError(self.geometry_source.choice_error or 'Choose a direction guide.')
            return PointRayGeometryGuide(reference,graph.results,graph.body_names)
        if self.mode.currentData() != 'axis':
            return self.vector()
        reference = self.axis_choice.currentData()
        if reference is None:
            raise ValueError('Select an earlier construction direction for the point projection.')
        chosen = make_projection_direction(reference['feature_id'], reference['axis'], self.axis_reverse.isChecked())
        return PlanarPointConstructionDirection(chosen, graph.results)

    def _edited(self):
        self.world.setVisible(self.mode.currentData() == 'vector')
        self.construction.setVisible(self.mode.currentData() == 'axis')
        if self.geometry_source is not None:
            self.geometry_source.setVisible(self.mode.currentData() == 'guide')
        try:
            self.flip.setEnabled(self.vector() is not None)
        except ValueError:
            self.flip.setEnabled(False)
        self.changed.emit()

    def _reverse(self):
        try:
            values = self.vector()
        except ValueError:
            return
        if values is None:
            return
        for field, value in zip(self.components.values(), values, strict=True):
            with QtCore.QSignalBlocker(field):
                field.setText(format(-value if value else 0., '.16g'))
        self._edited()
