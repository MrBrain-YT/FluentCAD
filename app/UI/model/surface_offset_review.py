"""Plan and atomically replay a set of independent exact offset surfaces."""
from dataclasses import dataclass

import build123d as cad

from UI.model.conical_surface_offset import conical_sector, conical_solid_reference
from UI.model.cylindrical_surface_offset import cylindrical_rectangle, cylindrical_solid_reference
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.freeform_surface_offset import (FREEFORM_OFFSET_KIND, FREEFORM_SUPPORT_TYPES,
                                              certified_offset_source, freeform_solid_reference)
from UI.model.round_surface_thicken import spherical_offset_source, spherical_solid_reference
from UI.model.toroidal_surface_tools import toroidal_solid_reference, toroidal_trim
from UI.model.surface_body import (CONE_OFFSET_KIND, CYLINDER_OFFSET_KIND, SPHERE_OFFSET_KIND, TORUS_OFFSET_KIND,
                                   SURFACE_KIND, SurfaceBody, planar_face_reference)

MAX_OFFSET_SOURCES = 12

_BUILDERS = {
    cad.GeomType.PLANE: (SURFACE_KIND, 'Planar', None, planar_face_reference),
    cad.GeomType.CYLINDER: (CYLINDER_OFFSET_KIND, 'Cylindrical', cylindrical_rectangle, cylindrical_solid_reference),
    cad.GeomType.CONE: (CONE_OFFSET_KIND, 'Conical', conical_sector, conical_solid_reference),
    cad.GeomType.SPHERE: (SPHERE_OFFSET_KIND, 'Spherical', spherical_offset_source, spherical_solid_reference),
    cad.GeomType.TORUS: (TORUS_OFFSET_KIND, 'Toroidal', toroidal_trim, toroidal_solid_reference),
}


@dataclass(frozen=True)
class OffsetSource:
    source_id: str
    label: str
    kind: str
    geometry: str
    face: cad.Face
    reference: dict | None = None

    def feature(self, name, distance):
        params = {'distance': distance}
        if self.reference is not None:
            params['face'] = self.reference
        return Feature.create(name, self.kind, params, self.source_id)


def _spec(face):
    if not isinstance(face, cad.Face) or not face.is_valid:
        raise ValueError('The selected source surface is invalid.')
    if face.geom_type in FREEFORM_SUPPORT_TYPES:
        return FREEFORM_OFFSET_KIND, 'Spline', certified_offset_source, freeform_solid_reference
    spec = _BUILDERS.get(face.geom_type)
    if spec is None:
        raise ValueError('Choose planar, cylindrical, conical, spherical, toroidal or supported spline faces for this offset.')
    return spec


def offset_sources(graph, *, surface_ids=(), face_indices=(), solid_label=None):
    """Validate one selection mode and pin every source before opening review."""
    if graph is None or bool(surface_ids) == bool(face_indices):
        raise ValueError('Select surface bodies in the Browser or faces of the current solid, not both.')
    chosen = tuple(surface_ids or face_indices)
    if not 1 <= len(chosen) <= MAX_OFFSET_SOURCES:
        raise ValueError('Choose between 1 and 12 source surfaces.')
    if any(type(x) is not (str if surface_ids else int) for x in chosen) or len(set(chosen)) != len(chosen):
        raise ValueError('Each exact offset source must be selected only once.')
    if surface_ids:
        plans = []
        order = {step.id: i for i, step in enumerate(graph.features)}
        for identity in sorted(chosen, key=lambda group: order.get(group, -1)):
            source = graph.results.get(identity)
            if not isinstance(source, SurfaceBody):
                raise ValueError('Choose a single-face surface body, not a sewn shell.')
            kind, geometry, check, _ = _spec(source.face)
            if check is not None:
                check(source.face)
            plans.append(OffsetSource(identity, graph.feature_name(identity), kind, geometry, source.face))
        return tuple(plans)

    solid = graph.latest_solid
    if solid is None:
        raise ValueError('Select faces of the current parametric solid.')
    faces = tuple(solid.faces())
    if any(not 0 <= index < len(faces) for index in chosen):
        raise ValueError('A selected face is no longer available on the current solid.')
    plans = []
    for index in sorted(chosen):
        face = faces[index]
        kind, geometry, _, pin = _spec(face)
        identity, reference = pin(graph, index)
        if reference.get('body_frame') is not True:
            raise ValueError('Could not pin each face to its original solid body.')
        label = solid_label(index) if solid_label is not None else f'Face {index + 1}'
        plans.append(OffsetSource(identity, label, kind, geometry, face, reference))
    return tuple(plans)


@dataclass(frozen=True)
class OffsetResult:
    graph: FeatureGraph
    features: tuple[Feature, ...]
    outputs: tuple[tuple[int, SurfaceBody], ...]


def build_offset_review(graph, plans, values, names):
    """Insert all checked results in one graph change, with no silent omissions.

    Input rows are already ordered by their source Timeline entry/solid face.
    A None value intentionally skips a row. Errors anywhere abort the whole
    review instead of returning a partially built candidate.
    """
    plans, values, names = tuple(plans), tuple(values), tuple(names)
    if not 1 <= len(plans) <= MAX_OFFSET_SOURCES or len(plans) != len(values) or len(plans) != len(names):
        raise ValueError('The reviewed surface selection changed.')
    steps = [(index, source.feature(name, value))
             for index, (source, value, name) in enumerate(zip(plans, values, names, strict=True))
             if value is not None]
    if not steps:
        raise ValueError('Enable at least one source surface.')
    features = tuple(step for _, step in steps)
    candidate = graph.inserting(len(graph.features), features)
    outputs = []
    for index, step in steps:
        body = candidate.results.get(step.id)
        if not isinstance(body, SurfaceBody):
            raise ValueError(candidate.blocked.get(step.id, 'A reviewed offset surface could not be rebuilt.'))
        if body.face.is_same(plans[index].face):
            raise ValueError('An offset surface did not produce an independent face.')
        outputs.append((index, body))
    if (candidate.latest_solid is not graph.latest_solid
            or candidate.body_names.get(candidate.latest_solid_id) != graph.body_names.get(graph.latest_solid_id)):
        raise ValueError('The offset review could not retain the unchanged original solid.')
    return OffsetResult(candidate, features, tuple(outputs))
