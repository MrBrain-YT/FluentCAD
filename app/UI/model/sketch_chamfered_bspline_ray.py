"""Unique forward projection with the finite original spline chamfer retained."""
import numpy as np
from OCP.Standard import Standard_Failure

from UI.model.sketch_chamfered_bspline_point_projection import (
    _DOMAIN, _OPENED_DOMAIN, _OPENED_LOST, _opened_chamfer_geometry, _opened_trim_record,
    _trim_half_plane, _trim_record,
)
from UI.model.sketch_rational_bspline_point_projection import (
    _covered_patches, _point_chart, _verified_patch_nets,
)
from UI.model.sketch_rational_surface_ray import RayWitnessPolicy, certified_surface_ray
from UI.model.weighted_spline_chart import _patches


CHAMFERED_BSPLINE_RAY_NAMED = 'along_chamfered_rational_bspline_named_point'
CHAMFERED_BSPLINE_RAY_DATUM = 'along_chamfered_rational_bspline_datum_point'
CHAMFERED_BSPLINE_RAY_AXIS_NAMED = 'along_axis_chamfered_rational_bspline_named_point'
CHAMFERED_BSPLINE_RAY_AXIS_DATUM = 'along_axis_chamfered_rational_bspline_datum_point'
CHAMFERED_BSPLINE_RAY_VECTOR_MODES = (CHAMFERED_BSPLINE_RAY_NAMED, CHAMFERED_BSPLINE_RAY_DATUM)
CHAMFERED_BSPLINE_RAY_AXIS_MODES = (CHAMFERED_BSPLINE_RAY_AXIS_NAMED, CHAMFERED_BSPLINE_RAY_AXIS_DATUM)
CHAMFERED_BSPLINE_RAY_MODES = (*CHAMFERED_BSPLINE_RAY_VECTOR_MODES, *CHAMFERED_BSPLINE_RAY_AXIS_MODES)
CHAMFERED_BSPLINE_RAY_ARCHIVE = 843
CHAMFERED_BSPLINE_RAY_AXIS_ARCHIVE = 844
OPENED_CHAMFERED_BSPLINE_RAY_NAMED = 'along_opened_chamfered_bspline_named_point'
OPENED_CHAMFERED_BSPLINE_RAY_DATUM = 'along_opened_chamfered_bspline_datum_point'
OPENED_CHAMFERED_BSPLINE_RAY_AXIS_NAMED = 'along_axis_opened_chamfered_bspline_named_point'
OPENED_CHAMFERED_BSPLINE_RAY_AXIS_DATUM = 'along_axis_opened_chamfered_bspline_datum_point'
OPENED_CHAMFERED_BSPLINE_RAY_VECTOR_MODES = (OPENED_CHAMFERED_BSPLINE_RAY_NAMED, OPENED_CHAMFERED_BSPLINE_RAY_DATUM)
OPENED_CHAMFERED_BSPLINE_RAY_AXIS_MODES = (OPENED_CHAMFERED_BSPLINE_RAY_AXIS_NAMED, OPENED_CHAMFERED_BSPLINE_RAY_AXIS_DATUM)
OPENED_CHAMFERED_BSPLINE_RAY_MODES = (*OPENED_CHAMFERED_BSPLINE_RAY_VECTOR_MODES, *OPENED_CHAMFERED_BSPLINE_RAY_AXIS_MODES)
OPENED_CHAMFERED_BSPLINE_RAY_ARCHIVE = 847
OPENED_CHAMFERED_BSPLINE_RAY_AXIS_ARCHIVE = 848


_POLICY = RayWitnessPolicy(
    'Could not certify a single forward intersection for the chamfered B-spline direction.',
    'The forward ray has no verified hit on the retained chamfered B-spline face.',
    'Could not verify the forward intersection on the original chamfered B-spline face.',
    'chamfered-rational-bspline-ray-interior',
)


def _forward_on_chamfer(source,direction,face,*,opened,expected):
    try:
        chart = _point_chart(face, _OPENED_DOMAIN if opened else _DOMAIN)
        if opened:
            outer, diagonal, material, hole = _opened_chamfer_geometry(face,chart)
            if expected is not None and _opened_trim_record(chart,outer,diagonal,hole) != expected:
                raise ValueError(_OPENED_LOST)
            holes = (hole,)
        else:
            outer, diagonal, material = _trim_half_plane(face, chart)
            if expected is not None and _trim_record(chart,outer,diagonal) != expected:
                raise ValueError('Keep the original outer chamfer of the weighted B-spline face.')
            holes = ()
        roundoff = 64.*np.finfo(float).eps*max(1., *map(abs, outer))

        def outer_role(uv):
            distance = material(uv)
            if (distance < -roundoff or any(a+roundoff < uv[0] < b-roundoff
                                            and c+roundoff < uv[1] < d-roundoff for a,b,c,d in holes)):
                return None
            return 'outer-chamfer' if abs(distance) <= roundoff else ''

        # The injectivity proof deliberately includes the entire
        # rectangular knot cover so even a chord through the clipped
        # portion cannot conceal a competing UV solution. The hit still
        # comes only from the original BREP and the physical half-plane.
        patches = _covered_patches(_patches(chart), outer)
        nets = ((bounds, *_verified_patch_nets(chart, patch, bounds)) for patch, bounds in patches)
        return certified_surface_ray(source, direction, face, chart, outer, holes, nets, _POLICY,
                                     outer_role=outer_role)
    except Standard_Failure as exc:
        raise ValueError(_POLICY.witness) from exc

def forward_chamfered_rational_bspline_point(source, direction, face, *, expected=None):
    """Trace a true ray on the retained face, never its rectangular extension."""
    return _forward_on_chamfer(source,direction,face,opened=False,expected=expected)


def forward_opened_chamfered_bspline_point(source,direction,face,*,expected=None):
    """Intersect the actual finite chamfer and independently reviewed hole."""
    return _forward_on_chamfer(source,direction,face,opened=True,expected=expected)
