"""First forward root on a certified truncated cone without apex or extensions."""
import math

from OCP.BRepAdaptor import BRepAdaptor_Surface

from UI.model.conical_surface_offset import conical_sector
from UI.model.sketch_axial_ray_geometry import axial_ray_frame,axial_root_at_face


def _generator_roots(coords,direction,radius,slope,tolerance):
    x,y,z=coords
    dx,dy,dz=direction
    start_radius=radius+z*slope
    radius_rate=dz*slope
    a=math.fsum((dx*dx,dy*dy,-radius_rate*radius_rate))
    b=math.fsum((x*dx,y*dy,-start_radius*radius_rate))
    c=math.fsum((x*x,y*y,-start_radius*start_radius))
    if abs(a)<=1.e-12:
        raise ValueError('A ray parallel or nearly parallel to a conical generator is not certified.')
    determinant=math.fsum((b*b,-a*c))
    error=max(64.*math.ulp(max(abs(b*b),abs(a*c),1.)),tolerance*tolerance)
    if determinant< -error:
        raise ValueError('The forward ray misses the retained axial surface face.')
    if determinant<=error:
        raise ValueError('A tangent or near-tangent cone ray is not a stable forward intersection.')
    # The companion c/q avoids cancellation of the near root.
    q=-b-math.copysign(math.sqrt(determinant),b)
    return q/a,c/q


def forward_conical_point(source,direction,face,*,sector=None):
    cone,stations,radii,_,full,_=conical_sector(face)
    if sector is not None and sector == full:
        raise ValueError('The axial ray target no longer has the reviewed periodic or sector trim.')
    native=BRepAdaptor_Surface(face.wrapped,True)
    radius=cone.RefRadius()
    semi=cone.SemiAngle()
    sine,cosine=math.sin(semi),math.cos(semi)
    unit,coords,components,tolerance=axial_ray_frame(source,direction,cone.Position(),
                                                    limit_values=(*stations,*radii,radius))
    roots=_generator_roots(coords,components,radius,math.tan(semi),tolerance)
    return axial_root_at_face(face,source,unit,native,coords=coords,direction=components,
                            stations=stations,full=full,roots=roots,slope_cos=cosine,
                            radial_at=lambda v:radius+v*sine,tolerance=tolerance,
                            labels=('first-rim','interior','last-rim'))


CONICAL_RAY_ARCHIVE = 809
CONICAL_RAY_MODES = (
    'along_conical_periodic_named_point',
    'along_conical_periodic_datum_point',
    'along_conical_sector_named_point',
    'along_conical_sector_datum_point',
    'along_axis_conical_periodic_named_point',
    'along_axis_conical_periodic_datum_point',
    'along_axis_conical_sector_named_point',
    'along_axis_conical_sector_datum_point',
)
