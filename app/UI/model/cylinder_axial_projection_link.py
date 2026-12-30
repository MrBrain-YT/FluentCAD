"""Original native rim identities for an axial-only subset of piecewise cylinder paths."""
from UI.model.cylinder_arc_clamp_link import cylindrical_trim_donors
from UI.model.native_section_owner_references import donor_index, pin_edge, reference_kind
from UI.model.sketch_cylinder_closest import closest_projection_across_cylinder_rims


CYLINDER_AXIAL_RIM_WITNESS = 'cylinder_axial_rim_witness'
CYLINDER_AXIAL_RIM_ARCHIVE = 876
AXIAL_RIMS_LOST = 'Restore the original directed cylindrical rim edges for this linked projection.'
_RECIPE_ERROR = 'A pinned axial projection needs its original cylindrical rim donors.'
_TO_GROUP = {'lower-rim': 'inside-bottom', 'side': 'inside-middle', 'upper-rim': 'inside-top'}
_TO_DONOR = {'inside-bottom': 'rim-lower', 'inside-top': 'rim-upper'}
_ORDERS = (
    ('inside-bottom', 'inside-middle'), ('inside-middle', 'inside-bottom'),
    ('inside-middle', 'inside-top'), ('inside-top', 'inside-middle'),
    ('inside-bottom', 'inside-middle', 'inside-top'), ('inside-top', 'inside-middle', 'inside-bottom'),
)


def validate_axial_rim_witness(link):
    saved = link.get(CYLINDER_AXIAL_RIM_WITNESS)
    face = link.get('target_face')
    if (type(saved) is not dict or set(saved) != {'donors'}
            or type(donors := saved['donors']) is not dict
            or type(roles := link.get('section_roles')) is not list or tuple(roles) not in _ORDERS
            or donors.keys() != {_TO_DONOR[role] for role in roles if role in _TO_DONOR}
            or link.get('section_topology') != [{'closed': False, 'types': [
                'BEZIER' if role == 'inside-middle' else 'CIRCLE' for role in roles]}]
            or type(face) is not dict or face.get('kind') != 'face' or face.get('version') != 3
            or face.get('body_frame') is not True or face.get('track_survivors') is not False
            or not isinstance(face.get('body_id'), str) or not isinstance(face.get('feature_id'), str)
            or reference_kind(face) != 'CYLINDER'):
        raise ValueError(_RECIPE_ERROR)
    for record in donors.values():
        if (type(record) is not dict or record.get('kind') != 'edge' or record.get('version') != 3
                or record.get('track_survivors') is not False or record.get('body_frame') is not True
                or record.get('feature_id') != face['feature_id'] or record.get('body_id') != face['body_id']
                or reference_kind(record) != 'CIRCLE'):
            raise ValueError(_RECIPE_ERROR)


def _live_rims(link, source, face):
    pieces = closest_projection_across_cylinder_rims(source, face)
    roles = tuple(_TO_GROUP[piece.role] for piece in pieces)
    if roles != tuple(link['section_roles']):
        raise ValueError(AXIAL_RIMS_LOST)
    return cylindrical_trim_donors(face, {_TO_DONOR[role] for role in roles if role in _TO_DONOR})


def pin_cylinder_axial_rims(link, source, face, target, names):
    donors = _live_rims(link, source, face)
    owner = link['target_face']
    return {'donors': {role: pin_edge(edge, owner, target, names) for role, edge in donors.items()}}


def prove_cylinder_axial_rims(link, source, face, target, names):
    validate_axial_rim_witness(link)
    donors = _live_rims(link, source, face)
    actual = tuple(target.edges())
    for role, witness in link[CYLINDER_AXIAL_RIM_WITNESS]['donors'].items():
        index = donor_index(witness, target, names)
        if not 0 <= index < len(actual) or not actual[index].is_same(donors[role]):
            raise ValueError(AXIAL_RIMS_LOST)
    return donors


def axial_rim_role(piece_role):
    return _TO_DONOR.get(piece_role)


def resolve_axial_rim_review(graph, link, roles):
    """Return original rim edges in path order, with no geometric substitute."""
    from UI.model.project_to_surface import named_surface_projection_lines, resolve_projection_face

    target_ref = link['target_face']
    feature, source_id = target_ref['feature_id'], link['source_id']
    if graph.link_issues.get(feature) or graph.link_issues.get(source_id):
        raise ValueError(AXIAL_RIMS_LOST)
    names = graph.body_names[feature]
    target = graph.results[feature]
    source = dict(named_surface_projection_lines(graph.results[source_id])).get(link['curve'])
    if source is None:
        raise ValueError(AXIAL_RIMS_LOST)
    face = resolve_projection_face(target_ref, target, names)
    donors = prove_cylinder_axial_rims(link, source, face, target, names)
    return tuple((role, donors[role]) for role in roles)
