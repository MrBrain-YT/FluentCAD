"""First forward root on a certified truncated cone without apex or extensions."""
import math

from OCP.BRepAdaptor import BRepAdaptor_Surface

from UI.model.conical_surface_offset import conical_sector
from UI.model.sketch_axial_ray_geometry import axial_ray_frame,axial_root_at_face
from UI.model.sketch_conical_opening_point import conical_opening_support, conical_two_opening_support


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


def _forward_conical_on_domain(source, direction, face, cone, native, *, full, sector, trim_contact=None):
    if sector is not None and sector == full:
        raise ValueError('The axial ray target no longer has the reviewed periodic or sector trim.')
    stations = (native.FirstUParameter(), native.LastUParameter(), native.FirstVParameter(), native.LastVParameter())
    radius=cone.RefRadius()
    semi=cone.SemiAngle()
    sine,cosine=math.sin(semi),math.cos(semi)
    unit,coords,components,tolerance=axial_ray_frame(source,direction,cone.Position(),
                                                    limit_values=(*stations,radius,*(radius+v*sine for v in stations[2:])))
    roots=_generator_roots(coords,components,radius,math.tan(semi),tolerance)
    return axial_root_at_face(face,source,unit,native,coords=coords,direction=components,
                            stations=stations,full=full,roots=roots,slope_cos=cosine,
                            radial_at=lambda v:radius+v*sine,tolerance=tolerance,
                            labels=('first-rim','interior','last-rim'),trim_contact=trim_contact)


def forward_conical_point(source,direction,face,*,sector=None):
    cone, _, _, _, full, _ = conical_sector(face)
    native = BRepAdaptor_Surface(face.wrapped, True)
    return _forward_conical_on_domain(source,direction,face,cone,native,full=full,sector=sector)


def _ray_with_openings(source, direction, face, native, cone, full, sector, windows):
    def retained_contact(u, v, epsilon_u, epsilon_v, outer_roles):
        current = outer_roles
        for window in windows:
            result = window.ray_contact(u, v, epsilon_u, epsilon_v, outer_roles)
            if result is None:
                return None
            if result != outer_roles:
                current = result
        angular, rim = current
        # A verified aperture cannot straddle an exterior rim. Map the
        # shared UV window vocabulary to the actual conical station roles.
        if rim == 'middle':
            rim = 'interior'
        elif rim == 'opening-bottom':
            rim = 'opening-first-rim'
        elif rim == 'opening-top':
            rim = 'opening-last-rim'
        return angular, rim

    return _forward_conical_on_domain(source,direction,face,cone,native,full=full,sector=sector,
                                      trim_contact=retained_contact)


def forward_conical_opening_point(source,direction,face,*,sector=None):
    """First transverse forward intersection on retained conical material, not the nearest rim."""
    _, native, cone, full, window = conical_opening_support(face)
    return _ray_with_openings(source,direction,face,native,cone,full,sector,(window,))


def forward_conical_two_opening_point(source,direction,face,*,sector=None):
    _, native, cone, full, windows = conical_two_opening_support(face)
    return _ray_with_openings(source,direction,face,native,cone,full,sector,windows)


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


CONICAL_OPENING_RAY_ARCHIVE = 825
CONICAL_OPENING_RAY_MODES = (
    'along_conical_opening_periodic_named_point',
    'along_conical_opening_periodic_datum_point',
    'along_conical_opening_sector_named_point',
    'along_conical_opening_sector_datum_point',
    'along_axis_conical_opening_periodic_named_point',
    'along_axis_conical_opening_periodic_datum_point',
    'along_axis_conical_opening_sector_named_point',
    'along_axis_conical_opening_sector_datum_point',
)


CONICAL_TWO_OPENING_RAY_MODES = (
    'along_conical_two_opening_periodic_named_point',
    'along_conical_two_opening_periodic_datum_point',
    'along_conical_two_opening_sector_named_point',
    'along_conical_two_opening_sector_datum_point',
    'along_axis_conical_two_opening_periodic_named_point',
    'along_axis_conical_two_opening_periodic_datum_point',
    'along_axis_conical_two_opening_sector_named_point',
    'along_axis_conical_two_opening_sector_datum_point',
)
