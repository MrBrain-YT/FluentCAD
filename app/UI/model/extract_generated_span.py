"""Non-destructive extraction from reviewed authored Loft or Extrude shell spans."""
from UI.model.extract_solid_face import independent_exact_face
from UI.model.axial_surface_range import AXIAL_SURFACE_RANGE_KIND
from UI.model.axial_surface_offset import AXIAL_SURFACE_OFFSET_KIND
from UI.model.ruled_surface_loft import RULED_LOFT_KIND
from UI.model.shell_region_bookmark import is_extrusion_span_id, is_loft_span_id
from UI.model.surface_body import EXTRACT_GENERATED_SPAN_KIND, EXTRUDE_SURFACE_KIND, SewnSurfaceBody, SurfaceBody
from UI.model.surface_body_pattern import SURFACE_PATTERN_KIND

EXTRACT_GENERATED_SPAN_ARCHIVE = 470


def extract_span_id(settings):
    if not isinstance(settings, dict) or set(settings) != {'span'}:
        raise ValueError('Choose one authored shell span.')
    span = settings['span']
    if not (is_loft_span_id(span) or is_extrusion_span_id(span)):
        raise ValueError('Choose one authored shell span.')
    return span


def generated_span_faces(body):
    if (not isinstance(body, SewnSurfaceBody) or body.source_ids or body.seam_gap_mm is not None
            or body.shell.wrapped.Closed() or not body.shell.is_valid
            or not 2 <= len(body.source_faces) <= 48):
        raise ValueError('This command needs an open shell with exact authored spans.')
    slots = body.region_face_ids
    loft = body.operation in (RULED_LOFT_KIND, SURFACE_PATTERN_KIND) and all(map(is_loft_span_id, slots))
    extrusion = body.operation in (EXTRUDE_SURFACE_KIND, SURFACE_PATTERN_KIND, AXIAL_SURFACE_RANGE_KIND, AXIAL_SURFACE_OFFSET_KIND) and all(map(is_extrusion_span_id, slots))
    natives = tuple(body.shell.faces())
    if (not (loft or extrusion) or len(slots) != len(set(slots)) or len(slots) != len(body.source_faces)
            or len(slots) != len(natives)):
        raise ValueError('This command needs an open shell with exact authored spans.')
    matched = {}
    for key, original in zip(slots, body.source_faces, strict=True):
        indices = [index for index, candidate in enumerate(natives) if candidate.is_same(original)]
        if len(indices) != 1 or indices[0] in matched:
            raise ValueError('Could not identify the exact authored shell span.')
        matched[indices[0]] = key
    by_key = {key: natives[index] for index, key in matched.items()}
    return tuple((key, by_key[key]) for key in slots)


def extract_generated_surface_span(body, settings):
    key = extract_span_id(settings)
    natives = dict(generated_span_faces(body))
    if key not in natives:
        raise ValueError('The selected authored shell span is no longer available.')
    return SurfaceBody(independent_exact_face(natives[key]), EXTRACT_GENERATED_SPAN_KIND)
