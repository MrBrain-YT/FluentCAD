"""One exact concentric elliptical bore in a weighted Direction Loft.

A positive definite section matrix S maps the unit circle to its ellipse.
The support function squared is u^T S² u. Therefore S_outer²-S_inner²
positive definite at every station proves strict containment, including
rotated independent conics. We certify the full degree-ten Bernstein matrix
polynomial by convex-hull bounds and bounded de Casteljau subdivision.
No sampled clearance test or Boolean cutter approximates the inner wall.
"""

import math

import build123d as cad
from OCP.BRep import BRep_Tool
from OCP.BRepGProp import BRepGProp
from OCP.GProp import GProp_GProps

from UI.model.closed_ring_loft import _ring_rim
from UI.model.elliptical_direction_loft import _controls, _validate_conditions
from UI.model.variable_axial_point_loft import _station_geometry, _caps_and_skins, _span_volume
from UI.model.variable_ring_loft import bernstein_product, sew_periodic_solid

ELLIPTICAL_DIRECTION_BORE = 'loft_elliptical_direction_bore'
ELLIPTICAL_BORE_ARCHIVE = 339


def _matrix_square(rx, ry, skew):
    xx, yy, ss = bernstein_product(rx, rx), bernstein_product(ry, ry), bernstein_product(skew, skew)
    xs, ys = bernstein_product(rx, skew), bernstein_product(ry, skew)
    return tuple((a+c,b+c,d+e) for a,b,c,d,e in zip(xx,yy,ss,xs,ys,strict=True))


def _min_eigen(matrix):
    a,b,c=matrix
    return .5*(a+b-math.hypot(a-b,2*c))


def _split_matrix_controls(controls):
    left,right=[controls[0]],[controls[-1]]
    level=controls
    while len(level)>1:
        level=tuple(tuple((a+b)*.5 for a,b in zip(p,q,strict=True)) for p,q in zip(level,level[1:]))
        left.append(level[0]);right.append(level[-1])
    return tuple(left),tuple(reversed(right))


def certify_bore_containment(outer, inner, tolerance, *, depth_limit=12):
    """Prove strict positive support difference over the whole span.

    At each subdivision all eigenvalue lower bounds of control matrices
    must exceed the conservative resolution margin, otherwise subdivide.
    Actual nonpositive endpoints/midpoint are never covered up by recursion.
    """
    _, ox, oy, ocx, ocy, os=outer
    _, ix, iy, icx, icy, ins=inner
    if tuple(ocx)!=tuple(icx) or tuple(ocy)!=tuple(icy) or outer[0]!=inner[0]:
        raise ValueError('Elliptical Direction bore must stay concentric throughout the Loft.')
    outside=_matrix_square(ox,oy,os)
    inside=_matrix_square(ix,iy,ins)
    missing=tuple(tuple(a-b for a,b in zip(o,i,strict=True)) for o,i in zip(outside,inside,strict=True))
    scale=max(1.,*(abs(value) for row in outside+inside for value in row))
    # Squared support margin corresponds to a positive physical length,
    # and is larger than roundoff in the squared-radius basis coefficients.
    margin=max(2*tolerance*math.sqrt(scale),256*math.ulp(scale))
    stack=[(missing,0)]
    visited=0
    while stack:
        controls,depth=stack.pop()
        visited+=1
        if _min_eigen(controls[0])<=margin or _min_eigen(controls[-1])<=margin:
            raise ValueError('Reduce the angle or the weight: the elliptical bore meets the outer wall.')
        if all(_min_eigen(row)>margin for row in controls):
            continue
        if depth>=depth_limit or visited>=8192:
            raise ValueError('Could not certify positive wall thickness throughout the elliptical Loft.')
        left,right=_split_matrix_controls(controls)
        stack.extend(((right,depth+1),(left,depth+1)))


