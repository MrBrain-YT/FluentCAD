"""Archived ownership of the outer ends of an exact plate-clipped section."""
from dataclasses import dataclass
from math import isfinite
from numbers import Real

import build123d as cad
from OCP.Standard import Standard_Failure

from UI.model.convex_surface_stitch import convex_planar_boundary

from UI.model.exact_cylinder_sector_plate_clipped import exact_plate_clipped_sector_window
from UI.model.geometry_references import make_reference, resolve_reference
from UI.model.sketch_cylindrical_opening_point import cylindrical_opening_support
from UI.model.surface_body import SurfaceBody

PLATE_CLIPPED_SECTOR_SECTION = 'intersection_exact_plate_clipped_sector_window'
PLATE_CLIPPED_SECTOR_ARCHIVE = 827
PLATE_END_OWNERS = 'section_plate_end_owners'
_SLOTS = ('start', 'end')
_TOL = 1.e-6


def plate_section_support_role(face, *, named_solid):
    """Recognize the two selectable roles without attempting a section."""
    try:
        if face.geom_type == cad.GeomType.CYLINDER:
            if len(face.inner_wires()) != 1:
                return None
            _, _, _, full, _ = cylindrical_opening_support(face)
            return None if full else 'sector'
        if face.geom_type == cad.GeomType.PLANE and named_solid:
            convex_planar_boundary(SurfaceBody(face))
            return 'plate'
    except (ValueError,RuntimeError,Standard_Failure):
        return None
    return None


def _native_kind(face_reference):
    local = face_reference.get('local', face_reference)
    return local.get('geometry') if isinstance(local, dict) else None


def _plate_reference(link):
    references = (link['source_face'], link['target_face'])
    if {_native_kind(ref) for ref in references} != {'CYLINDER', 'PLANE'}:
        raise ValueError('The plate-clipped section needs a cylindrical side and a planar plate.')
    plane = next(ref for ref in references if _native_kind(ref) == 'PLANE')
    if plane.get('version') != 3 or plane.get('body_frame') is not True:
        raise ValueError('A plate cut needs a planar face on a named solid body.')
    return plane


def _finite_point(point):
    return (isinstance(point, list) and len(point) == 3
            and all(isinstance(value, Real) and not isinstance(value, bool) and -1.e6 <= value <= 1.e6 and isfinite(value)
                    for value in point))


def validate_plate_end_owners(link):
    plate = _plate_reference(link)
    owners = link.get(PLATE_END_OWNERS)
    if not isinstance(owners, dict) or not owners or not owners.keys() <= set(_SLOTS):
        raise ValueError('Archive only the actual plate-owned start and end slots.')
    for reference in owners.values():
        if (not isinstance(reference, dict) or reference.get('version') != 3
                or reference.get('kind') != 'edge' or reference.get('body_frame') is not True
                or reference.get('track_survivors') is not False
                or any(reference.get(key) != plate[key] for key in ('feature_id', 'body_id'))):
            raise ValueError('A cut endpoint needs the strict native edge of the selected plate body.')
        local = reference.get('local')
        if (not isinstance(local, dict) or local.get('version') != 2 or local.get('geometry') != 'LINE'
                or local.get('kind') != 'edge' or local.get('feature_id') != plate['feature_id']
                or not _finite_point(local.get('center'))):
            raise ValueError('A plate edge needs an exact body-local straight-edge witness.')
        endpoints = local.get('vertices')
        if (not isinstance(endpoints, list) or len(endpoints) != 2
                or not all(_finite_point(point) for point in endpoints) or endpoints[0] == endpoints[1]):
            raise ValueError('A plate-edge witness needs two distinct finite vertices.')


def _pin_edge(edge, feature, shape, names):
    matches = [index for index, item in enumerate(shape.edges()) if item.is_same(edge)]
    if len(matches) != 1:
        raise ValueError('The plate edge is not uniquely available on the selected solid feature.')
    reference = make_reference(feature, shape, 'edge', matches[0], names, body_frame=True, tolerance=_TOL)
    reference['track_survivors'] = False
    if resolve_reference(reference, shape, feature, tolerance=_TOL, body_names=names) != matches[0]:
        raise ValueError('The plate edge could not be pinned exactly.')
    return reference


@dataclass(frozen=True, slots=True)
class PlateCutWitness:
    edge: cad.Edge
    endpoint: cad.Vector


