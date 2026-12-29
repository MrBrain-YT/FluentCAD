"""Publish an ordinary exact face of an already finished, checked Form chain."""

from UI.model.form_bridge_chain import FORM_BRIDGE_CHAIN_KIND
from UI.model.form_bridge_quilt import _chart_boundary_edges
from UI.model.form_plane_output import copy_exact_form_face


FORM_CHAIN_SURFACE_KIND = 'copy_form_chain_chart'
FORM_CHAIN_SURFACE_ARCHIVE = 867


def chain_chart_identity(args):
    if (not isinstance(args, dict) or set(args) != {'source_face_id'}
            or not isinstance(key := args['source_face_id'], str) or not 1 <= len(key) <= 128):
        raise ValueError('Choose one original chart identity of the finished Form chain.')
    return key


def copy_chain_chart(checked, member):
    """Copy the exact native face selected by authored ID, not explorer order."""
    from UI.model.surface_body import SewnSurfaceBody, SurfaceBody

    if (type(checked) is not SewnSurfaceBody or checked.operation != FORM_BRIDGE_CHAIN_KIND
            or checked.source_ids.count(member) != 1):
        raise ValueError('The selected original chart is no longer in this Form chain.')
    original = checked.source_faces[checked.source_ids.index(member)]
    face = copy_exact_form_face(
        original, copy_error='Could not copy the native Form chain chart.',
        match_error='The ordinary surface would change the native Form chain chart.')
    source_sides, copied_sides = _chart_boundary_edges(original), _chart_boundary_edges(face)
    for side, source_edge in source_sides.items():
        new = copied_sides[side]
        if (new.wrapped.IsPartner(source_edge.wrapped)
                or new.geom_type != source_edge.geom_type
                or abs(new.length - source_edge.length) > 1.e-9):
            raise ValueError('The ordinary surface would change the native Form chain chart.')
    return SurfaceBody(face, FORM_CHAIN_SURFACE_KIND)
