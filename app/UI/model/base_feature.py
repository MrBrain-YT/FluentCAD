"""A scoped direct-edit draft that persists solid results, not local commands."""
from dataclasses import dataclass, replace
import math
import re
from uuid import uuid4

import build123d as cad

from UI.model.solid_operations import build_primitive, combine_solid
from UI.model.transforms import move_copy


BASE_FEATURE = 'base_feature'
MAX_BODIES = 32
MAX_DRAFT_UNDO = 24
MAX_ENCODED_BODY = 2 * 1024 * 1024
MAX_ENCODED_FEATURE = 8 * 1024 * 1024
_ID = re.compile(r'[0-9a-f]{32}\Z')
_OPERATIONS = ('join', 'cut', 'intersect')


@dataclass(frozen=True, eq=False)
class DirectBody:
    identity: str
    name: str
    shape: object


def _name(name):
    if (not isinstance(name, str) or not 1 <= len(name.strip()) <= 64
            or any(ord(char) < 32 or ord(char) == 127 for char in name)):
        raise ValueError('Enter a body name of 1–64 printable characters.')
    return name.strip()


def _single(shape):
    solids = tuple(shape.solids()) if shape is not None and hasattr(shape, 'solids') else ()
    if len(solids) != 1 or not shape.is_valid:
        raise ValueError('The direct operation must leave exactly one valid solid.')
    solid = solids[0]
    if not math.isfinite(solid.volume) or solid.volume <= 1e-9:
        raise ValueError('The direct operation must leave a solid with positive finite volume.')
    return solid


def _part(shapes):
    """Ensure the canonical child order and native body identity are preserved."""
    shapes = tuple(shapes)
    if not shapes:
        return None
    result = cad.Part(shapes)
    outputs = tuple(result.solids())
    if (not result.is_valid or len(outputs) != len(shapes) or
            any(not child.is_same(shape) for child, shape in zip(outputs, shapes, strict=True))):
        raise ValueError('The direct bodies could not be assembled without changing their identity.')
    return result


def decode_direct_bodies(parameters):
    from UI.model.legacy_conversion import decode_body

    rows = parameters.get('bodies')
    if (set(parameters) != {'bodies'} or not isinstance(rows, list)
            or not 1 <= len(rows) <= MAX_BODIES):
        raise ValueError('Invalid Base Feature body list.')
    identities, result, total = set(), [], 0
    for saved in rows:
        if not isinstance(saved, dict) or set(saved) != {'id', 'name', 'brep'}:
            raise ValueError('Invalid Base Feature body entry.')
        identity = saved['id']
        if not isinstance(identity, str) or not _ID.fullmatch(identity) or identity in identities:
            raise ValueError('Invalid or duplicate Base Feature body identity.')
        name = _name(saved['name'])
        data = saved['brep']
        if not isinstance(data, str) or not data or len(data) > MAX_ENCODED_BODY:
            raise ValueError('Invalid or oversized Base Feature body.')
        total += len(data)
        if total > MAX_ENCODED_FEATURE:
            raise ValueError('The Base Feature geometry exceeds its size limit.')
        identities.add(identity)
        shape = decode_body(data)
        if not isinstance(shape, cad.Solid):
            raise ValueError('Each Base Feature entry must contain one solid.')
        result.append(DirectBody(identity, name, _single(shape)))
    return tuple(result)


def encode_direct_bodies(rows):
    from UI.model.legacy_conversion import encode_body

    if not 1 <= len(rows) <= MAX_BODIES:
        raise ValueError('Add at least one body before finishing the Base Feature.')
    saved, total = [], 0
    for row in rows:
        data = encode_body(row.shape)
        total += len(data)
        if len(data) > MAX_ENCODED_BODY or total > MAX_ENCODED_FEATURE:
            raise ValueError('The Base Feature geometry exceeds its size limit.')
        saved.append({'id': row.identity, 'name': row.name, 'brep': data})
    return {'bodies': saved}


def build_base_feature(parameters, source):
    if source is not None and (not hasattr(source, 'solids') or not source.solids()):
        raise ValueError('A Base Feature can append only to a solid result.')
    previous = tuple(source.solids()) if source is not None else ()
    rows = decode_direct_bodies(parameters)
    return _part((*previous, *(row.shape for row in rows)))


def saved_base_feature_names(feature, prefix_names, prefix_count, result_count):
    if result_count != prefix_count + len(feature.parameters['bodies']):
        raise ValueError('The Base Feature body list does not match the result.')
    prefix = tuple(prefix_names) if len(prefix_names) == prefix_count else (None,) * prefix_count
    return (*prefix, *(f'body:{feature.id}:direct:{row["id"]}' for row in feature.parameters['bodies']))


