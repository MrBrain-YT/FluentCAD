"""First forward roots on certified periodic or meridian-trimmed spherical faces."""
from dataclasses import dataclass
import math

import build123d as cad

from UI.model.sketch_planar_point_projection import native_datum_source_point
from UI.model.sketch_rational_surface_ray import _ray_frame
from UI.model.sketch_spherical_point_projection import spherical_point_domain
from UI.model.sketch_spherical_sector_point import spherical_sector_point_domain


_NO_HIT = 'The forward ray misses the retained spherical face.'
_TANGENT = 'A tangent or numerically near-tangent spherical ray is not a stable forward intersection.'
_WITNESS = 'Could not verify the forward intersection on the native spherical face.'
_LIMIT_MM = 100_000.
_FACE_TOLERANCE = 2.e-7


@dataclass(frozen=True)
class SphericalRayFoot:
    point: cad.Vector
    distance: float
    role: str


def _domain(face,sector):
    if sector:
        chart,support,longitudes=spherical_sector_point_domain(face)
        return chart,support,longitudes,(-math.pi/2.,math.pi/2.)
    chart,support,latitudes,_=spherical_point_domain(face)
    return chart,support,None,latitudes


def _sphere_coordinates(relative,frame):
    x,y,z=(relative.dot(axis) for axis in frame)
    horizontal=math.hypot(x,y)
    return math.atan2(y,x),math.atan2(z,horizontal),horizontal


def _angular_role(point,center,radius,frame,longitudes,latitudes,angular_error):
    u,v,horizontal=_sphere_coordinates(point-center,frame)
    lower,upper=latitudes
    if v<lower-angular_error or v>upper+angular_error:
        return None
    if horizontal<=radius*angular_error and abs(abs(v)-math.pi/2.)<=angular_error:
        return 'north-pole' if v>0. else 'south-pole'
    roles=[]
    if longitudes is not None:
        low,high=longitudes
        offset=(u-low)%math.tau
        if offset>math.tau-angular_error:
            offset=0.
        width=high-low
        if offset>width+angular_error:
            return None
        if offset<=angular_error:
            roles.append('first-meridian')
        elif abs(offset-width)<=angular_error:
            roles.append('last-meridian')
    if abs(v-lower)<=angular_error:
        roles.append('first-latitude')
    elif abs(v-upper)<=angular_error:
        roles.append('last-latitude')
    return '/'.join(roles) or ('sector-interior' if longitudes else 'sphere-interior')


def forward_spherical_point(source,direction,face,*,sector=False):
    if native_datum_source_point(source) is None:
        raise ValueError('Choose a finite standalone point for the spherical projection.')
    vector,_=_ray_frame(direction)
    unit=cad.Vector(*vector)
    chart,support,longitudes,latitudes=_domain(face,sector)
    center,radius=support.center,support.base_radius
    relative=source-center
    world=max(1.,radius,relative.length,*map(abs,center),*map(abs,source))
    if world>_LIMIT_MM:
        raise ValueError('The selected point is outside the certified spherical projection range.')
    allowance=max(1.e-10,128.*math.ulp(world))
    impact=relative.cross(unit).length
    if impact>radius+allowance:
        raise ValueError(_NO_HIT)
    if radius-impact<=allowance:
        raise ValueError(_TANGENT)
    end=-relative.dot(unit)
    offset=math.sqrt((radius+impact)*(radius-impact))
    position=chart.Sphere().Position()
    frame=tuple(cad.Vector(item.Coord()) for item in (
        position.XDirection(),position.YDirection(),position.Direction()))
    angular_error=allowance/radius
    for distance in (end-offset,end+offset):
        if distance<=allowance:
            continue
        point=source+unit*distance
        role=_angular_role(point,center,radius,frame,longitudes,latitudes,angular_error)
        if role is None:
            continue
        error=abs((point-center).length-radius)
        witness=face.distance_to(cad.Vertex(*point))
        if not all(map(math.isfinite,(distance,error,witness))) or max(error,witness)>_FACE_TOLERANCE:
            raise ValueError(_WITNESS)
        return SphericalRayFoot(point,distance,role)
    raise ValueError(_NO_HIT)


SPHERICAL_RAY_ARCHIVE = 807
SPHERICAL_RAY_MODES = (
    'along_sphere_named_point','along_sphere_datum_point',
    'along_spherical_sector_named_point','along_spherical_sector_datum_point',
    'along_axis_sphere_named_point','along_axis_sphere_datum_point',
    'along_axis_spherical_sector_named_point','along_axis_spherical_sector_datum_point',
)
