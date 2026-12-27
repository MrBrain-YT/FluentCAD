"""Review bounded world placements and checked scales after a live sketch reprojection."""
from dataclasses import dataclass
import math

import build123d as cad
import numpy as np
from OCP.BRepBuilderAPI import BRepBuilderAPI_Transform
from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt, gp_Trsf

from UI.model.body_visibility import resolve_body_targets
from UI.model.expressions import evaluate_expression
from UI.model.feature_graph import feature_dependencies
from UI.model.referenced_move import REFERENCED_MOVE
from UI.model.referenced_scale import REFERENCED_SCALE
from UI.model.sketch_reprojected_affine import planar_affine_reference
from UI.model.sketch_reprojected_move_support import (
    SupportedMotion, construction_motion, construction_move_dependencies,
)
from UI.model.sketch_reprojected_scale_support import (
    FixedReferenceScale, independent_scale_dependencies, independent_scale_spec,
)


MAX_REVIEWED_PLACEMENTS = 4
_MAX_BODIES = 12
_TOL = 2.e-7


@dataclass(frozen=True)
class ReprojectedMove:
    identifier: str
    input_id: str
    name: str
    targets: tuple[str | None, ...]
    translation: tuple[float, float, float]
    rotation: tuple[float, float, float]
    pivot: tuple[float, float, float]


@dataclass(frozen=True)
class ReprojectedScale:
    identifier: str
    input_id: str
    name: str
    targets: tuple[str | None, ...]
    factor: float | tuple[float, float, float]
    center: tuple[float, float, float]
    frame: str | None = None
    center_frame: str | None = None


@dataclass(frozen=True)
class ReprojectedSupportMove:
    identifier: str
    input_id: str
    name: str
    targets: tuple[str | None, ...]
    motion: SupportedMotion


@dataclass(frozen=True)
class ReprojectedMirror:
    identifier: str
    input_id: str
    name: str
    targets: tuple[str | None, ...]
    datum: str
    offset: float


_NORMALS = {'XY': (0., 0., 1.), 'XZ': (0., 1., 0.), 'YZ': (1., 0., 0.)}


def _mirror_dependencies(args, source, graph):
    if (args.get('copy') is not False or set(args) - {'plane', 'mirror_plane', 'offset', 'copy'}
            or ('plane' in args) == ('mirror_plane' in args)):
        return None
    if 'plane' in args:
        plane = args['plane']
        return {source} if isinstance(plane, str) and plane in _NORMALS else None
    spec = args['mirror_plane']
    if (not isinstance(spec, dict) or set(spec) != {'kind', 'feature_id'} or spec['kind'] != 'plane'
            or not isinstance(datum := spec['feature_id'], str) or datum == source):
        return None
    plane = graph.results.get(datum)
    return {source, datum} if isinstance(plane, cad.Plane) else None


def _could_be_placement(step, source, graph):
    if step.input_id != source or step.id not in graph.results:
        return False
    args = step.parameters
    if step.kind == 'mirror':
        return feature_dependencies(step) == _mirror_dependencies(args, source, graph)
    if step.kind == 'move' and REFERENCED_MOVE in args:
        refs = args.get('body_targets')
        deps = construction_move_dependencies(args[REFERENCED_MOVE])
        return (deps is not None and source not in deps and feature_dependencies(step) == {source, *deps}
                and set(args) <= {REFERENCED_MOVE, 'copy', 'body_targets'} and args.get('copy', False) is False
                and isinstance(refs, list) and bool(refs) and all(isinstance(name, str) and name for name in refs))
    if step.kind == 'scale' and REFERENCED_SCALE in args:
        return feature_dependencies(step) == independent_scale_dependencies(args, source, graph)
    if feature_dependencies(step) != {source} or args.get('copy', False) is not False:
        return False
    if step.kind == 'scale':
        return (set(args) <= {'factor', 'factors', 'center', 'copy'}
                and ('factor' in args) != ('factors' in args))
    refs = args.get('body_targets')
    return (step.kind == 'move' and set(args) <= {'translation', 'rotation', 'pivot', 'copy', 'body_targets'}
            and bool({'translation', 'rotation'} & args.keys())
            and ('body_targets' not in args or isinstance(refs, list) and bool(refs)
                 and all(isinstance(name, str) and name for name in refs)))


