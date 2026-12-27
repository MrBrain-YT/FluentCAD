"""Forward point projection on positive-weight native Bézier faces and subtrims."""
from OCP.Standard import Standard_Failure

from UI.model.sketch_bezier_point_projection import _UNIT_BOX
from UI.model.sketch_rational_bezier_point_projection import rational_bezier_point_domain,rectangular_rational_bezier_point_domain
from UI.model.sketch_rational_surface_ray import RayWitnessPolicy,certified_surface_ray


_POLICY = RayWitnessPolicy(
    'Could not certify a single forward intersection for this weighted Bézier direction.',
    'The forward ray has no verified hit on the retained Bézier face.',
    'Could not verify the forward intersection on the original weighted Bézier face.',
    'rational-bezier-ray-interior',
)


def forward_rational_bezier_point(source,direction,face,*,subtrim=False):
    try:
        if subtrim:
            chart,poles,weights,bounds=rectangular_rational_bezier_point_domain(face)
        else:
            chart,poles,weights=rational_bezier_point_domain(face)
            bounds=_UNIT_BOX
        return certified_surface_ray(source,direction,face,chart,bounds,(),((bounds,poles,weights),),_POLICY)
    except Standard_Failure as error:
        raise ValueError(_POLICY.witness) from error


RATIONAL_BEZIER_RAY_ARCHIVE = 806
RATIONAL_BEZIER_RAY_MODES = (
    'along_rational_bezier_named_point','along_rational_bezier_datum_point',
    'along_trimmed_rational_bezier_named_point','along_trimmed_rational_bezier_datum_point',
    'along_axis_rational_bezier_named_point','along_axis_rational_bezier_datum_point',
    'along_axis_trimmed_rational_bezier_named_point','along_axis_trimmed_rational_bezier_datum_point',
)