class BaseFeatureDraft:
    """Only the immutable tuples of direct results participate in local undo."""
    def __init__(self, editing=None):
        if editing is not None and (editing.kind != BASE_FEATURE or editing.suppressed):
            raise ValueError('Choose an active Base Feature.')
        self.original = decode_direct_bodies(editing.parameters) if editing is not None else ()
        self.rows = self.original
        self._undo = []
        self._redo = []

    @property
    def can_undo(self):
        return bool(self._undo)

    @property
    def can_redo(self):
        return bool(self._redo)

    def _push(self, rows):
        rows = tuple(rows)
        if len(rows) > MAX_BODIES:
            raise ValueError(f'A Base Feature can contain at most {MAX_BODIES} bodies.')
        self._undo = [*self._undo[-(MAX_DRAFT_UNDO - 1):], self.rows]
        self._redo.clear()
        self.rows = rows

    def undo(self):
        if self._undo:
            self._redo.append(self.rows)
            self.rows = self._undo.pop()

    def redo(self):
        if self._redo:
            self._undo.append(self.rows)
            self.rows = self._redo.pop()

    def body(self, identity):
        row = next((item for item in self.rows if item.identity == identity), None)
        if row is None:
            raise ValueError('Select a body in this Base Feature.')
        return row

    def add_primitive(self, kind, dimensions, center, name=None):
        row = DirectBody(uuid4().hex, _name(kind.capitalize() if name is None else name),
                         _single(build_primitive(kind, dimensions, center)))
        self._push((*self.rows, row))
        return row.identity

    def transform(self, identity, translation, rotation, pivot=(0, 0, 0), *, copy=False):
        row = self.body(identity)
        shape = _single(move_copy(row.shape, translation, rotation, pivot))
        if copy:
            added = DirectBody(uuid4().hex, _name(f'{row.name[:59]} copy'), shape)
            self._push((*self.rows, added))
            return added.identity
        self._push(replace(row, shape=shape) if item is row else item for item in self.rows)
        return identity

    def rename(self, identity, name):
        row = self.body(identity)
        name = _name(name)
        if name != row.name:
            self._push(replace(row, name=name) if item is row else item for item in self.rows)

    def remove(self, identity):
        row = self.body(identity)
        self._push(item for item in self.rows if item is not row)

    def combine(self, target, tool, operation, *, keep_tool=False):
        first, second = self.body(target), self.body(tool)
        if first is second or operation not in _OPERATIONS or type(keep_tool) is not bool:
            raise ValueError('Choose two distinct Base Feature bodies and a boolean operation.')
        if operation == 'join' and keep_tool:
            raise ValueError('Join consumes the selected tool body.')
        shape = _single(combine_solid(second.shape, operation, first.shape))
        self._push(replace(first, shape=shape) if item is first else item
                   for item in self.rows if keep_tool or item is not second)
        return first.identity


def _check_suppressed_consumers(graph, editing, before, after):
    removed = {row.identity for row in before} - {row.identity for row in after}
    if not removed:
        return
    # Suppressed consumers are not evaluated by FeatureGraph. Refuse a
    # destructive local topology change that cannot be verified for them.
    for dependent in graph.deletion_order(editing.id)[1:]:
        if dependent.suppressed:
            raise ValueError(f'{dependent.name}: unsuppress the dependent step before removing Base Feature bodies.')


def finalize_base_feature(graph, draft, editing=None):
    """Return a detached candidate; only its caller can publish one graph edit."""
    from UI.model.feature_graph import Feature

    if not draft.rows:
        raise ValueError('Add at least one body before finishing the Base Feature.')
    if editing is not None and draft.rows == draft.original:
        return graph
    parameters = encode_direct_bodies(draft.rows)
    if editing is None:
        feature = Feature.create('Base Feature', BASE_FEATURE, parameters, graph.latest_solid_id)
        rebuilt = graph.inserting(len(graph.features), (feature,))
    else:
        if graph.feature_step(editing.id) != editing or editing.id not in graph.results:
            raise ValueError('The Base Feature changed. Open it again.')
        _check_suppressed_consumers(graph, editing, draft.original, draft.rows)
        feature = replace(editing, parameters=parameters)
        rebuilt = graph.replacing(feature)
    if feature.id not in rebuilt.results:
        raise ValueError(rebuilt.blocked.get(feature.id, 'The Base Feature could not be rebuilt.'))
    lost = set(rebuilt.blocked) - set(graph.blocked)
    if lost:
        operation = next(step for step in rebuilt.features if step.id in lost)
        raise ValueError(f'{operation.name}: {rebuilt.blocked[operation.id]}')
    return rebuilt
