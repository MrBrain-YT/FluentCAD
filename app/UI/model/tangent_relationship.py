"""One persistent cylinder-to-plane constraint over an isolated Slider range."""

from dataclasses import dataclass

import build123d as cad

from UI.model.component_graph import ASSEMBLY_JOINT_KINDS, SLIDER_JOINT_KIND
from UI.model.cylinder_plane_tangent import _cardinal, prove_tangent_translation
from UI.model.geometry_references import make_reference, resolve_reference

TANGENT_RELATIONSHIP_KIND = 'tangent_slider_relationship'


@dataclass(frozen=True)
class TangentSliderRelationship:
    slider: str
    minimum: float
    maximum: float
    first_segment: tuple
    last_segment: tuple


def _slider(features, results, source):
    joints = tuple(step for step in features if step.kind in ASSEMBLY_JOINT_KINDS)
    if (len(joints) != 1 or joints[0].kind != SLIDER_JOINT_KIND or joints[0].id != source
            or joints[0].suppressed or joints[0].id not in results):
        raise ValueError('Tangency requires one isolated active Slider joint in this assembly.')
    return joints[0]


def _strict_face(part, names, source, reference, kind):
    if (not isinstance(reference, dict) or reference.get('version') != 3 or reference.get('kind') != 'face'
            or reference.get('body_frame') is not True):
        raise ValueError('Tangency requires two unambiguous body-local face references.')
    i = resolve_reference(reference, part, source, body_names=names)
    face = part.faces()[i]
    owners = tuple(j for j, solid in enumerate(part.solids())
                   if any(candidate.is_same(face) for candidate in solid.faces()))
    if (face.geom_type is not kind or len(owners) != 1 or owners[0] >= len(names)
            or names[owners[0]] != reference['body_id']):
        raise ValueError('A Tangency face changed geometry or body ownership.')
    return part.solids()[owners[0]], face


def build_tangent_relationship(feature, prefix, results, body_names):
    from UI.model.rigid_joint import (
        SLIDER_DRIVE_DISTANCE, SLIDER_LIMITS, _origins, _pose_owner, slider_arguments, validate_slider_limits,
    )

    args = feature.parameters
    if not isinstance(args, dict) or set(args) != {'cylinder', 'plane'} or not feature.input_id:
        raise ValueError('A Tangency relationship requires a slider, cylinder side and planar face.')
    slider = _slider(prefix, results, feature.input_id)
    if any(item.kind == TANGENT_RELATIONSHIP_KIND and item.id in results for item in prefix):
        raise ValueError('Only one Tangency relationship is supported for this Slider.')
    limits = validate_slider_limits(slider.parameters.get(SLIDER_LIMITS))
    if not {'minimum', 'maximum'} <= limits.keys() or limits['minimum'] >= limits['maximum']:
        raise ValueError('Set distinct minimum and maximum Slider distances before adding Tangency.')
    current = slider.parameters[SLIDER_DRIVE_DISTANCE]
    moving, stationary, _, _, members, _ = slider_arguments(slider.parameters)
    part, names = results[slider.id], body_names.get(slider.id, ())
    if len(names) != len(part.solids()):
        raise ValueError('The Tangency participant bodies are unavailable.')
    round_solid, cylinder_face = _strict_face(part, names, slider.id, args['cylinder'], cad.GeomType.CYLINDER)
    fixed_solid, plane_face = _strict_face(part, names, slider.id, args['plane'], cad.GeomType.PLANE)
    if set(members) != {args['cylinder']['body_id']} or args['plane']['body_id'] in members:
        raise ValueError('The Slider must move only the selected cylinder; the plane must stay fixed.')
    _, fixed_origin, _, frame = _origins(moving, stationary, prefix, results, body_names, slider.input_id)
    fixed_occurrence, _ = _pose_owner(fixed_origin)
    # An unowned root plane is stationary. For a component plane, it must
    # belong to the same fixed occurrence as the stationary origin.
    from UI.model.component_graph import ComponentAssignment

    assignment = None
    target_name = args['plane']['body_id']
    for node in prefix:
        result = results.get(node.id)
        if isinstance(result, ComponentAssignment) and target_name in result.body_ids:
            assignment = result.definition_id
    if assignment is not None:
        from types import SimpleNamespace
        from UI.model.component_graph import component_projection

        active, _ = component_projection(SimpleNamespace(features=prefix, results=results))
        owners = tuple(entry.occurrence.identity for entry in active.values() if entry.definition.identity == assignment)
        if owners != (fixed_occurrence,):
            raise ValueError('The planar face must be on the fixed Slider component or Root.')
    axis, sign = _cardinal(tuple(frame.z_dir))

    def endpoint(which):
        displacement = tuple(sign * (limits[which] - current) if i == axis else 0. for i in range(3))
        return prove_tangent_translation(round_solid, cylinder_face, fixed_solid, plane_face,
                                         displacement)[-1]

    return TangentSliderRelationship(slider.id, limits['minimum'], limits['maximum'],
                                     endpoint('minimum'), endpoint('maximum'))


def prepare_tangent_relationship(graph, face_indices):
    from UI.model.feature_graph import Feature

    source = graph.latest_solid_id
    slider = _slider(graph.features, graph.results, source)
    part, names = graph.latest_solid, graph.body_names.get(source, ())
    faces = part.faces()
    if (not isinstance(face_indices, (tuple, list)) or len(face_indices) != 2 or len(set(face_indices)) != 2
            or any(type(i) is not int or not 0 <= i < len(faces) for i in face_indices)):
        raise ValueError('Select the cylinder side and a planar box face.')
    by_type = {faces[i].geom_type: i for i in face_indices}
    if set(by_type) != {cad.GeomType.PLANE, cad.GeomType.CYLINDER}:
        raise ValueError('Select the cylinder side and a planar box face.')
    args = {
        label: make_reference(source, part, 'face', by_type[kind], body_names=names, body_frame=True)
        for label, kind in (('cylinder', cad.GeomType.CYLINDER), ('plane', cad.GeomType.PLANE))
    }
    trial = Feature.create('Tangent Relationship', TANGENT_RELATIONSHIP_KIND, args, slider.id)
    proof = build_tangent_relationship(trial, graph.features, graph.results, graph.body_names)
    return trial, proof
