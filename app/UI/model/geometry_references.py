"""Conservative geometry references for feature results.

Allow uniquely identifiable vertices, edges and planar faces to survive edits
that change the number of neighboring subshapes.
"""
from contextvars import ContextVar

import build123d as cad
import numpy as np
from OCP.TopAbs import TopAbs_FACE
from OCP.TopExp import TopExp
from OCP.TopTools import TopTools_IndexedMapOfShape

from UI.model.display_topology import IndexedElements, indexed_faces
from UI.model.step_visibility import solid_bounds


def _entities(shape, kind):
    if kind == 'face': return list(shape.faces())
    if kind == 'edge': return list(shape.edges())
    if kind == 'vertex': return list(shape.vertices())
    raise ValueError('Reference must identify a face, edge or vertex.')


def _solid_bounds(solid):
    return cad.BoundBox(solid_bounds(solid.wrapped))


def _frame(shape):
    box = _solid_bounds(shape) if isinstance(shape, cad.Solid) and shape.wrapped is not None else shape.bounding_box()
    minimum = np.array([box.min.X, box.min.Y, box.min.Z], dtype=float)
    maximum = np.array([box.max.X, box.max.Y, box.max.Z], dtype=float)
    span = maximum - minimum
    span[span < 1e-9] = 1.0
    return minimum, span


def _normalised_in_frame(frame, point):
    minimum, span = frame
    return (np.asarray(tuple(point), dtype=float) - minimum) / span


def _normalised(shape, point):
    """Normalize a one-off point against its shape, including sketch profiles."""
    return _normalised_in_frame(_frame(shape), point)


def _topology(shape):
    return {'solids': len(shape.solids()), 'faces': len(shape.faces()), 'edges': len(shape.edges())}


def _interior_points(face, tolerance):
    center = face.center()
    if face.distance_to(cad.Vertex(*center)) <= tolerance:
        yield center
    for u, v in ((.37, .43), (.63, .43), (.37, .67), (.63, .67), (.23, .79), (.79, .23)):
        point = face.position_at(u, v)
        if face.distance_to(cad.Vertex(*point)) <= tolerance:
            yield point


def _witness(frame, item, kind, anchor=None):
    if kind == 'face' and item.geom_type == cad.GeomType.PLANE:
        point = cad.Vector(*anchor) if anchor is not None else None
        if point is None or item.distance_to(cad.Vertex(*point)) > 1.e-6:
            point = next(_interior_points(item, 1.e-7), None)
        return [{'point': _normalised_in_frame(frame, point).tolist()}] if point is not None else []
    if kind == 'edge':
        point = item.position_at(.5)
        _, span = frame
        tangent = np.asarray(tuple(item.tangent_at(.5))) / span
        return [{'point': _normalised_in_frame(frame, point).tolist(), 'tangent': tangent.tolist()}]
    return []


def _survivors(reference, frame, entities):
    minimum, span = frame
    tolerance = max(float(np.linalg.norm(span)) * 1.e-7, 1.e-7)
    matches = set()
    for witness in reference.get('witnesses', []):
        point = cad.Vector(*(minimum + _vector(witness['point'], 'witness point') * span))
        normal = reference.get('normal')
        tangent = witness.get('tangent')
        axis = cad.Vector(*(_vector(tangent, 'witness tangent') * span)).normalized() if tangent is not None else None
        for index, item in enumerate(entities):
            if item.geom_type.name != reference.get('geometry') or item.distance_to(cad.Vertex(*point)) > tolerance:
                continue
            if normal is not None and (item.normal_at() - cad.Vector(*normal)).length > 1.e-4:
                continue
            if axis is not None:
                try:
                    same_tangent = abs(item.tangent_at(item.param_at_point(point)).dot(axis)) >= 1. - 1.e-6
                except ValueError:
                    same_tangent = False
                if not same_tangent:
                    continue
            matches.add(index)
    return matches


def _normalised_vertices(frame, item):
    return sorted(tuple(_normalised_in_frame(frame, vertex.center())) for vertex in item.vertices())


