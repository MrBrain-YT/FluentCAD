"""Associative exact planar surface bodies, separate from B-rep solids."""

from dataclasses import dataclass
import math

import build123d as cad

from UI.model.geometry_references import make_reference, resolve_reference
from UI.model.body_visibility import resolve_solid_body_reference


SURFACE_KIND = 'offset_surface'
THICKEN_KIND = 'thicken_surface'
_MAX_OFFSET_MM = 1.e8


@dataclass(frozen=True)
class SurfaceBody:
    """A trimmed OCC face, intentionally not a solid result."""
    face: cad.Face


def planar_offset(face, distance):
    if (not isinstance(face, cad.Face) or face.geom_type != cad.GeomType.PLANE
            or not face.is_valid or face.area <= 0.):
        raise ValueError('Choose an unambiguous planar face.')
    if type(distance) not in (float, int) or not math.isfinite(distance) or abs(distance) > _MAX_OFFSET_MM:
        raise ValueError('The surface offset must be a finite distance within 100,000,000 mm.')
    # A planar offset is an exact translation of the complete face, including
    # all outer and inner wires. Never rebuild its boundary from triangulation.
    delta = face.normal_at() * distance
    return SurfaceBody(face.moved(cad.Pos(*tuple(delta))))


def planar_thicken(surface, thickness, symmetric=False):
    """Extrude the complete trimmed planar face into one exact OCC solid."""
    if not isinstance(surface, SurfaceBody) or surface.face.geom_type != cad.GeomType.PLANE:
        raise ValueError('Thicken requires a planar surface body.')
    if (type(thickness) not in (int, float) or not math.isfinite(thickness)
            or not 1.e-7 <= abs(thickness) <= _MAX_OFFSET_MM):
        raise ValueError('Thickness must be finite and non-zero.')
    if type(symmetric) is not bool or (symmetric and thickness < 0.):
        raise ValueError('Symmetric Thicken needs a positive total thickness.')
    face = surface.face
    if not face.is_valid or face.area <= 0.:
        raise ValueError('The source surface is invalid.')
    normal = face.normal_at()
    profile = face.moved(cad.Pos(*tuple(normal * (-.5 * thickness)))) if symmetric else face
    solid = cad.Solid.extrude(profile, normal * thickness)
    if (not solid.is_valid or len(solid.solids()) != 1 or solid.volume <= 0.
            or not math.isclose(solid.volume, face.area * abs(thickness), rel_tol=1.e-7, abs_tol=1.e-9)):
        raise ValueError('Thicken could not produce a valid solid with the requested thickness.')
    return solid


def thicken_cut_target(parameters):
    """Return the stable target lineage for an explicit Cut, or None for New Body."""
    common = {'base_id', 'thickness', 'symmetric'}
    if set(parameters) == common:
        return None
    target = parameters.get('target_body')
    if (set(parameters) != common | {'operation', 'target_body'}
            or parameters.get('operation') != 'cut' or not isinstance(target, str)
            or not 1 <= len(target) <= 4096 or not target.strip() or not target.isprintable()):
        raise ValueError('Thicken supports New Body or Cut of one identified body only.')
    return target


def cut_thickened_surface(tool, base, names, target):
    if base is None or not hasattr(base, 'solids') or not base.solids():
        raise ValueError('Thicken Cut requires one existing solid target.')
    originals = list(base.solids())
    # A missing/ambiguous lineage never falls back to an index, bounding
    # box, overlap, or different solid with a similar position.
    index = resolve_solid_body_reference(target, originals, names)
    stock = originals[index]
    cut = stock.cut(tool)
    results = (tuple(solid for shape in cut for solid in shape.solids()) if isinstance(cut, list)
               else tuple(cut.solids()) if cut is not None else ())
    if not results:
        raise ValueError('Thicken Cut would remove the entire target body.')
    if len(results) != 1:
        raise ValueError('Thicken Cut would split the target. Choose a cut that leaves one solid.')
    selected = results[0]
    old_volume, new_volume = stock.volume, selected.volume
    if not selected.is_valid or not math.isfinite(new_volume) or new_volume <= 1.e-9:
        raise ValueError('Thicken Cut does not leave a valid solid body.')
    if old_volume - new_volume <= max(1.e-9, old_volume * 1.e-10):
        raise ValueError('The thickened surface does not remove material from the target.')
    output = originals.copy()
    output[index] = selected
    result = cad.Part(output)
    if not result.is_valid:
        raise ValueError('Thicken Cut could not retain a valid solid model.')
    return result


def planar_face_reference(graph, face_index):
    source_id = graph.latest_solid_id
    solid = graph.latest_solid
    if (solid is None or type(face_index) is not int or not 0 <= face_index < len(faces := solid.faces())
            or faces[face_index].geom_type != cad.GeomType.PLANE):
        raise ValueError('Choose a planar face of a parametric solid.')
    reference = make_reference(source_id, solid, 'face', face_index, graph.body_names.get(source_id),
                               body_frame=True)
    if reference.get('version') != 3:
        raise ValueError('The selected face does not have a unique body identity.')
    return source_id, reference


def rebuild_surface_body(source, source_id, parameters, names, number):
    if isinstance(source, SurfaceBody):
        if set(parameters) != {'distance'}:
            raise ValueError('Invalid source surface for the offset.')
        face = source.face
    else:
        reference = parameters.get('face')
        if (not hasattr(source, 'solids') or not source.solids() or set(parameters) != {'distance', 'face'}
                or not isinstance(reference, dict) or reference.get('kind') != 'face'
                or reference.get('version') != 3):
            raise ValueError('The offset needs a referenced planar face or surface body.')
        index = resolve_reference(reference, source, source_id, body_names=names)
        face = source.faces()[index]
    return planar_offset(face, number(parameters['distance']))


def same_solid_after_surface_edit(before, after):
    existing, candidate = before['features'], after['features']
    return (existing != candidate
            and all(before.get(field) == after.get(field) for field in
                    ('parameters', 'parameter_annotations', 'body_materials'))
            and [entry for entry in existing if entry['kind'] != SURFACE_KIND]
            == [entry for entry in candidate if entry['kind'] != SURFACE_KIND])


def has_surface_manifest(manifest):
    def has_surface(graph):
        return (isinstance(graph, dict) and isinstance(graph.get('features'), list)
                and any(isinstance(item, dict) and item.get('kind') == SURFACE_KIND
                        for item in graph['features']))

    draft, history, view = (manifest.get(key) for key in ('sketch_draft', 'graph_history', 'view'))
    return (has_surface(manifest.get('feature_graph'))
            or isinstance(draft, dict) and has_surface(draft.get('graph'))
            or isinstance(history, dict) and any(isinstance(history.get(key), list)
                  and any(has_surface(graph) for graph in history[key]) for key in ('undo', 'redo'))
            or isinstance(view, dict) and 'hidden_surface_bodies' in view)


def validate_hidden_surface_bodies(value):
    if not isinstance(value, list) or len(value) > 1024 or any(
            not isinstance(item, str) or not item.strip() or len(item) > 128 or not item.isprintable()
            for item in value):
        raise ValueError('Invalid surface body visibility list.')
    return sorted(set(value))
