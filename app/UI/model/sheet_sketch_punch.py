"""One associative group of exact sketch regions on a fully unfolded strip."""
from math import isclose, remainder
from types import SimpleNamespace

import build123d as cad

from UI.model.sheet_edge_flange import existing_base_cutouts
from UI.model.sheet_parallel_bends import capture_strip_punch
from UI.model.sheet_stock_cutouts import native_obround
from UI.model.surface_body import patch_planar_profile

CUT_SKETCH = 'cut_sketch'
CUT_PROFILES = 'cut_profiles'
SKETCH_CROSS_RECTANGLES = 'sketch_cross_rectangles'
MAX_SKETCH_PUNCHES = 24


def sketch_punch_arguments(args):
    required = {CUT_SKETCH, CUT_PROFILES}
    if (not isinstance(args, dict) or not required <= set(args) <= required | {SKETCH_CROSS_RECTANGLES}
            or SKETCH_CROSS_RECTANGLES in args and args[SKETCH_CROSS_RECTANGLES] is not True
            or not isinstance(args[CUT_SKETCH], str) or not 1 <= len(args[CUT_SKETCH]) <= 128
            or not isinstance(args[CUT_PROFILES], list) or not 1 <= len(args[CUT_PROFILES]) <= MAX_SKETCH_PUNCHES
            or any(not isinstance(key, str) or not 1 <= len(key) <= 4096 for key in args[CUT_PROFILES])
            or len(set(args[CUT_PROFILES])) != len(args[CUT_PROFILES])):
        raise ValueError('Select one saved sketch and 1–24 distinct closed cutout regions.')
    return args[CUT_SKETCH], tuple(args[CUT_PROFILES]), SKETCH_CROSS_RECTANGLES in args



def fully_unfolded(frame):
    return not any(segment.angle for segment in frame.opened[1::2])


def _flat_plane(frame):
    origin, normal = frame.drill(0., 0., 0, refold=False)
    across, _ = frame.drill(1., 0., 0, refold=False)
    span, _ = frame.drill(0., 1., 0, refold=False)
    x_dir = (across - origin).normalized()
    y_dir = (span - origin).normalized()
    return cad.Plane(origin, x_dir=x_dir, z_dir=x_dir.cross(y_dir)), normal


def sketch_on_strip_face(sketch, frame):
    if not fully_unfolded(frame) or not isinstance(getattr(sketch, 'plane', None), cad.Plane):
        return False
    plane, thickness_direction = _flat_plane(frame)
    if abs(abs(sketch.plane.z_dir.dot(thickness_direction)) - 1.) > 1.e-8:
        return False
    distance = (sketch.plane.origin - plane.origin).dot(thickness_direction)
    tol = max(1.e-7, 1.e-9 * frame.spec.thickness)
    return min(abs(distance), abs(distance - frame.spec.thickness)) <= tol


def _profile_outline(sketch, key, frame, holder):
    profile = patch_planar_profile(sketch, {'profile_key': key}).face
    if profile.inner_wires():
        raise ValueError('A sketch cutout must be a single closed region without islands.')
    wire = profile.outer_wire()
    types = tuple(edge.geom_type for edge in wire.edges())
    bounds = (0., frame.pattern.length, 0., frame.pattern.width)
    if len(types) == 4 and types.count(cad.GeomType.CIRCLE) == 2:
        x, y, length, width, angle = native_obround(holder, wire, bounds, 0)
        return dict(x=x, y=y, slot_length=length, slot_width=width, angle=angle)
    circles, rectangles, _ = existing_base_cutouts(holder, profile, bounds, 'x-max', wires=(wire,))
    if len(circles) == 1:
        x, y, radius = circles[0]
        return dict(x=x, y=y, diameter=2.*radius)
    if len(rectangles) == 1:
        x, y, width, height, angle = rectangles[0]
        return dict(x=x, y=y, width_x=width, width_y=height, angle=angle)
    raise ValueError('Sketch cutouts must be exact circles, rectangles, or straight obround slots.')


def _anchor_profile(raw, frame, allow_cross_rectangles):
    try:
        return capture_strip_punch(raw, frame)
    except ValueError:
        if not allow_cross_rectangles or 'width_x' not in raw:
            raise
        angle = raw['angle']
        if not isclose(remainder(angle, 90.), 0., rel_tol=0., abs_tol=1.e-7):
            raise ValueError('A sketch rectangle crossing a bend must align with the developed X/Y axes.') from None
        width, height = raw['width_x'], raw['width_y']
        if not isclose(remainder(angle, 180.), 0., rel_tol=0., abs_tol=1.e-7):
            width, height = height, width
        from UI.model.sheet_cross_bend_cut import capture_cross_bend_cut

        return capture_cross_bend_cut(raw['x'], raw['y'], width, height, frame.pattern)


def sketch_punches(args, steps, results, frame):
    """Resolve and anchor each reviewed shape; the caller applies the group atomically."""
    identity, keys, allow_cross = sketch_punch_arguments(args)
    step = steps.get(identity)
    sketch = results.get(identity)
    if (step is None or step.kind != 'planar_sketch' or sketch is None or not fully_unfolded(frame)
            or not sketch_on_strip_face(sketch, frame)):
        raise ValueError('Sketch cutouts need a saved sketch on a face of the fully unfolded sheet.')
    plane, _ = _flat_plane(frame)
    holder = SimpleNamespace(plane=plane)
    punches = []
    for key in keys:
        raw = _profile_outline(sketch, key, frame, holder)
        punches.append(_anchor_profile(raw, frame, allow_cross))
    return tuple(punches)
