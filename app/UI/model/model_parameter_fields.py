"""Numeric arguments reviewed for editing from Change Parameters.

A row identifies a real authored feature argument, not a second global value.
The Timeline still owns evaluation and model rebuild.
"""
from copy import deepcopy
from dataclasses import dataclass, replace


_PRIMITIVES = {
    'box': ('Width', 'Depth', 'Height'),
    'cylinder': ('Radius', 'Height'),
    'sphere': ('Radius',),
    'cone': ('Bottom radius', 'Top radius', 'Height'),
    'torus': ('Major radius', 'Tube radius'),
}


@dataclass(frozen=True)
class ModelParameterField:
    key: str
    label: str
    dimension: str
    value: str | int | float
    index: int | None = None

    @property
    def units(self):
        return {'length': 'mm', 'angle': 'deg', 'scalar': 'Unitless'}[self.dimension]

    def write(self, arguments, value):
        if self.index is None:
            arguments[self.key] = value
        else:
            group = list(arguments[self.key])
            group[self.index] = value
            arguments[self.key] = group


def model_parameter_fields(feature):
    args = feature.parameters
    if feature.kind in ('primitive', 'placed_primitive'):
        dims = args.get('dimensions')
        if feature.kind == 'placed_primitive':
            from UI.model.placed_primitive import DIMENSION_NAMES

            labels = DIMENSION_NAMES.get(args.get('type'), ())
        else:
            labels = _PRIMITIVES.get(args.get('type'), ())
        if isinstance(dims, (list, tuple)) and len(dims) == len(labels):
            for index, (label, value) in enumerate(zip(labels, dims, strict=True)):
                if feature.kind == 'placed_primitive' and args.get('extent_support') and index == len(labels)-1:
                    continue  # The active height comes from the reviewed stop plane.
                if type(value) in (str, int, float):
                    yield ModelParameterField('dimensions', label, 'length', value, index)
        position = args.get('position')
        if isinstance(position, (list, tuple)) and len(position) == 3:
            coordinates = 'UVW' if feature.kind == 'placed_primitive' else 'XYZ'
            for index, (axis, value) in enumerate(zip(coordinates, position, strict=True)):
                if type(value) in (str, int, float):
                    yield ModelParameterField('position', f'Position {axis}', 'length', value, index)
        if feature.kind == 'placed_primitive':
            for key, label in (('roll', 'Frame roll'), ('start_angle', 'Start angle'), ('sweep', 'Sweep angle'),
                               ('lower_angle', 'Band start'), ('upper_angle', 'Band end')):
                if type(value := args.get(key)) in (str, int, float):
                    yield ModelParameterField(key, label, 'angle', value)
            if type(clearance := args.get('end_clearance')) in (str, int, float):
                yield ModelParameterField('end_clearance', 'End clearance', 'length', clearance)
        return

    fields = ()
    if feature.kind == 'extrude':
        fields = [('offset', 'Start offset', 'length'), ('taper', 'Taper', 'angle')]
        if args.get('extent', 'distance') == 'distance':
            fields.insert(0, ('distance', 'Distance', 'length'))
        if args.get('second_extent', 'distance') == 'distance' and args.get('second_distance') is not None:
            fields.extend((('second_distance', 'Opposite distance', 'length'),
                           ('second_taper', 'Opposite taper', 'angle')))
        if args.get('thin') or 'thickness' in args:
            fields.append(('thickness', 'Wall thickness', 'length'))
    elif feature.kind == 'thicken_polygonal_native_spline':
        fields = [('thickness','Thickness','length')]
    elif feature.kind == 'offset_polygonal_native_spline':
        fields = [('distance','Offset','length')]
    elif feature.kind == 'continue_polynomial_polygon_spline':
        fields = [('distance','Distance','length')]
    elif feature.kind == 'adjust_native_polygon_spline_side':
        if isinstance(distances:=args.get('distances'),list):
            for i,value in enumerate(distances):
                if type(value) in (str,int,float):
                    yield ModelParameterField('distances',f'Side {i+1} distance','length',value,i)
        else:
            fields = [('distance','Distance','length')]
    elif feature.kind == 'revolve' and not args.get('target'):
        fields = [('angle', 'Angle', 'angle'), ('second_angle', 'Opposite angle', 'angle')]
    for key, label, dimension in fields:
        if type(value := args.get(key)) in (str, int, float):
            yield ModelParameterField(key, label, dimension, value)


def apply_model_parameter_edits(features, edits):
    """Return replacement features; require exact known row keys and never mutate inputs."""
    result = []
    remaining = dict(edits)
    for step in features:
        arguments = None
        for field in model_parameter_fields(step):
            identity = (step.id, field.key, field.index)
            if identity not in remaining:
                continue
            text = remaining.pop(identity)
            if not isinstance(text, str) or not text.strip():
                raise ValueError(f'{step.name}: enter an expression for {field.label}.')
            if str(field.value).strip() == text.strip():
                continue
            if step.suppressed:
                raise ValueError(f'{step.name}: unsuppress this operation before editing its parameters.')
            if arguments is None:
                arguments = deepcopy(step.parameters)
            field.write(arguments, text.strip())
        result.append(replace(step, parameters=arguments) if arguments is not None else step)
    if remaining:
        raise ValueError('A model parameter no longer exists in the Timeline.')
    return tuple(result)
