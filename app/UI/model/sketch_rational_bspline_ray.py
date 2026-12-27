"""Forward ray feet on globally graph-like weighted native B-spline supports."""
import build123d as cad
from OCP.Standard import Standard_Failure

from UI.model.sketch_rational_surface_ray import RayWitnessPolicy, certified_surface_ray
from UI.model.sketch_rational_bspline_point_projection import (
    _covered_patches, _knot_domain, _opened_domain, _verified_patch_nets,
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


def valid_ray_opening_count(mode,value):
    trimmed = mode in (*RATIONAL_BSPLINE_RAY_VECTOR_MODES[2:],*RATIONAL_BSPLINE_RAY_AXIS_MODES[2:])
    return type(value) is int and 0<=value<=(2 if trimmed else 4)


def _projection_domain(face,subtrim):
    count = len(face.inner_wires()) if isinstance(face,cad.Face) else 0
    if count == 0:
        chart,domain = _knot_domain(face,subtrim=subtrim)
        return chart,domain,()
    if count > (2 if subtrim else 4):
        raise ValueError(_NO_CERTIFICATE)
    return _opened_domain(face,count,subtrim=subtrim)


def forward_rational_bspline_point(source,direction,face,*,subtrim=False,expected_openings=None):
    try:
        chart,domain,holes = _projection_domain(face,subtrim)
        if expected_openings is not None and len(holes)!=expected_openings:
            raise ValueError('The directed B-spline support no longer has the reviewed number of openings.')
        patches = _covered_patches(tuple(_patches(chart)),domain)
        nets = ((bounds,*_verified_patch_nets(chart,patch,bounds)) for patch,bounds in patches)
        return certified_surface_ray(source,direction,face,chart,domain,holes,nets,_POLICY)
    except Standard_Failure as error:
        raise ValueError(_POLICY.witness) from error