def resolve_plate_cut_witness(graph, link, slot, arc):
    """Expose the actual owner on the original plate face, only at the given cut."""
    validate_plate_end_owners(link)
    if (slot not in link[PLATE_END_OWNERS] or not isinstance(arc,cad.Edge)
            or not arc.is_valid or arc.geom_type != cad.GeomType.ELLIPSE or arc.is_closed):
        raise ValueError('The selected branch has no verified cut on a plate edge.')
    face_ref = _plate_reference(link)
    feature = face_ref['feature_id']
    shape, names = graph.results.get(feature), graph.body_names.get(feature)
    if shape is None or names is None:
        raise ValueError('The selected plate body is no longer available for repair.')
    face = shape.faces()[resolve_reference(face_ref,shape,feature,tolerance=_TOL,body_names=names)]
    edge_ref = link[PLATE_END_OWNERS][slot]
    edge = shape.edges()[resolve_reference(edge_ref,shape,feature,tolerance=_TOL,body_names=names)]
    endpoint = arc.position_at(0. if slot == 'start' else 1.)
    if (face.geom_type != cad.GeomType.PLANE or edge.geom_type != cad.GeomType.LINE
            or sum(edge.is_same(candidate) for candidate in face.edges()) != 1
            or len(edge.vertices()) != 2 or not all(isfinite(x) for x in endpoint)
            or edge.distance_to(cad.Vertex(*endpoint)) > 2.*_TOL
            or any((endpoint-vertex.center()).length <= 4.*_TOL for vertex in edge.vertices())):
        raise ValueError('The selected branch has no verified cut on a plate edge.')
    return PlateCutWitness(edge,endpoint)


def _require_same_edge(expected, actual, shape, names):
    feature = expected['feature_id']
    try:
        index = resolve_reference(expected, shape, feature, tolerance=_TOL, body_names=names)
    except ValueError as exc:
        raise ValueError('The original native edge of the cutting plate is unresolved.') from exc
    if not shape.edges()[index].is_same(actual):
        raise ValueError('A different native plate edge would replace the reviewed cut endpoint.')


def plate_clipped_link_geometry(link, faces, operands, *, creating):
    plate = _plate_reference(link)
    shape, names = operands[int(plate is link['target_face'])]
    parts = exact_plate_clipped_sector_window(*faces)
    cuts = {part.clipped_end: part.plate_edge for part in parts if part.clipped_end is not None}
    roles = [part.role for part in parts]
    topology = [{'closed': False, 'types': ['ELLIPSE']} for part in parts]
    if creating:
        link[PLATE_END_OWNERS] = {slot: _pin_edge(edge, plate['feature_id'], shape, names)
                                 for slot, edge in cuts.items()}
        validate_plate_end_owners(link)
        link.update(section_roles=roles, section_topology=topology)
    else:
        owners = link[PLATE_END_OWNERS]
        if (cuts.keys() != owners.keys() or roles != link['section_roles']
                or topology != link['section_topology']):
            raise ValueError('The plate no longer owns the same directed endpoints of the three section arcs.')
        for slot, edge in cuts.items():
            _require_same_edge(owners[slot], edge, shape, names)

    from UI.model.sketch_links import LinkedSketchGeometry

    return LinkedSketchGeometry(tuple((f"{link['id']}:section:{i}:1", part.edge)
                                      for i, part in enumerate(parts, 1)), (), spatial=True)


def check_plate_section_repair(graph, original, replacement):
    """Review new endpoints; within a live plate body keep its actual native edges."""
    # Legacy Project links share the relink entry point but have no surface mode.
    if original.get('direction_mode') != PLATE_CLIPPED_SECTOR_SECTION:
        return
    validate_plate_end_owners(replacement)
    previous, proposed = original[PLATE_END_OWNERS], replacement[PLATE_END_OWNERS]
    if previous.keys() != proposed.keys():
        raise ValueError('Relink must retain the same plate-owned endpoint slots.')
    old_plate, new_plate = _plate_reference(original), _plate_reference(replacement)
    if old_plate['body_id'] != new_plate['body_id']:
        # An explicitly selected different body may supply new, independently
        # reviewed witnesses for the same directed endpoints.
        return
    feature = new_plate['feature_id']
    shape, names = graph.results.get(feature), graph.body_names.get(feature)
    if shape is None or names is None:
        raise ValueError('The selected plate body is no longer available for repair.')
    for slot, reference in proposed.items():
        index = resolve_reference(reference, shape, feature, tolerance=_TOL, body_names=names)
        old = previous[slot]
        if old['feature_id'] != feature:
            # A downstream rigid move can expose the same body under another
            # feature ID. The body-local witness must still match there.
            old = {**old, 'feature_id': feature, 'local': {**old['local'], 'feature_id': feature}}
        _require_same_edge(old, shape.edges()[index], shape, names)
