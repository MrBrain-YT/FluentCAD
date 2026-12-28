"""World forward roots and native angular/axial membership for cylindrical and conical faces."""
from dataclasses import dataclass
import math

import build123d as cad

from UI.model.sketch_planar_point_projection import native_datum_source_point
from UI.model.sketch_rational_surface_ray import _ray_frame


_LIMIT_MM = 100_000.
_FACE_TOLERANCE = 2.e-7


@dataclass(frozen=True)
class AxialRayFoot:
    point: cad.Vector
    distance: float
    angular: str
    axial: str

    @property
    def role(self):
        return f'{self.angular}-{self.axial}'


def axial_ray_frame(source,direction,position,*,limit_values):
    if native_datum_source_point(source) is None:
        raise ValueError('Choose a finite standalone point for the axial surface projection.')
    unit=cad.Vector(*_ray_frame(direction)[0])
    center=cad.Vector(position.Location().Coord())
    axes=tuple(cad.Vector(item.Coord()) for item in (
        position.XDirection(),position.YDirection(),position.Direction()))
    relative=source-center
    world=max(1.,relative.length,*map(abs,source),*map(abs,center),*map(abs,limit_values))
    if not math.isfinite(world) or world>_LIMIT_MM:
        raise ValueError('The selected point is outside the certified axial surface projection range.')
    contacts=tuple(relative.dot(axis) for axis in axes)
    components=tuple(unit.dot(axis) for axis in axes)
    return unit,contacts,components,max(1.e-10,128.*math.ulp(world))


def axial_root_at_face(face,source,unit,native,*,coords,direction,stations,full,roots,slope_cos,radial_at,tolerance,labels,trim_contact=None):
    lo_u,hi_u,lo_v,hi_v=stations
    for distance in sorted(roots):
        if not math.isfinite(distance) or distance<=tolerance or distance>4.*_LIMIT_MM:
            continue
        x,y,z=(p+distance*d for p,d in zip(coords,direction,strict=True))
        v=z/slope_cos
        if v<lo_v-tolerance or v>hi_v+tolerance:
            continue
        radial=radial_at(v)
        if radial<=tolerance:
            continue
        r_error=abs(math.hypot(x,y)-radial)
        if not math.isfinite(r_error) or r_error>_FACE_TOLERANCE*.2:
            raise ValueError('The ray root does not satisfy the original analytic side.')
        eps_u=tolerance/radial
        offset=(math.atan2(y,x)-lo_u)%math.tau
        if offset>math.tau-eps_u:
            offset=0.
        width=hi_u-lo_u
        if not full and offset>width+eps_u:
            continue
        angular='interior'
        if not full:
            if offset<=eps_u:
                angular='start-side'
            elif abs(offset-width)<=eps_u:
                angular='end-side'
        axial=labels[0] if abs(v-lo_v)<=tolerance else labels[2] if abs(v-hi_v)<=tolerance else labels[1]
        u=lo_u+offset
        if trim_contact is not None:
            contact=trim_contact(u,v,eps_u,tolerance,(angular,axial))
            if contact is None:
                continue
            angular,axial=contact
        point=source+unit*distance
        native_point=cad.Vector(native.Value(u,v).Coord())
        report=face.distance_to(cad.Vertex(*point))
        if (not math.isfinite(report) or report>_FACE_TOLERANCE
                or (point-native_point).length>_FACE_TOLERANCE*.2):
            raise ValueError('Could not verify the ray root on the original axial surface face.')
        return AxialRayFoot(point,distance,angular,axial)
    raise ValueError('The forward ray misses the retained axial surface face.')