def _descriptor(frame, item, kind):
    result = {'geometry': item.geom_type.name, 'center': _normalised_in_frame(frame, item.center()).tolist()}
    if kind == 'edge':
        result['vertices'] = [list(point) for point in _normalised_vertices(frame, item)]
    elif item.geom_type.name == 'PLANE':
        result['normal'] = list(tuple(item.normal_at()))
        result['boundary_edges'] = len(item.edges())
    return result


# The isolated extrusion worker builds and resolves a reference on the same
# immutable stock. Only reuse that lookup when both identities agree.
preview_references = ContextVar('preview_references', default=None)


class GeometryReferenceBatch:
    """One ephemeral geometry lookup for one unchanged native shape.

    Reuse native enumeration and normalization during a single synchronous
    operation. Never retain this across a graph rebuild or geometry edit.
    All matching, tolerances and ambiguity checks remain the existing resolver.
    """
    def __init__(self, shape):
        self.shape = shape
        self._entities_by_kind = {}
        self._bodies = None
        self._normalization = None
        self._topology_counts = None
        self._scopes = {}
        self._kinds = {}
        self._centers = {}
        self._ends = {}
        self._owners = {}
        self._assembly_indices = {}

    @classmethod
    def for_profile(cls, shape):
        batch = preview_references.get()
        return batch if batch is not None and batch.shape is shape else cls(shape)

    def entities(self, kind):
        if kind not in self._entities_by_kind:
            if (kind == 'face' and isinstance(self.shape, cad.Compound)
                    and self.shape.wrapped is not None and self.shape.wrapped.NbChildren() >= 8):
                self._entities_by_kind[kind] = indexed_faces(self.shape)
            else:
                self._entities_by_kind[kind] = _entities(self.shape, kind)
        return self._entities_by_kind[kind]

    def bodies(self):
        if self._bodies is None:
            self._bodies = list(self.shape.solids())
        return self._bodies

    def body_scope(self, index, local_frame):
        key = index, bool(local_frame)
        if key not in self._scopes:
            body = self.bodies()[index]
            self._scopes[key] = GeometryReferenceBatch(body.located(cad.Location()) if local_frame else body)
        return self._scopes[key]

    def owns(self, index, kind, candidate):
        # Test native identity without creating Python wrappers for every
        # face in all the unrelated components of a large assembly.
        if kind == 'face' and (index, False) not in self._scopes and isinstance(candidate, cad.Face):
            faces = TopTools_IndexedMapOfShape()
            TopExp.MapShapes_s(self.bodies()[index].wrapped, TopAbs_FACE, faces)
            return faces.Contains(candidate.wrapped)
        return any(item.is_same(candidate) for item in self.body_scope(index, False).entities(kind))

    def owners(self, kind, index):
        key = kind, index
        if key not in self._owners:
            candidate = self.entities(kind)[index]
            self._owners[key] = tuple(i for i in range(len(self.bodies())) if self.owns(i, kind, candidate))
        return self._owners[key]

    def assembly_index(self, body_index, kind, local_index):
        # Resolution still checks names, topology, descriptors and witnesses
        # on every call. Only this last native identity lookup is invariant.
        key = body_index, kind, local_index
        if key not in self._assembly_indices:
            item = self.body_scope(body_index, False).entities(kind)[local_index]
            entities = self.entities(kind)
            if isinstance(entities, IndexedElements):
                indices = [i for i, candidate in enumerate(entities.shapes) if candidate.IsSame(item.wrapped)]
            else:
                indices = [i for i, candidate in enumerate(entities) if candidate.is_same(item)]
            if len(indices) != 1:
                raise GeometryReferenceUnavailable('Referenced geometry is missing or shared ambiguously.')
            self._assembly_indices[key] = indices[0]
        return self._assembly_indices[key]

    def frame(self):
        if self._normalization is None:
            self._normalization = _frame(self.shape)
        return self._normalization

    def topology(self):
        if self._topology_counts is None:
            self._topology_counts = {'solids': len(self.bodies()), 'faces': len(self.entities('face')),
                                     'edges': len(self.entities('edge'))}
        return dict(self._topology_counts)

    def geometry(self, kind, index):
        key = kind, index
        if key not in self._kinds:
            self._kinds[key] = self.entities(kind)[index].geom_type.name
        return self._kinds[key]

    def center(self, kind, index):
        key = kind, index
        if key not in self._centers:
            self._centers[key] = _vector(_normalised_in_frame(self.frame(), self.entities(kind)[index].center()), 'center')
        return self._centers[key]

    def edge_vertices(self, index):
        if index not in self._ends:
            self._ends[index] = _normalised_vertices(self.frame(), self.entities('edge')[index])
        return self._ends[index]


