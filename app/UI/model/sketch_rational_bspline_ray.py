"""Forward ray feet on globally graph-like weighted native B-spline supports."""
import build123d as cad
from OCP.Standard import Standard_Failure

from UI.model.sketch_rational_surface_ray import RayWitnessPolicy, certified_surface_ray
from UI.model.sketch_rational_bspline_point_projection import (
    _covered_patches, _knot_domain, _opened_domain, _verified_patch_nets,
    multi_opened_rectangular_rational_bspline_point_domain,
)
from UI.model.weighted_spline_chart import _patches


_POLICY = RayWitnessPolicy(
    'Could not certify a single forward intersection for this weighted B-spline direction.',
    'The forward ray has no verified hit on the retained B-spline face.',
    'Could not verify the forward intersection on the original weighted B-spline face.',
    'rational-bspline-ray-interior',
)

RATIONAL_BSPLINE_RAY_NAMED = 'along_rational_bspline_named_point'
RATIONAL_BSPLINE_RAY_DATUM = 'along_rational_bspline_datum_point'
RATIONAL_BSPLINE_RAY_TRIMMED_NAMED = 'along_trimmed_rational_bspline_named_point'
RATIONAL_BSPLINE_RAY_TRIMMED_DATUM = 'along_trimmed_rational_bspline_datum_point'
RATIONAL_BSPLINE_RAY_VECTOR_MODES = (
    RATIONAL_BSPLINE_RAY_NAMED, RATIONAL_BSPLINE_RAY_DATUM,
    RATIONAL_BSPLINE_RAY_TRIMMED_NAMED, RATIONAL_BSPLINE_RAY_TRIMMED_DATUM,
)
RATIONAL_BSPLINE_RAY_AXIS_NAMED = 'along_axis_rational_bspline_named_point'
RATIONAL_BSPLINE_RAY_AXIS_DATUM = 'along_axis_rational_bspline_datum_point'
RATIONAL_BSPLINE_RAY_AXIS_TRIMMED_NAMED = 'along_axis_trimmed_rational_bspline_named_point'
RATIONAL_BSPLINE_RAY_AXIS_TRIMMED_DATUM = 'along_axis_trimmed_rational_bspline_datum_point'
RATIONAL_BSPLINE_RAY_AXIS_MODES = (
    RATIONAL_BSPLINE_RAY_AXIS_NAMED,RATIONAL_BSPLINE_RAY_AXIS_DATUM,
    RATIONAL_BSPLINE_RAY_AXIS_TRIMMED_NAMED,RATIONAL_BSPLINE_RAY_AXIS_TRIMMED_DATUM,
)
RATIONAL_BSPLINE_RAY_MODES = (*RATIONAL_BSPLINE_RAY_VECTOR_MODES,*RATIONAL_BSPLINE_RAY_AXIS_MODES)
RATIONAL_BSPLINE_RAY_ARCHIVE = 804
RATIONAL_BSPLINE_RAY_AXIS_ARCHIVE = 805
RATIONAL_BSPLINE_RAY_OPENINGS = 'rational_bspline_ray_openings'

MULTI_RECTANGULAR_BSPLINE_RAY_NAMED = 'along_multi_opened_rectangular_rational_bspline_named_point'
MULTI_RECTANGULAR_BSPLINE_RAY_DATUM = 'along_multi_opened_rectangular_rational_bspline_datum_point'
MULTI_RECTANGULAR_BSPLINE_RAY_AXIS_NAMED = 'along_axis_multi_opened_rectangular_rational_bspline_named_point'
MULTI_RECTANGULAR_BSPLINE_RAY_AXIS_DATUM = 'along_axis_multi_opened_rectangular_rational_bspline_datum_point'
MULTI_RECTANGULAR_BSPLINE_RAY_VECTOR_MODES = (
    MULTI_RECTANGULAR_BSPLINE_RAY_NAMED,MULTI_RECTANGULAR_BSPLINE_RAY_DATUM,
)
MULTI_RECTANGULAR_BSPLINE_RAY_AXIS_MODES = (
    MULTI_RECTANGULAR_BSPLINE_RAY_AXIS_NAMED,MULTI_RECTANGULAR_BSPLINE_RAY_AXIS_DATUM,
)
MULTI_RECTANGULAR_BSPLINE_RAY_MODES = (
    *MULTI_RECTANGULAR_BSPLINE_RAY_VECTOR_MODES,*MULTI_RECTANGULAR_BSPLINE_RAY_AXIS_MODES,
)
MULTI_RECTANGULAR_BSPLINE_RAY_ARCHIVE = 835
MULTI_RECTANGULAR_BSPLINE_RAY_AXIS_ARCHIVE = 836


def valid_ray_opening_count(mode,value):
    if type(value) is not int:
        return False
    if mode in MULTI_RECTANGULAR_BSPLINE_RAY_MODES:
        return value in (3,4)
    if mode not in RATIONAL_BSPLINE_RAY_MODES:
        return False
    trimmed = mode in (*RATIONAL_BSPLINE_RAY_VECTOR_MODES[2:],*RATIONAL_BSPLINE_RAY_AXIS_MODES[2:])
    return 0<=value<=(2 if trimmed else 4)


def _projection_domain(face,subtrim):
    count = len(face.inner_wires()) if isinstance(face,cad.Face) else 0
    if count == 0:
        chart,domain = _knot_domain(face,subtrim=subtrim)
        return chart,domain,()
    if count > (2 if subtrim else 4):
        raise ValueError('This weighted B-spline ray mode does not allow that opening count.')
    return _opened_domain(face,count,subtrim=subtrim)


def _forward_on_domain(source,direction,face,chart,domain,holes,expected_openings):
    if expected_openings is not None and len(holes) != expected_openings:
        raise ValueError('The directed B-spline support no longer has the reviewed number of openings.')
    patches = _covered_patches(tuple(_patches(chart)),domain)
    nets = ((bounds,*_verified_patch_nets(chart,patch,bounds)) for patch,bounds in patches)
    return certified_surface_ray(source,direction,face,chart,domain,holes,nets,_POLICY)


def forward_rational_bspline_point(source,direction,face,*,subtrim=False,expected_openings=None):
    try:
        chart,domain,holes = _projection_domain(face,subtrim)
        return _forward_on_domain(source,direction,face,chart,domain,holes,expected_openings)
    except Standard_Failure as error:
        raise ValueError(_POLICY.witness) from error


def forward_multi_opened_rectangular_rational_bspline_point(source,direction,face,*,expected_openings=None):
    """Trace a true forward ray on a proper native trim with three or four holes."""
    if expected_openings is not None and (type(expected_openings) is not int or expected_openings not in (3,4)):
        raise ValueError('Choose a reviewed count of three or four B-spline openings.')
    try:
        chart,domain,holes = multi_opened_rectangular_rational_bspline_point_domain(face)
        return _forward_on_domain(source,direction,face,chart,domain,holes,expected_openings)
    except Standard_Failure as error:
        raise ValueError(_POLICY.witness) from error
