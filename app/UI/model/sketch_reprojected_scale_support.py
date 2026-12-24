"""Certify bounded Scale about independent construction references."""

from dataclasses import dataclass
import math

import build123d as cad

from UI.model.expressions import evaluate_expression
from UI.model.feature_graph import feature_dependencies
from UI.model.referenced_scale import REFERENCED_SCALE
from UI.model.user_coordinate_system import USER_FRAME


@dataclass(frozen=True)
class FixedScaleFrame:
    identifier: str
    name: str
    origin: tuple[float, float, float]
    axes: tuple[tuple[float, float, float], ...]


@dataclass(frozen=True)
class FixedReferenceScale:
    factor: float | tuple[float, float, float]
    center: tuple[float, float, float]
    frame: FixedScaleFrame | None
    center_frame: FixedScaleFrame | None


def _literal_point(ref):
    return (isinstance(ref, dict) and set(ref) == {'kind', 'point'}
            and ref['kind'] == 'coordinates' and isinstance(ref['point'], list) and len(ref['point']) == 3
            and all(type(value) in (int, float) and math.isfinite(value) for value in ref['point']))


def _independent_input(graph, identifier, *, kind, method):
    step = graph.feature_step(identifier)
    if (step is None or step.kind != kind or step.parameters.get('method') != method
            or feature_dependencies(step)):
        return None
    params = step.parameters
    refs = params.get('references')
    if not isinstance(refs, list) or len(refs) != 1 or not _literal_point(refs[0]):
        return None
    return step, refs[0]['point']


def _fixed_frame(graph, identifier):
    spec = _independent_input(graph, identifier, kind='datum_plane', method=USER_FRAME)
    datum = graph.results.get(identifier)
    if (spec is None or spec[1] != [0., 0., 0.] or not isinstance(datum, cad.Plane)
            or set(spec[0].parameters) - {'method', 'references', 'angles', 'offsets'}):
        return None
    axes = tuple(tuple(axis) for axis in (datum.x_dir, datum.y_dir, datum.z_dir))
    origin = tuple(datum.origin)
    numbers = (*origin, *(value for axis in axes for value in axis))
    if not all(math.isfinite(value) for value in numbers):
        return None
    return FixedScaleFrame(identifier, spec[0].name, origin, axes)


def independent_scale_dependencies(args, source, graph):
    """The current solid is the only mutable geometric input."""
    if set(args) != {REFERENCED_SCALE, 'body_targets', 'copy'} or args['copy'] is not False:
        return None
    refs, spec = args['body_targets'], args[REFERENCED_SCALE]
    if (not isinstance(refs, list) or not refs or any(not isinstance(ref, str) or not ref for ref in refs)
            or len(set(refs)) != len(refs)
            or not isinstance(spec, dict) or set(spec) != {'frame', 'center', 'factors'}
            or not isinstance(spec['factors'], list) or len(spec['factors']) not in (1, 3)
            or not isinstance(center := spec['center'], dict)):
        return None
    deps = {source}
    if (frame := spec['frame']) is not None:
        if not isinstance(frame, str) or frame == source or _fixed_frame(graph, frame) is None:
            return None
        deps.add(frame)
    if center == {'kind': 'origin'}:
        return deps
    kind = center.get('kind')
    if (kind == 'coordinates' and set(center) == {'kind', 'values'}
            and isinstance(center['values'], list) and len(center['values']) == 3):
        return deps
    if set(center) != {'kind', 'source'} or not isinstance(datum := center['source'], str) or datum == source:
        return None
    if kind == 'frame_origin' and _fixed_frame(graph, datum) is not None:
        return deps | {datum}
    point = _independent_input(graph, datum, kind='datum_point', method='point')
    if (kind == 'datum_point' and point is not None and set(point[0].parameters) == {'method', 'references'}
            and isinstance(graph.results.get(datum), cad.Vector)):
        return deps | {datum}
    return None


def independent_scale_spec(graph, step, args):
    if feature_dependencies(step) != independent_scale_dependencies(args, step.input_id, graph):
        raise ValueError('The downstream Scale needs the same independent center and named bodies.')
    recipe = args[REFERENCED_SCALE]
    values = graph.values_for(step.id, typed=True)

    def measure(value, dimension):
        if isinstance(value, str):
            value = evaluate_expression(value, values, expected=dimension)
        if type(value) not in (int, float) or not math.isfinite(value):
            raise ValueError('A reviewed placement requires finite values.')
        return float(value)

    factors = tuple(measure(raw, 'scalar') for raw in recipe['factors'])
    if any(not 1.e-3 <= factor <= 1.e3 for factor in factors):
        raise ValueError('A reviewed Scale needs a factor between 0.001 and 1000.')
    factor = factors[0] if len(set(factors)) == 1 else factors
    frame = _fixed_frame(graph, recipe['frame']) if recipe['frame'] is not None else None
    anchor = recipe['center']
    center_frame = None
    if anchor['kind'] == 'frame_origin':
        center_frame = _fixed_frame(graph, anchor['source'])
        center = center_frame.origin
    elif anchor['kind'] == 'datum_point':
        center = tuple(graph.results[anchor['source']])
    elif anchor['kind'] == 'coordinates':
        local = tuple(measure(value, 'length') for value in anchor['values'])
        if any(abs(value) > 1.e6 for value in local):
            raise ValueError('The downstream Scale needs a finite world center.')
        center = tuple(
            math.fsum((origin, *(axis[index] * offset for axis, offset in zip(frame.axes, local, strict=True))))
            for index, origin in enumerate(frame.origin)
        ) if frame else local
    else:
        center = (0., 0., 0.)
    if any(not math.isfinite(value) or abs(value) > 1.e6 for value in center):
        raise ValueError('The downstream Scale needs a finite world center.')
    return FixedReferenceScale(factor, center, frame, center_frame)