def placement_chain(steps, graph, root, *, enabled):
    """Only prove linear placement history, never branch through arbitrary consumers."""
    chain = []
    source = root
    while consumers := [step for step in steps if source.id in feature_dependencies(step)]:
        for step in consumers:
            if not enabled or not _could_be_placement(step, source.id, graph):
                label = 'extruded result' if root.kind == 'extrude' else f'{root.kind} result'
                raise ValueError(f'“{step.name}” shares or references the {label} of “{root.name}”.')
        if len(consumers) != 1 or len(chain) >= MAX_REVIEWED_PLACEMENTS:
            raise ValueError('Sketch plane redefinition only reviews one chain of up to four world placements per generated body.')
        source, = consumers
        chain.append(source)
    return tuple(chain)


def _number(value, values):
    if isinstance(value, str):
        value = evaluate_expression(value, values)
    if type(value) not in (int, float) or not math.isfinite(value):
        raise ValueError('A reviewed placement requires finite values.')
    return float(value)


def _vector(args, name, values):
    raw = args.get(name, (0., 0., 0.))
    if not isinstance(raw, (tuple, list)) or len(raw) != 3:
        raise ValueError('A reviewed placement requires three finite coordinates.')
    return tuple(_number(value, values) for value in raw)


def _scale_spec(args, values):
    ratios = (_vector(args, 'factors', values) if 'factors' in args
              else (_number(args['factor'], values),) * 3)
    if any(not 1.e-3 <= factor <= 1.e3 for factor in ratios):
        raise ValueError('A reviewed Scale needs a factor between 0.001 and 1000.')
    ratio = ratios[0] if len(set(ratios)) == 1 else ratios
    return ratio, _vector(args, 'center', values)


def _mirror_spec(graph, args, values):
    offset = _number(args.get('offset', 0.), values)
    if 'plane' in args:
        label = args['plane']
        return label, offset, (0., 0., 0.), _NORMALS[label]
    key = args['mirror_plane']['feature_id']
    datum = graph.results.get(key)
    if not isinstance(datum, cad.Plane):
        raise ValueError('The downstream mirror datum is unavailable.')
    return graph.feature_step(key).name, offset, tuple(datum.origin), tuple(datum.z_dir)


def _reviewed_inputs(graph, step):
    source = graph.results[step.input_id]
    result = graph.results[step.id]
    names = tuple(graph.body_names.get(step.input_id, ()))
    actual = tuple(graph.body_names.get(step.id, ()))
    bodies, moved = tuple(source.solids()), tuple(result.solids())
    pinned = tuple(name for name in names if name is not None)
    if (not 1 <= len(bodies) <= _MAX_BODIES or len(bodies) != len(names)
            or len(moved) != len(bodies) or names != actual
            or len(set(pinned)) != len(pinned) or not all(pinned)):
        raise ValueError('The downstream placement must retain every original body slot.')
    args = step.parameters
    values = graph.values_for(step.id)
    if step.kind == 'mirror':
        return names, bodies, moved, _mirror_spec(graph, args, values), tuple(range(len(bodies)))
    if step.kind == 'scale':
        if REFERENCED_SCALE in args:
            spec = independent_scale_spec(graph, step, args)
            selected = resolve_body_targets(args['body_targets'], bodies, names)
            return names, bodies, moved, spec, selected
        return names, bodies, moved, _scale_spec(args, values), tuple(range(len(bodies)))
    if REFERENCED_MOVE in args:
        motion = construction_motion(graph, step.id, args[REFERENCED_MOVE])
        selected = resolve_body_targets(args['body_targets'], bodies, names)
        return names, bodies, moved, motion, selected
    motion = tuple(_vector(args, key, values) for key in ('translation', 'rotation', 'pivot'))
    if any(abs(angle) > 36000. for angle in motion[1]):
        raise ValueError('A reviewed placement requires a bounded rotation.')
    selected = (resolve_body_targets(args['body_targets'], bodies, names)
                if 'body_targets' in args else tuple(range(len(bodies))))
    return names, bodies, moved, motion, selected


def _exact_motion(translation, rotation, pivot):
    if not any(rotation):
        return cad.Pos(*translation)
    x, y, z = (math.remainder(degrees, 360.) * math.pi / 180. for degrees in rotation)
    sx, sy, sz = math.sin(x), math.sin(y), math.sin(z)
    cx, cy, cz = math.cos(x), math.cos(y), math.cos(z)
    # The Move recipe is intrinsic XYZ; as a world matrix it is Rx·Ry·Rz.
    # Construct the reference from the basis rotations independently of
    # the implementation's composed CAD Location and Euler quaternion.
    rx = np.array(((1., 0., 0.), (0., cx, -sx), (0., sx, cx)))
    ry = np.array(((cy, 0., sy), (0., 1., 0.), (-sy, 0., cy)))
    rz = np.array(((cz, -sz, 0.), (sz, cz, 0.), (0., 0., 1.)))
    matrix = rx @ ry @ rz
    offset = np.asarray(pivot) + np.asarray(translation) - matrix @ pivot
    if not np.isfinite(offset).all():
        raise ValueError('A reviewed placement requires three finite coordinates.')
    placement = gp_Trsf()
    placement.SetValues(*np.column_stack((matrix, offset)).ravel())
    return cad.Location(placement)


