"""Non-destructive analysis for converting a timeline prefix into a base feature."""
from dataclasses import dataclass
import math

import build123d as cad
import numpy as np

from UI.model.body_visibility import describe_body, resolve_body_reference
from UI.model.component_graph import COMPONENT_KINDS
from UI.model.joint_origin import JOINT_ORIGIN_KINDS
from UI.model.surface_body import SURFACE_KINDS
from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.legacy_conversion import encode_body
from UI.model.derive_parameters import PARAMETER_LINKS
from UI.model.derive_parameter_pin import ParameterPin
from UI.model.model_dimension_links import dependency_ids as dimension_dependency_ids


@dataclass(frozen=True)
class DirectModelBlocker:
    owner_id: str
    owner_name: str
    required_ids: tuple[str, ...]


@dataclass(frozen=True)
class DirectModelCut:
    boundary: object
    removed: tuple
    retained: tuple
    blockers: tuple[DirectModelBlocker, ...]

    @property
    def can_convert(self):
        return not self.blockers


def analyze_direct_model_cut(graph, boundary_id):
    """Treat the document's solid graph as one body workspace.

    No geometry is serialized or regenerated here. The selected solid step
    will be replaced in place, retaining its ID. Later operations must not
    refer directly to the removed prefix: that includes suppressed rows,
    which must still work when the user unsuppresses them in the future.
    """
    features = graph.features
    if any(feature.kind in JOINT_ORIGIN_KINDS for feature in features):
        raise ValueError('Direct model conversion is unavailable while this history contains Joint Origins.')
    if any(feature.kind in COMPONENT_KINDS for feature in features):
        raise ValueError('Direct model conversion is unavailable while this history contains components.')
    if any(feature.kind in SURFACE_KINDS for feature in features):
        raise ValueError('Direct model conversion is unavailable while this history contains surface bodies.')
    boundary_index = next((index for index, feature in enumerate(features) if feature.id == boundary_id), None)
    if boundary_index is None:
        raise ValueError('The selected timeline feature no longer exists.')
    boundary = features[boundary_index]
    result = graph.results.get(boundary_id)
    if (boundary.suppressed or result is None or not hasattr(result, 'solids') or not result.solids()):
        raise ValueError('Choose an active timeline step with a solid result.')
    if boundary.kind == 'frozen_body' and boundary_index == 0:
        raise ValueError('This step is already a direct modeling base.')

    removed = tuple(features[:boundary_index])
    retained = tuple(features[boundary_index + 1:])
    # User parameters have document-wide scope; their owner can precede
    # every consuming operation without a geometric feature dependency.
    # Do not silently detach reviewed revisions during a prefix freeze.
    if any(PARAMETER_LINKS in item.parameters for item in (*removed,boundary)):
        raise ValueError('Break the reviewed Derive parameter links before converting their history to direct modeling.')
    prefix_order = {item.id: index for index, item in enumerate((*removed, boundary))}
    removed_ids = {item.id for item in removed}
    blockers = []
    for item in retained:
        incoming = removed_ids.intersection(feature_dependencies(item))
        # A frozen result keeps the boundary ID but not its authored numeric fields.
        if boundary.id in dimension_dependency_ids(item):
            incoming.add(boundary.id)
        if incoming:
            blockers.append(DirectModelBlocker(item.id, item.name,
                                                tuple(sorted(incoming, key=prefix_order.__getitem__))))
    return DirectModelCut(boundary, removed, retained, tuple(blockers))


def _matching_edges(before, after):
    edge_a, edge_b = before.edges(), after.edges()
    if len(edge_a) != len(edge_b):
        return False

    def summary(edge):
        points = tuple(tuple(edge.position_at(t)) for t in (0., .25, .5, .75, 1.))
        return edge.geom_type.name, float(edge.length), points

    remaining = [summary(edge) for edge in edge_b]
    original = [summary(edge) for edge in edge_a]
    if original == remaining:
        return True
    for kind, length, points in original:
        match = next((index for index, (other, extent, sample) in enumerate(remaining)
                      if kind == other and math.isclose(length, extent, rel_tol=2e-7, abs_tol=2e-7)
                      and (np.allclose(points, sample, rtol=2e-7, atol=2e-7)
                           or np.allclose(points, sample[::-1], rtol=2e-7, atol=2e-7))), None)
        if match is None:
            return False
        remaining.pop(match)
    return True


def _coincident_face_summary(before, after):
    """Conservative surface check independent of iteration order."""
    def face_rows(solid):
        rows = {}
        for face in solid.faces():
            key = face.geom_type.name
            bbox = face.bounding_box()
            row = (float(face.area), *tuple(face.center()), *tuple(bbox.min), *tuple(bbox.max))
            rows.setdefault(key, []).append(row)
        return rows

    first, second = face_rows(before), face_rows(after)
    if first.keys() != second.keys():
        return False
    for kind, known in first.items():
        remaining = list(second[kind])
        for item in known:
            match = next((index for index, row in enumerate(remaining)
                          if np.allclose(row, item, rtol=2.e-7, atol=2.e-7)), None)
            if match is None:
                return False
            remaining.pop(match)
        if remaining:
            return False
    return _matching_edges(before, after)


