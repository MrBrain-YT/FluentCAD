"""Center of the analytic support of a finite native circular or elliptic edge."""

from dataclasses import dataclass
import math

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Curve

from UI.model.geometry_references import make_reference, resolve_reference

CONIC_CENTER_ARCHIVE = 605
POINT_CONIC_CENTER = 'point_finite_conic_center'
_KINDS = {cad.GeomType.CIRCLE: 'circle', cad.GeomType.ELLIPSE: 'ellipse'}
_BAD_EDGE = 'Select one valid circular arc or elliptical edge with a finite native support.'


@dataclass(frozen=True)
class ConicCenter:
    point: cad.Vector
    kind: str
    closed: bool


def native_conic_center(edge):
    if (not isinstance(edge, cad.Edge) or edge.geom_type not in _KINDS or not edge.is_valid
            or not math.isfinite(edge.length) or not 1.e-6 < edge.length <= 1.e6):
        raise ValueError(_BAD_EDGE)
    adaptor = BRepAdaptor_Curve(edge.wrapped)
    low, high = adaptor.FirstParameter(), adaptor.LastParameter()
    closed = bool(edge.is_closed)
    if (not math.isfinite(low) or not math.isfinite(high) or max(abs(low), abs(high)) > 1.e4
            or not 1.e-9 < high - low <= math.tau + 1.e-8
            or closed != math.isclose(high - low, math.tau, rel_tol=0., abs_tol=1.e-8)):
        raise ValueError(_BAD_EDGE)
    if edge.geom_type == cad.GeomType.CIRCLE:
        native = adaptor.Circle()
        major = minor = native.Radius()
    else:
        native = adaptor.Ellipse()
        major, minor = native.MajorRadius(), native.MinorRadius()
    center = native.Location().Coord()
    if (not all(math.isfinite(value) for value in (major, minor, *center))
            or not 1.e-6 < minor <= major <= 1.e5 or max(map(abs, center)) > 1.e7):
        raise ValueError(_BAD_EDGE)
    # A finite arc has the same analytic center as its complete support.
    # Topological centroid and bounding box center both vary with trim.
    return ConicCenter(cad.Vector(center), _KINDS[edge.geom_type], closed)


def conic_center_parameters(source, shape, index, body_names):
    edges = shape.edges()
    if not 0 <= index < len(edges):
        raise ValueError(_BAD_EDGE)
    witness = native_conic_center(edges[index])
    reference = make_reference(source, shape, 'edge', index, body_names, body_frame=True)
    if reference.get('version') != 3 or reference.get('body_frame') is not True:
        raise ValueError('The conic edge needs a unique stable body identity.')
    reference['track_survivors'] = False
    return {'method': POINT_CONIC_CENTER, 'references': [reference],
            'conic': witness.kind, 'closed': witness.closed}


def build_conic_center(kind, params, results, names):
    refs = params.get('references')
    if (kind != 'datum_point' or params.get('method') != POINT_CONIC_CENTER
            or set(params) != {'method', 'references', 'conic', 'closed'}
            or params['conic'] not in _KINDS.values() or type(params['closed']) is not bool
            or not isinstance(refs, (list, tuple)) or len(refs) != 1
            or not isinstance(ref := refs[0], dict) or ref.get('kind') != 'edge' or ref.get('version') != 3
            or ref.get('body_frame') is not True or ref.get('track_survivors') is not False):
        raise ValueError('Conic centers require one pinned native edge reference.')
    source = ref.get('feature_id')
    shape = results.get(source)
    if shape is None or not hasattr(shape, 'edges'):
        raise ValueError('The conic edge used to find the center is unavailable.')
    index = resolve_reference(ref, shape, source, body_names=names.get(source))
    witness = native_conic_center(shape.edges()[index])
    if (witness.kind, witness.closed) != (params['conic'], params['closed']):
        raise ValueError('The selected conic support or its closure changed. Select the edge again.')
    return witness.point


POINT_CENTER_PROMPT = 'Select one circular or elliptical edge, circular disk, spherical face or toroidal face.'


@dataclass(frozen=True)
class CenterSupportReview:
    kind: str
    index: int
    geometry: cad.Edge | cad.Face
    point: cad.Vector
    parameters: dict


def review_center_support(graph, kind, index, *, source=None):
    """Use one real face or edge of the specified evaluated solid."""
    from UI.model.construction_geometry import analytic_center

    source = graph.latest_solid_id if source is None else source
    shape = graph.results.get(source)
    if shape is None or kind not in ('edge', 'face') or type(index) is not int:
        raise ValueError(POINT_CENTER_PROMPT)
    available = shape.edges() if kind == 'edge' else shape.faces()
    if not 0 <= index < len(available):
        raise ValueError(POINT_CENTER_PROMPT)
    geometry = available[index]
    names = graph.body_names.get(source)
    if (kind == 'edge' and geometry.geom_type in _KINDS
            and (geometry.geom_type == cad.GeomType.ELLIPSE or not geometry.is_closed)):
        point = native_conic_center(geometry).point
        params = conic_center_parameters(source, shape, index, names)
    else:
        try:
            point = analytic_center(geometry)
        except ValueError:
            if kind != 'face' or geometry.geom_type != cad.GeomType.PLANE:
                raise
            from UI.model.conic_face_center import conic_face_center_parameters, native_conic_face_center

            witness = native_conic_face_center(geometry)
            point = witness.point
            params = conic_face_center_parameters(source, shape, index, names, witness)
        else:
            ref = make_reference(source, shape, kind, index, names, body_frame=True)
            params = {'method': 'point_center', 'references': [ref]}
    return CenterSupportReview(kind, index, geometry, point, params)