def _batch_for(shape, lookup):
    if lookup is None:
        return GeometryReferenceBatch(shape)
    if lookup.shape is not shape:
        raise ValueError('Geometry reference lookup belongs to a different shape.')
    return lookup


def make_reference(feature_id, shape, kind, index, body_names=None, *, body_frame=False, anchor=None,
                   tolerance=0.05, _lookup=None):
    lookup = _batch_for(shape, _lookup)
    if not isinstance(feature_id, str) or not feature_id:
        raise ValueError('A source feature ID is required.')
    candidates = lookup.entities(kind)
    if type(index) is not int or not 0 <= index < len(candidates):
        raise ValueError('Invalid geometry index.')
    if body_names is not None:
        owners = lookup.owners(kind, index)
        if len(owners) == 1:
            body_index = owners[0]
            name = body_names[body_index] if body_index < len(body_names) else None
            if name is not None and list(body_names).count(name) == 1:
                local = lookup.body_scope(body_index, False).entities(kind)
                matches = [i for i, item in enumerate(local) if item.is_same(candidates[index])]
                if len(matches) == 1:
                    # Strip the body's rigid placement while keeping its topology.
                    scope = lookup.body_scope(body_index, body_frame)
                    local_shape = scope.shape
                    local_anchor = None if body_frame else anchor
                    reference = {'version': 3, 'feature_id': feature_id, 'kind': kind, 'body_id': name,
                                 'local': make_reference(feature_id, local_shape, kind, matches[0],
                                                         anchor=local_anchor, tolerance=tolerance, _lookup=scope),
                                 'track_survivors': True}
                    if body_frame:
                        reference['body_frame'] = True
                    if resolve_reference(reference, shape, feature_id, tolerance, body_names=body_names, _lookup=lookup) == index:
                        return reference
    frame = lookup.frame()
    reference = {'version': 2, 'feature_id': feature_id, 'kind': kind,
                 'topology': lookup.topology(), **_descriptor(frame, candidates[index], kind)}
    witness = _witness(frame, candidates[index], kind, anchor)
    if witness:
        reference['witnesses'] = witness
    if resolve_reference(reference, shape, feature_id, tolerance, _lookup=lookup) != index:
        raise ValueError('Geometry cannot be referenced unambiguously.')
    return reference


def _vector(value, label):
    try:
        result = np.asarray(value, dtype=float)
    except (TypeError, ValueError) as exc:
        raise ValueError(f'Invalid {label} in geometry reference.') from exc
    if result.shape != (3,) or not np.isfinite(result).all():
        raise ValueError(f'Invalid {label} in geometry reference.')
    return result


class GeometryReferenceUnavailable(ValueError):
    """A referenced native owner or geometry cannot be uniquely resolved."""


class GeometryWitnessNotMatched(GeometryReferenceUnavailable):
    """No geometry agrees with a valid reference's shape witness."""