def _confirmed_result(before, after, before_names, after_names):
    if before is None or after is None:
        return before is after
    if isinstance(before, cad.Plane):
        return isinstance(after, cad.Plane) and all(
            np.allclose(tuple(getattr(before, field)), tuple(getattr(after, field)), atol=1e-8, rtol=1e-7)
            for field in ('origin', 'x_dir', 'z_dir'))
    if isinstance(before, cad.Axis):
        return isinstance(after, cad.Axis) and all(
            np.allclose(tuple(getattr(before, field)), tuple(getattr(after, field)), atol=1e-8, rtol=1e-7)
            for field in ('position', 'direction'))
    if isinstance(before, cad.Vector):
        return isinstance(after, cad.Vector) and np.allclose(tuple(before), tuple(after), atol=1e-8, rtol=1e-7)
    if hasattr(before, 'solids') and hasattr(after, 'solids'):
        original, rebuilt = list(before.solids()), list(after.solids())
        if len(original) != len(rebuilt):
            return False
        if original:
            if len(before_names) != len(after_names):
                return False
            for index, body in enumerate(original):
                try:
                    other = resolve_body_reference(describe_body(body), rebuilt)
                except ValueError:
                    return False
                if before_names[index] != after_names[other] or not _coincident_face_summary(body, rebuilt[other]):
                    return False
            return True
        return _coincident_face_summary(before, after)
    if isinstance(before, ParameterPin):
        return isinstance(after,ParameterPin) and before==after
    # A sketch's measurable profiles and open topology can be preserved only
    # if understood. Refuse unknown result types instead of assuming parity.
    if hasattr(before, 'profiles') and hasattr(after, 'profiles'):
        original, rebuilt = tuple(before.profiles), tuple(after.profiles)
        if not (_confirmed_result(before.plane, after.plane, (), ()) and len(original) == len(rebuilt)
                and all(_coincident_face_summary(a, b) for a, b in zip(original, rebuilt))):
            return False
        old_values = getattr(before, 'constraint_status', None)
        new_values = getattr(after, 'constraint_status', None)
        if (old_values is None) != (new_values is None):
            return False
        if old_values is not None and (old_values.points.keys() != new_values.points.keys()
                or not all(np.allclose(old_values.points[key], new_values.points[key], atol=1e-8, rtol=1e-7)
                           for key in old_values.points)):
            return False
        from UI.model.sketch_projection_curves import projectable_sketch_curves
        old_curves = dict(projectable_sketch_curves(before))
        new_curves = dict(projectable_sketch_curves(after))
        return (old_curves.keys() == new_curves.keys()
                and all(_matching_edges(edge, new_curves[key]) for key, edge in old_curves.items()))
    return False


def convert_to_direct_model(graph, boundary_id):
    """Build and verify a frozen candidate without changing the open graph."""
    plan = analyze_direct_model_cut(graph, boundary_id)
    if plan.blockers:
        details = ', '.join(blocker.owner_name for blocker in plan.blockers[:8])
        raise ValueError(f'Later features rely on geometry that would be removed: {details}.')
    original = graph.results[boundary_id]
    bodies = list(original.solids())
    original_names = graph.body_names[boundary_id]
    try:
        frozen = Feature(boundary_id, plan.boundary.name, 'frozen_body',
                         {'brep': encode_body(original), 'body_lineage': [
                             {'name': name, 'reference': describe_body(body)}
                             for name, body in zip(original_names, bodies, strict=True)
                         ]}, None)
        candidate = FeatureGraph([frozen, *plan.retained], graph.parameters, design_intent=graph.design_intent)
    except ValueError as exc:
        raise ValueError(f'The remaining timeline could not be rebuilt safely: {exc}') from exc
    for index, feature in enumerate((plan.boundary, *plan.retained)):
        key = feature.id
        if graph.blocked.get(key) != candidate.blocked.get(key):
            raise ValueError(f'{feature.name}: the conversion would change a dependency status.')
        if graph.link_issues.get(key) != candidate.link_issues.get(key):
            raise ValueError(f'{feature.name}: the conversion would change a geometry link.')
        if index:
            original_measure = graph.measurements.get(key, {})
            new_measure = candidate.measurements.get(key, {})
            if original_measure.keys() != new_measure.keys() or any(
                    not math.isclose(value, new_measure[name], rel_tol=1e-7, abs_tol=1e-8)
                    for name, value in original_measure.items()):
                raise ValueError(f'{feature.name}: the conversion would change a reference measurement.')
        if not _confirmed_result(graph.results.get(key), candidate.results.get(key),
                                 graph.body_names.get(key, ()), candidate.body_names.get(key, ())):
            raise ValueError(f'{feature.name}: the conversion could not confirm the same geometry.')
    return candidate
