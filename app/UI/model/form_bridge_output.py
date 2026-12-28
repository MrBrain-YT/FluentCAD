"""Publish the retained exact Form Bridge as an ordinary spline surface."""
import build123d as cad

from UI.model.form_bridge import FORM_BRIDGE_KIND
from UI.model.form_plane_output import copy_exact_form_face

FORM_BRIDGE_OUTPUT_KIND = 'form_bridge_surface_result'
FORM_BRIDGE_OUTPUT_ARCHIVE = 818


def build_form_bridge_output(source, args):
    from UI.model.surface_body import SurfaceBody

    if args:
        raise ValueError('The Form Bridge surface result does not take extra settings.')
    if (type(source) is not SurfaceBody or source.operation != FORM_BRIDGE_KIND
            or source.face.geom_type != cad.GeomType.BSPLINE or not source.face.is_valid
            or source.face.inner_wires() or len(source.face.edges())!=4):
        raise ValueError('Choose an earlier editable Form Bridge with one valid native spline face.')
    face=copy_exact_form_face(source.face,copy_error='Could not copy the exact Form Bridge face.',
                              match_error='Could not certify that the finished surface matches the Form Bridge.')
    return SurfaceBody(face,FORM_BRIDGE_OUTPUT_KIND)
