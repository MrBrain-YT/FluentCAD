"""First forward root on a finite native cylinder wall, never a cap."""
import math

from OCP.BRepAdaptor import BRepAdaptor_Surface

from UI.model.cylindrical_surface_offset import cylindrical_rectangle
from UI.model.sketch_axial_ray_geometry import axial_ray_frame,axial_root_at_face
from UI.model.sketch_cylindrical_opening_point import cylindrical_opening_support


def forward_cylindrical_point(source,direction,face,*,sector=None):
    cylinder,_,full,_,_=cylindrical_rectangle(face)
    native=BRepAdaptor_Surface(face.wrapped,True)
    return _forward(source,direction,face,native,cylinder,full,sector=sector)


def forward_cylindrical_opening_point(source,direction,face,*,sector=None):
    """Find the first forward hit on material without snapping the ray to a rim."""
    _,native,cylinder,full,window=cylindrical_opening_support(face)
    return _forward(source,direction,face,native,cylinder,full,sector=sector,trim_contact=window.ray_contact)


def _forward(source,direction,face,native,cylinder,full,*,sector,trim_contact=None):
    if sector is not None and sector == full:
        raise ValueError('The axial ray target no longer has the reviewed periodic or sector trim.')
    stations=(native.FirstUParameter(),native.LastUParameter(),native.FirstVParameter(),native.LastVParameter())
    radius=cylinder.Radius()
    unit,coords,components,tolerance=axial_ray_frame(source,direction,cylinder.Position(),
                                                    limit_values=(*stations,radius))
    x,y,_=coords
    dx,dy,_=components
    perpendicular=math.hypot(dx,dy)
    if perpendicular<=1.e-8:
        raise ValueError('A ray parallel to the cylinder axis has no stable isolated wall intersection.')
    ux,uy=dx/perpendicular,dy/perpendicular
    impact=abs(x*uy-y*ux)
    if impact>radius+tolerance:
        raise ValueError('The forward ray misses the retained axial surface face.')
    if radius-impact<=tolerance:
        raise ValueError('A tangent or near-tangent cylinder ray is not a stable forward intersection.')
    closest=-(x*ux+y*uy)
    length=math.sqrt((radius+impact)*(radius-impact))
    roots=((closest-length)/perpendicular,(closest+length)/perpendicular)
    return axial_root_at_face(face,source,unit,native,coords=coords,direction=components,
                            stations=stations,full=full,roots=roots,slope_cos=1.,
                            radial_at=lambda _:radius,tolerance=tolerance,labels=('bottom','middle','top'),
                            trim_contact=trim_contact)


CYLINDRICAL_RAY_ARCHIVE = 808
CYLINDRICAL_RAY_MODES = (
    'along_cylindrical_periodic_named_point',
    'along_cylindrical_periodic_datum_point',
    'along_cylindrical_sector_named_point',
    'along_cylindrical_sector_datum_point',
    'along_axis_cylindrical_periodic_named_point',
    'along_axis_cylindrical_periodic_datum_point',
    'along_axis_cylindrical_sector_named_point',
    'along_axis_cylindrical_sector_datum_point',
)

CYLINDRICAL_OPENING_RAY_ARCHIVE = 820
CYLINDRICAL_OPENING_RAY_MODES = (
    'along_opened_cylindrical_periodic_named_point',
    'along_opened_cylindrical_periodic_datum_point',
    'along_opened_cylindrical_sector_named_point',
    'along_opened_cylindrical_sector_datum_point',
    'along_axis_opened_cylindrical_periodic_named_point',
    'along_axis_opened_cylindrical_periodic_datum_point',
    'along_axis_opened_cylindrical_sector_named_point',
    'along_axis_opened_cylindrical_sector_datum_point',
)