def _inner_stations(profiles, frame, outer, tolerance):
    result=[]
    for face,station in zip(profiles,outer,strict=True):
        hole,=face.inner_wires()
        center,a,b,width=_ring_rim(hole)
        local=frame.to_local_coords(center)
        z,_,_,cx,cy,_=station
        if (abs(local.Z-z)>tolerance or math.hypot(local.X-cx,local.Y-cy)>tolerance):
            raise ValueError('Each elliptical Direction bore must be concentric with its own section.')
        if b<=tolerance or b/a<.1:
            raise ValueError('The minor section axis must be at least one tenth of the major axis.')
        if width is None:
            rx,ry,skew=a,b,0.
        else:
            c,s=width.dot(frame.x_dir),width.dot(frame.y_dir)
            size=math.hypot(c,s)
            if abs(size-1.)>1.e-8:
                raise ValueError('The bore axes must lie in the section planes.')
            c,s=c/size,s/size
            rx,ry,skew=a*c*c+b*s*s,a*s*s+b*c*c,(a-b)*c*s
        result.append((z,rx,ry,cx,cy,skew))
    return result


def _annular_shell(outer,inner,tolerance):
    outer_faces=list(_caps_and_skins(outer,tolerance))
    inner_faces=list(_caps_and_skins(inner,tolerance))
    caps=[]
    for o,i in zip(outer_faces[-2:],inner_faces[-2:],strict=True):
        exterior,interior=cad.Face(o),cad.Face(i)
        if exterior.geom_type!=cad.GeomType.PLANE or interior.geom_type!=cad.GeomType.PLANE:
            raise ValueError('Could not identify the exact concentric end rims.')
        face=cad.Face(exterior.outer_wire(),[interior.outer_wire()])
        if not face.is_valid or len(face.inner_wires())!=1:
            raise ValueError('The elliptical Direction end cap does not retain its bore.')
        caps.append(face.wrapped)
    return sew_periodic_solid([*outer_faces[:-2],*inner_faces[:-2],*caps],tolerance)


def elliptical_direction_bore_loft(profiles,takeoff):
    if any(not isinstance(face,cad.Face) or len(face.inner_wires())!=1 for face in profiles):
        raise ValueError('Choose exactly one concentric circular or elliptical bore in every section.')
    outer_faces=[cad.Face(face.outer_wire()) for face in profiles]
    frame,outer,_,tolerance=_station_geometry(outer_faces,{},True,True,require_tip=False)
    _validate_conditions(outer_faces,frame,takeoff,{}, {})
    inner=_inner_stations(profiles,frame,outer,tolerance)
    outer_law=tuple(_controls(outer,takeoff,{},tolerance))
    # The internal boundary's physical radial takeoff sign is opposite.
    inner_law=tuple(_controls(inner,takeoff,{},tolerance,inward=True))
    for a,b in zip(outer_law,inner_law,strict=True):
        certify_bore_containment(a,b,tolerance)
    try:
        solid=_annular_shell(outer_law,inner_law,tolerance)
    except (ValueError,RuntimeError) as exc:
        raise ValueError(f'Could not form the elliptical Direction bore. {exc}') from exc
    if (any(BRep_Tool.Tolerance_s(edge.wrapped)>5.e-6 for edge in solid.edges())
            or any(BRep_Tool.Tolerance_s(vertex.wrapped)>5.e-6 for vertex in solid.vertices())):
        raise ValueError('The ellipse Loft seam exceeds the native geometry tolerance.')
    output=solid.moved(frame.location)
    expected=math.fsum(_span_volume(*a)-_span_volume(*b) for a,b in zip(outer_law,inner_law,strict=True))
    props=GProp_GProps()
    BRepGProp.VolumeProperties_s(output.wrapped,props,1.e-9)
    observed=props.Mass()
    if (not output.is_valid or len(output.solids())!=1 or not math.isfinite(observed)
            or observed<=1.e-9 or abs(expected-observed)>2.e-6*max(1.,expected)):
        raise ValueError('The elliptical Direction bore did not preserve the requested wall volume.')
    return output