def resolve_reference(reference, shape, feature_id, tolerance=0.05, body_names=None, *, allow_topology=False, _lookup=None):
    lookup = _batch_for(shape, _lookup)
    if not isinstance(reference, dict) or reference.get('feature_id') != feature_id:
        raise ValueError('Geometry reference points to a different feature.')
    kind = reference.get('kind')
    entities = lookup.entities(kind)
    version = reference.get('version', 1)
    if version == 3:
        name = reference.get('body_id')
        if not isinstance(name, str) or not name or not isinstance(body_names, (tuple, list)):
            raise ValueError('Body naming is unavailable for this reference.')
        matches = [i for i, candidate in enumerate(body_names) if candidate == name]
        bodies = lookup.bodies()
        if len(matches) != 1 or matches[0] >= len(bodies):
            raise GeometryReferenceUnavailable('Referenced body is missing or ambiguous after rebuild.')
        local = reference.get('local')
        if not isinstance(local, dict) or local.get('kind') != kind or local.get('version') != 2:
            raise ValueError('Invalid body-local geometry reference.')
        scope = lookup.body_scope(matches[0], reference.get('body_frame') is True)
        local_shape = scope.shape
        if kind == 'face' and reference.get('exact_center') is True:
            tolerance = min(tolerance, 1.e-7)
        try:
            index = resolve_reference(local, local_shape, feature_id, tolerance,
                                      allow_topology=reference.get('track_survivors') is True, _lookup=scope)
        except GeometryWitnessNotMatched as exc:
            raise GeometryWitnessNotMatched(f'{kind.title()} of body {name}: {exc}') from exc
        except GeometryReferenceUnavailable as exc:
            raise GeometryReferenceUnavailable(f'{kind.title()} of body {name}: {exc}') from exc
        except ValueError as exc:
            raise ValueError(f'{kind.title()} of body {name}: {exc}') from exc
        return lookup.assembly_index(matches[0], kind, index)
    if version not in (1, 2):
        raise ValueError('Unsupported geometry reference version.')
    changed = version == 2 and reference.get('topology') != lookup.topology()
    if changed and not allow_topology:
        raise GeometryReferenceUnavailable('Source topology changed; reselect the referenced geometry.')
    frame = None
    if changed and reference.get('witnesses'):
        frame = lookup.frame()
        survivors = _survivors(reference, frame, entities)
        if len(survivors) == 1:
            return survivors.pop()
        if survivors:
            raise GeometryReferenceUnavailable('The reference point touches multiple results of the split. Reselect the geometry.')
    center = _vector(reference.get('center'), 'center')
    geometry = reference.get('geometry')
    if changed and kind == 'face' and geometry != 'PLANE':
        raise GeometryReferenceUnavailable('Source topology changed; reselect the referenced curved face.')
    matches = []
    for index, item in enumerate(entities):
        if lookup.geometry(kind, index) != geometry:
            continue
        # Computing an exact OCC bounding box can traverse the entire
        # solid. The normalization frame is shared by every candidate.
        if frame is None:
            frame = lookup.frame()
        delta = lookup.center(kind, index) - center
        if np.linalg.norm(delta) > tolerance:
            continue
        if version == 2 and kind == 'edge':
            expected, actual = reference.get('vertices'), lookup.edge_vertices(index)
            if not isinstance(expected, list) or len(expected) != len(actual):
                continue
            expected = [_vector(point, 'vertex') for point in expected]

            def same_ends(candidate):
                return all(np.linalg.norm(a - np.asarray(b)) <= tolerance
                           for a, b in zip(expected, candidate, strict=True))

            # Endpoints are an unordered identity witness. Exact lexical
            # order can reverse after a rigid rotation followed by inverse
            # placement, when the first coordinates differ by roundoff.
            if not same_ends(actual) and not (len(actual) == 2 and same_ends(actual[::-1])):
                continue
        if version == 2 and kind == 'face' and geometry == 'PLANE':
            if not changed and reference.get('boundary_edges') != len(item.edges()):
                continue
            normal = _vector(reference.get('normal'), 'normal')
            if np.linalg.norm(normal - _vector(tuple(item.normal_at()), 'normal')) > 1e-4:
                continue
            if changed and abs(np.dot(delta, normal)) > 1e-4:
                continue
        matches.append(index)
    if not changed and allow_topology and len(matches) != 1 and reference.get('witnesses'):
        survivors = _survivors(reference, frame if frame is not None else lookup.frame(), entities)
        if len(survivors) == 1:
            return survivors.pop()
    if not matches:
        raise GeometryWitnessNotMatched('Referenced geometry could not be matched after rebuild.')
    if len(matches) != 1:
        raise GeometryReferenceUnavailable('Geometry reference is ambiguous after rebuild.')
    return matches[0]
