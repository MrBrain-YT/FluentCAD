"""Body-local donors for a directed angularly clamped circular projection."""
from OCP.BRepAdaptor import BRepAdaptor_Surface
import build123d as cad

from UI.model.native_section_owner_references import donor_index, pin_edge, reference_kind
from UI.model.sketch_trimmed_round_closest import closest_angular_clamped_cylinder_arc


CYLINDER_ARC_CLAMP_MODE = 'closest_pinned_cylinder_arc_clamp'
CYLINDER_ARC_CLAMP_ARCHIVE = 874
CYLINDER_ARC_CLAMP_WITNESS = 'cylinder_arc_clamp_witness'
CLAMP_DONOR_LOST = 'The angular projection no longer reaches its original cylindrical trim edges.'
_SIDES = ('lower', 'upper')
_TOL = 1.e-6


def _donor_roles(ends, rim):
    return ({f'angle-{side}' for side in ends if side is not None}
            | ({f'rim-{rim}'} if rim is not None else set()))


def validate_cylinder_arc_clamp_witness(link):
    saved = link.get(CYLINDER_ARC_CLAMP_WITNESS)
    face = link.get('target_face')
    if (type(saved) is not dict or set(saved) != {'angular_ends', 'axial_rim', 'donors'}
            or type(ends := saved['angular_ends']) is not list or len(ends) != 2 or ends[0] == ends[1]
            or any(side is not None and side not in _SIDES for side in ends)
            or (rim := saved['axial_rim']) is not None and rim not in _SIDES
            or type(donors := saved['donors']) is not dict or donors.keys() != _donor_roles(ends, rim)
            or type(face) is not dict or face.get('kind') != 'face' or face.get('version') != 3
            or face.get('body_frame') is not True or face.get('track_survivors') is not False
            or not isinstance(face.get('body_id'), str) or not isinstance(face.get('feature_id'), str)
            or reference_kind(face) != 'CYLINDER'):
        raise ValueError('A pinned cylindrical arc needs its original directed sector trim witnesses.')
    for role, record in donors.items():
        if (type(record) is not dict or record.get('kind') != 'edge' or record.get('version') != 3
                or record.get('track_survivors') is not False or record.get('body_frame') is not True
                or record.get('feature_id') != face['feature_id'] or record.get('body_id') != face['body_id']
                or reference_kind(record) != ('LINE' if role.startswith('angle-') else 'CIRCLE')):
            raise ValueError('An original cylindrical trim witness does not belong to its named face body.')


def _trim_donors(path, face):
    """Match complete finite generator/rim geometry, not an ordinal or corner alone."""
    return cylindrical_trim_donors(face, _donor_roles(path.angular_ends, path.axial_rim))


def cylindrical_trim_donors(face, roles):
    surface = BRepAdaptor_Surface(face.wrapped, True)
    low, high = surface.FirstUParameter(), surface.LastUParameter()
    bottom, top = surface.FirstVParameter(), surface.LastVParameter()
    candidates = tuple(face.edges())
    output = {}
    for role in sorted(roles):
        angle, side = role.split('-')
        generator = angle == 'angle'
        upper = side == 'upper'
        u, v = (high if upper else low), (top if upper else bottom)
        stations = ((u, bottom + f * (top - bottom)) if generator else (low + f * (high - low), v)
                    for f in (0., .19, .5, .81, 1.))
        points = tuple(cad.Vertex(*surface.Value(a, b).Coord()) for a, b in stations)
        geometry = cad.GeomType.LINE if generator else cad.GeomType.CIRCLE
        matches = [edge for edge in candidates if edge.geom_type == geometry
                   and all(edge.distance_to(probe) <= _TOL for probe in points)]
        if len(matches) != 1:
            raise ValueError(CLAMP_DONOR_LOST)
        output[role] = matches[0]
    return output


def pin_cylinder_arc_clamp(path, face, owner, shape, names):
    return {'angular_ends': list(path.angular_ends), 'axial_rim': path.axial_rim,
            'donors': {role: pin_edge(edge, owner, shape, names)
                       for role, edge in _trim_donors(path, face).items()}}


def replay_cylinder_arc_clamp(link, source, face, shape, names):
    path = closest_angular_clamped_cylinder_arc(source, face)
    saved = link[CYLINDER_ARC_CLAMP_WITNESS]
    if list(path.angular_ends) != saved['angular_ends'] or path.axial_rim != saved['axial_rim']:
        raise ValueError(CLAMP_DONOR_LOST)
    geometry = _trim_donors(path, face)
    native = tuple(shape.edges())
    for role, reference in saved['donors'].items():
        index = donor_index(reference, shape, names)
        if not 0 <= index < len(native) or not geometry[role].is_same(native[index]):
            raise ValueError(CLAMP_DONOR_LOST)
    return path.edge
