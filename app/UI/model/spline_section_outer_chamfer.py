"""Recognize one exact finite diagonal in a native spline chart's outer wire."""
import math

from UI.model.spline_projection_openings import _oriented_uv_polygon


_OUTER_ERROR='The exact spline section needs a rectangular or single-chamfer native outer wire.'


def _side(point,trim,tol):
    return [slot for slot,bound in enumerate(trim) if abs(point[slot//2]-bound)<=tol]


def reviewed_chamfer(adaptors,trim,tol):
    """Prove four native box sides plus one transverse corner cut.

    The box remains a chart for the solver, never the material boundary.
    Returned endpoints identify the finite native closing segment.
    """
    if len(adaptors)!=5:
        raise ValueError(_OUTER_ERROR)
    polygon=_oriented_uv_polygon(adaptors,tol)
    if polygon is None or len(polygon)!=5:
        raise ValueError(_OUTER_ERROR)

    turns=[]
    sides=[]
    bevels=[]
    keep=[]
    for i,(a,b) in enumerate(zip(polygon,(*polygon[1:],polygon[0]),strict=True)):
        c=polygon[(i+2)%5]
        dx,dy=b[0]-a[0],b[1]-a[1]
        ex,ey=c[0]-b[0],c[1]-b[1]
        cross=dx*ey-dy*ex
        length=math.hypot(dx,dy)
        if length<=16.*tol or abs(cross)<=16.*tol*max(length,math.hypot(ex,ey)):
            raise ValueError(_OUTER_ERROR)
        turns.append(cross>0.)
        before,after=_side(a,trim,tol),_side(b,trim,tol)
        common=set(before)&set(after)
        if len(common)==1:
            side,=common
            sides.append(side)
            keep.append((i,side))
        elif (not common and len(before)==len(after)==1 and before[0]//2!=after[0]//2
              and min(abs(dx),abs(dy))>16.*tol):
            bevels.append((i,a,b,before[0],after[0]))
        else:
            raise ValueError(_OUTER_ERROR)
    if len(set(turns))!=1 or sorted(sides)!=list(range(4)) or len(bevels)!=1:
        raise ValueError(_OUTER_ERROR)
    index,a,b,before,after=bevels[0]
    by_index=dict(keep)
    if by_index.get((index-1)%5)!=before or by_index.get((index+1)%5)!=after:
        raise ValueError(_OUTER_ERROR)
    if sum(len(_side(point,trim,tol))==2 for point in polygon)!=3:
        raise ValueError(_OUTER_ERROR)
    return tuple(sorted((tuple(a),tuple(b))))


SPLINE_SECTION_OUTER_CHAMFER = 'spline_section_outer_chamfer'
SPLINE_SECTION_OUTER_CHAMFER_ARCHIVE = 840
SPLINE_SECTION_CHAMFER_OPENINGS_ARCHIVE = 841
SPLINE_SECTION_OUTER_CHAMFER_LOST = 'The linked spline section lost its original outer chamfer edge.'
_CHAMFER_SCALE=10**8


def _chamfer_witness(face):
    from OCP.BRepAdaptor import BRepAdaptor_Curve2d
    from OCP.BRepTools import BRepTools
    from OCP.GeomAbs import GeomAbs_Line
    from UI.model.exact_spline_spline_section import _native_surface

    edges=tuple(face.outer_wire().edges())
    if len(edges)!=5:
        return None
    outer=tuple(BRepTools.UVBounds_s(face.wrapped))
    rows=tuple(BRepAdaptor_Curve2d(edge.wrapped,face.wrapped) for edge in edges)
    if any(row.GetType()!=GeomAbs_Line for row in rows):
        raise ValueError(_OUTER_ERROR)
    diagonal=reviewed_chamfer(rows,outer,1.e-7)
    return native_chamfer_record(outer,diagonal,tuple(_native_surface(face).Bounds()))


def native_chamfer_record(outer,diagonal,domain):
    """Normalize a verified finite diagonal for placement-independent replay."""
    def coordinate(x,axis):
        lo,hi=domain[2*axis:2*axis+2]
        if not (math.isfinite(x) and math.isfinite(lo) and math.isfinite(hi) and hi-lo>1.e-8):
            raise ValueError(_OUTER_ERROR)
        return round(_CHAMFER_SCALE*(x-lo)/(hi-lo))

    bounds=[coordinate(x,i//2) for i,x in enumerate(outer)]
    points=[list(coordinate(x,i) for i,x in enumerate(point)) for point in diagonal]
    # The pcurves on adjacent sides share true OCP vertices. Snap only the
    # already witnessed bound coordinate, never the offset along that side.
    for original,point in zip(diagonal,points,strict=True):
        side,=_side(original,outer,1.e-7)
        point[side//2]=bounds[side]
    return {'bounds':bounds,'diagonal':sorted(points)}


def spline_pair_outer_chamfers(first,second):
    """Return original outer trim slots in authored operand order."""
    result=[_chamfer_witness(face) for face in (first,second)]
    if result==[None,None]:
        return None
    validate_spline_pair_outer_chamfers(result)
    return result


def validate_spline_pair_outer_chamfers(record):
    error='The exact spline section needs the original ordered outer chamfer edges.'

    if type(record) is not list or len(record)!=2 or record==[None,None]:
        raise ValueError(error)
    for chamfer in record:
        if chamfer is not None:
            validate_native_chamfer_record(chamfer,error=error)


def validate_native_chamfer_record(chamfer, *, error=_OUTER_ERROR):
    def bounded(x):
        return type(x) is int and 0<=x<=_CHAMFER_SCALE

    if type(chamfer) is not dict or set(chamfer)!={'bounds','diagonal'}:
        raise ValueError(error)
    bounds=chamfer['bounds']
    points=chamfer['diagonal']
    if (type(bounds) is not list or len(bounds)!=4 or not all(map(bounded,bounds))
            or bounds[0]>=bounds[1] or bounds[2]>=bounds[3]
            or type(points) is not list or len(points)!=2):
        raise ValueError(error)
    sides=[]
    for point in points:
        if (type(point) is not list or len(point)!=2 or not all(map(bounded,point))
                or not all(bounds[2*i]<=x<=bounds[2*i+1] for i,x in enumerate(point))):
            raise ValueError(error)
        support=_side(point,bounds,0)
        if len(support)!=1:
            raise ValueError(error)
        sides.append(support[0])
    if points[0]>=points[1] or sides[0]//2==sides[1]//2:
        raise ValueError(error)
