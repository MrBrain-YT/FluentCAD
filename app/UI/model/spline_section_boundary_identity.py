"""Ordered support identities for spline-pair sections with bounded conic trims."""
from types import SimpleNamespace
import math

from OCP.BRepAdaptor import BRepAdaptor_Curve2d
from OCP.BRepTools import BRepTools
from OCP.GeomAbs import GeomAbs_Circle,GeomAbs_Ellipse,GeomAbs_Line

from UI.model.spline_projection_openings import native_opening_wires


SPLINE_SECTION_BOUNDARY_IDENTITY = 'spline_section_boundary_identity'
SPLINE_SECTION_BOUNDARY_ARCHIVE = 838
SPLINE_SECTION_BOUNDARY_LOST = 'The linked spline section lost its original bounded opening edges.'
_KIND={GeomAbs_Line:'line',GeomAbs_Circle:'circle',GeomAbs_Ellipse:'ellipse'}
_COORD_LIMIT=10**14
_SCALE=10**8
_MAX_LOOPS=16
_MAX_EDGES=16


def _bounded_loop(kinds):
    return len(kinds)>1 and any(kind in ('circle','ellipse') for kind in kinds)


def _face_has_bounded_loop(face):
    for wire in face.inner_wires():
        members=tuple(wire.edges())
        if len(members)>1 and any(
                BRepAdaptor_Curve2d(edge.wrapped,face.wrapped).GetType() in (GeomAbs_Circle,GeomAbs_Ellipse)
                for edge in members):
            return True
    return False


def _uv_record(domain,curve):
    kind=_KIND.get(curve.GetType())
    if kind is None:
        raise ValueError('A bounded spline opening identity needs native straight or conic edges.')
    length=2 if kind=='line' else 5
    start,end=curve.FirstParameter(),curve.LastParameter()
    u0,u1,v0,v1=domain
    uv=[]
    for i in range(length):
        u,v=curve.Value(start+(end-start)*i/(length-1)).Coord()
        coords=((u-u0)/(u1-u0),(v-v0)/(v1-v0))
        if not all(math.isfinite(x) and abs(x)*_SCALE<=_COORD_LIMIT for x in coords):
            raise ValueError('The bounded spline opening cannot be identified in its native chart.')
        uv.append(tuple(round(x*_SCALE) for x in coords))
    # World placement, pcurve traversal and wire iteration order are not
    # identities. Five ordered points distinguish an elliptic support and
    # the particular interval of it, not just its infinite extension.
    ordered=min(uv,uv[::-1])
    if len(set(ordered))<length-1 or kind=='line' and ordered[0]==ordered[1]:
        raise ValueError('The bounded spline opening does not have distinct native trim witnesses.')
    return [kind,[list(point) for point in ordered]]


def _face_record(face):
    if not face.inner_wires():
        return []
    from UI.model.exact_spline_spline_section import _native_surface

    domain=tuple(_native_surface(face).Bounds())
    trim=tuple(BRepTools.UVBounds_s(face.wrapped))
    _,wires=native_opening_wires(face,SimpleNamespace(domain=domain,trim=trim))
    if len(wires)>_MAX_LOOPS or any(not 1<=len(edges)<=_MAX_EDGES for _,edges in wires):
        raise ValueError('The bounded spline opening exceeds its native identity budget.')
    return sorted(sorted(_uv_record(domain,curve) for curve in edges) for _,edges in wires)


def bounded_spline_pair_identity(first,second,*,allow_plain_loops=False):
    if allow_plain_loops:
        if not (first.inner_wires() or second.inner_wires()):
            return None
    elif not (_face_has_bounded_loop(first) or _face_has_bounded_loop(second)):
        return None
    record=[_face_record(first),_face_record(second)]
    validate_bounded_spline_pair_identity(record,allow_plain_loops=allow_plain_loops)
    return record


def validate_bounded_spline_pair_identity(record,*,allow_plain_loops=False):
    """Validate canonical bounded UV evidence without resolving any model."""
    error='The exact spline section needs the original bounded opening identities.'
    if type(record) is not list or len(record)!=2:
        raise ValueError(error)
    bounded=False
    for face in record:
        if type(face) is not list or len(face)>_MAX_LOOPS:
            raise ValueError(error)
        for wire in face:
            if type(wire) is not list or not 1<=len(wire)<=_MAX_EDGES:
                raise ValueError(error)
            for item in wire:
                if type(item) is not list or len(item)!=2 or item[0] not in ('line','circle','ellipse'):
                    raise ValueError(error)
                kind,uv=item
                n=2 if kind=='line' else 5
                if (type(uv) is not list or len(uv)!=n
                        or any(type(p) is not list or len(p)!=2 or any(
                            type(x) is not int or abs(x)>_COORD_LIMIT for x in p) for p in uv)
                        or uv>uv[::-1] or len({tuple(p) for p in uv})<n-(kind!='line')):
                    raise ValueError(error)
            bounded|=_bounded_loop([kind for kind,_ in wire])
            if wire!=sorted(wire) or any(a==b for a,b in zip(wire,wire[1:])):
                raise ValueError(error)
        if face!=sorted(face) or any(a==b for a,b in zip(face,face[1:])):
            raise ValueError(error)
    if not (bounded or allow_plain_loops and any(record)):
        raise ValueError(error)