def _checked_transform(solid, transformation):
    transformed = BRepBuilderAPI_Transform(solid.wrapped, transformation, True, False)
    if not transformed.IsDone():
        raise ValueError('Cannot construct the exact downstream transform reference.')
    return cad.Solid(transformed.Shape())


def _scaled_solid(solid, scale):
    factor, center = (scale.factor, scale.center) if isinstance(scale, FixedReferenceScale) else scale
    if isinstance(factor, tuple):
        axes = scale.frame.axes if isinstance(scale, FixedReferenceScale) and scale.frame else None
        return planar_affine_reference(solid, factor, center, axes=axes)
    if factor == 1.:
        return solid
    dilation = gp_Trsf()
    dilation.SetScale(gp_Pnt(*center), factor)
    return _checked_transform(solid, dilation)


def _mirror_transform(spec):
    _, offset, origin, normal = spec
    center = cad.Vector(*origin) + cad.Vector(*normal) * offset
    plane = gp_Ax2(gp_Pnt(*tuple(center)), gp_Dir(*normal))
    transformation = gp_Trsf()
    transformation.SetMirror(plane)
    return transformation


def _same_native_placement(expected, actual):
    """Match the same native solid and world transform, not just its measures."""
    first, second = expected.wrapped, actual.wrapped
    if not first.IsPartner(second) or first.Orientation() != second.Orientation():
        return False
    # TopLoc may store two distinct chains for the same transform. Coincident
    # curved faces can also give an empty Boolean common, even in this exact case.
    a, b = first.Location().Transformation(), second.Location().Transformation()
    return all(a.Value(row, column) == b.Value(row, column)
               for row in range(1, 4) for column in range(1, 5))


def _verify_placement(inputs, overlap, *, kind='move'):
    _, bodies, moved, motion, selected = inputs
    placement = (motion.placement() if isinstance(motion, SupportedMotion) else _exact_motion(*motion)) if kind == 'move' else None
    reflection = _mirror_transform(motion) if kind == 'mirror' else None
    for index, (old, actual) in enumerate(zip(bodies, moved, strict=True)):
        expected = old
        if index in selected:
            if kind == 'scale':
                expected = _scaled_solid(old, motion)
            elif reflection is not None:
                expected = _checked_transform(old, reflection)
            else:
                expected = old.moved(placement)
        if (not expected.is_valid or not actual.is_valid or (actual.center() - expected.center()).length > _TOL
                or len(actual.faces()) != len(expected.faces())
                or len(actual.edges()) != len(expected.edges())
                or not math.isclose(actual.volume, expected.volume, rel_tol=1.e-8, abs_tol=_TOL)
                or (not _same_native_placement(expected, actual)
                    and not math.isclose(overlap(expected, actual, 'volume'), expected.volume,
                                         rel_tol=1.e-8, abs_tol=_TOL))):
            raise ValueError('The downstream result is not the exact placement of the same selected body.')


def review_placement(before, after, step, overlap):
    """Certify the intended placement against each complete old and new solid."""
    if step != after.feature_step(step.id):
        raise ValueError('The downstream placement recipe changed during reprojection.')
    old = _reviewed_inputs(before, step)
    new = _reviewed_inputs(after, step)
    if old[0] != new[0] or old[4] != new[4] or old[3] != new[3]:
        raise ValueError('Reprojection would change the placement or selected body.')
    _verify_placement(old, overlap, kind=step.kind)
    _verify_placement(new, overlap, kind=step.kind)
    common = (step.id, step.input_id, step.name, tuple(new[0][i] for i in new[4]))
    if step.kind == 'mirror':
        return ReprojectedMirror(*common, *new[3][:2])
    if step.kind == 'scale':
        if isinstance(new[3], FixedReferenceScale):
            scale = new[3]
            return ReprojectedScale(*common, scale.factor, scale.center,
                                    scale.frame.name if scale.frame else None,
                                    scale.center_frame.name if scale.center_frame else None)
        return ReprojectedScale(*common, *new[3])
    if isinstance(new[3], SupportedMotion):
        return ReprojectedSupportMove(*common, new[3])
    return ReprojectedMove(*common, *new[3])
