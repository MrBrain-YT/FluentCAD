"""Frame and saved visual visibility of native root occurrence origins."""

from collections import Counter
from dataclasses import dataclass
import math
from types import SimpleNamespace

import build123d as cad
from OCP.gp import gp_Trsf

from UI.model.component_graph import (
    ASSEMBLY_JOINT_KINDS, DETACHED_KIND, EXTERNAL_KIND, LINKED_KIND, MAX_COMPONENT_NESTING,
    PARENT_COMPONENT, RIGID_GROUP_KIND,
    component_occurrence_projection, valid_component_identity,
)
from UI.model.mesh_component_motion import MESH_COMPONENT_POSE, MeshOccurrencePose
from UI.model.component_placement import (
    COMPONENT_PLACEMENT_KINDS, PLACEMENT_KIND, POSITION_SET_KIND,
)


ORIGIN_PARTS = ('point', 'X', 'Y', 'Z', 'XY', 'XZ', 'YZ')
COMPONENT_ORIGIN_ARCHIVE_VERSION = 311
_SOURCE_KINDS = frozenset({'component_create', EXTERNAL_KIND, DETACHED_KIND})


@dataclass(frozen=True)
class NestedOriginFrame:
    # Direct parent first. Each pair identifies the exact Timeline row and
    # occurrence; neither a shared definition nor a display name suffices.
    parents: tuple
    witness: str
    location: cad.Location
    label: str


def validate_component_origins(value):
    if not isinstance(value, dict) or len(value) > 256:
        raise ValueError('Invalid component origin visibility settings.')
    checked = {}
    for identity, parts in value.items():
        if (not valid_component_identity(identity) or not isinstance(parts, list)
                or len(parts) > len(ORIGIN_PARTS)
                or any(not isinstance(part, str) or part not in ORIGIN_PARTS for part in parts)
                or len(parts) != len(set(parts))):
            raise ValueError('Invalid component origin visibility entry.')
        if parts:
            checked[identity] = [part for part in ORIGIN_PARTS if part in parts]
    return dict(sorted(checked.items()))


def change_origin_visibility(saved, identity, parts, visible):
    if not valid_component_identity(identity) or type(visible) is not bool:
        raise ValueError('Invalid component origin identity.')
    parts = validate_component_origins({identity: list(parts)}).get(identity, [])
    saved = validate_component_origins(saved)
    selected = set(saved.get(identity, []))
    selected = selected.union(parts) if visible else selected.difference(parts)
    if selected:
        saved[identity] = [part for part in ORIGIN_PARTS if part in selected]
    else:
        saved.pop(identity, None)
    return dict(sorted(saved.items()))


def _assembly_endpoints(step):
    if step.kind == RIGID_GROUP_KIND:
        return step.parameters['movers']
    if step.kind in ASSEMBLY_JOINT_KINDS or step.kind == PLACEMENT_KIND:
        return (step.parameters,)
    if step.kind in COMPONENT_PLACEMENT_KINDS:
        return step.parameters['placements']
    return ()


def _pose_location(pose):
    if len(pose) != 12 or not all(math.isfinite(value) for value in pose):
        raise ValueError('Invalid saved occurrence frame.')
    transform = gp_Trsf()
    transform.SetValues(*pose)
    if transform.IsNegative() or abs(transform.ScaleFactor() - 1.) > 1.e-10:
        raise ValueError('The occurrence origin requires a proper rigid frame.')
    return cad.Location(transform)


def _same_transform(a, b):
    return all(abs(a.Value(row, col) - b.Value(row, col)) <= (1.e-8 if col == 4 else 1.e-10)
               for row in (1, 2, 3) for col in (1, 2, 3, 4))


def _actual_rigid_motion(graph, before_id, after_id, members):
    before, after = graph.results.get(before_id), graph.results.get(after_id)
    if not callable(getattr(before, 'solids', None)) or not callable(getattr(after, 'solids', None)):
        return None
    old_ids, new_ids = graph.body_names.get(before_id, ()), graph.body_names.get(after_id, ())
    old, new = before.entities('Solid'), after.entities('Solid')
    if not members or len(old) != len(old_ids) or len(new) != len(new_ids):
        return None
    old_counts, new_counts = Counter(old_ids), Counter(new_ids)
    old_by_id, new_by_id = dict(zip(old_ids, old)), dict(zip(new_ids, new))
    witness = None
    for identity in sorted(members):
        if old_counts[identity] != 1 or new_counts[identity] != 1:
            return None
        a, b = old_by_id[identity], new_by_id[identity]
        if not a.IsPartner(b) or a.Orientation() != b.Orientation():
            return None
        delta = b.Location().Transformation().Multiplied(a.Location().Transformation().Inverted())
        if delta.IsNegative() or abs(delta.ScaleFactor() - 1.) > 1.e-10:
            return None
        if witness is None:
            witness = delta
        elif not _same_transform(witness, delta):
            return None
    return cad.Location(witness) if witness is not None else None


class ComponentOriginFrames:
    """Resolve visual frames from occurrence metadata and actual joint/move results.

    Never infer an origin from an arbitrary face or bounding-box center.
    A generic body transformation edits geometry within a component, while
    an explicit component pose or assembly relationship changes the frame.
    """

    def __init__(self, graph):
        self.graph = graph
        self.entries = graph.features if graph is not None else ()
        records, _, owners = component_occurrence_projection(
            SimpleNamespace(features=self.entries, results=graph.results)) if graph is not None else ({}, {}, {})
        self.records = records
        self._has_bodies = set(owners.values())
        self.rows = {step.id: row for row, step in enumerate(self.entries)}
        self.roots = {record.occurrence.identity: (row, record.occurrence)
                      for row, step in enumerate(self.entries)
                      if step.kind in _SOURCE_KINDS and (record := records.get(step.id)) is not None
                      and record.occurrence.owner_definition_id is None}
        self.linked = {record.occurrence.identity: (row, record.occurrence)
                       for row, step in enumerate(self.entries)
                       if step.kind == LINKED_KIND and (record := records.get(step.id)) is not None
                       and record.occurrence.owner_definition_id is None}
        self.nested = {record.occurrence.identity: step.id for step in self.entries
                       if step.kind == 'component_create' and (record := records.get(step.id)) is not None
                       and record.occurrence.owner_definition_id is not None}
        self._display_frames = {}
        self._group_carriers = {}
        self.poses = self._pose_events() if graph is not None else ()

    def _pose_events(self):
        events = []
        for row, step in enumerate(self.entries):
            if step.kind == MESH_COMPONENT_POSE and not step.suppressed:
                events.append((row, step, {'occurrence': step.parameters.get('occurrence')}))
            elif step.id in self.graph.results:
                events.extend((row, step, endpoint) for endpoint in _assembly_endpoints(step))
                if step.kind == POSITION_SET_KIND and self.nested:
                    # Empty intermediate assemblies have no own placement
                    # row. An explicit descendant row proves the branch was
                    # included. Use just its nearest translated ancestor.
                    keys = {item['component'] for item in step.parameters['placements']}
                    for key in keys:
                        path = self._nested_path(key)
                        if not path:
                            continue
                        parent = None
                        for item in reversed(path):
                            if item in keys:
                                parent = item
                            elif parent is not None and self.records[item].occurrence.identity not in self._has_bodies:
                                self._group_carriers[step.id, item] = parent
        return events

    def frame_with_witness(self, identity):
        """Return the exact frame and the last Timeline step that established it."""
        return self._frame_through(identity, len(self.entries))

    def linked_frame_with_witness(self, identity):
        """Resolve an instance, without changing the independent frame API."""
        entry = self.linked.get(identity)
        if entry is None:
            return None
        birth, occurrence = entry
        step = self.entries[birth]
        original = step.parameters.get('original')
        canonical = self.roots.get(original)
        if canonical is None or self.entries[canonical[0]].id != step.parameters.get('component'):
            return None
        # A linked body is created by moving an earlier body in world space.
        # Compose that transform with its original frame at the copy step,
        # not with the original's latest frame or with a geometric centroid.
        found = self._frame_through(original, birth)
        if found is None:
            return None
        _, original_pose = found
        pose = _pose_location(occurrence.pose) * original_pose
        return self._advance(identity, birth, pose, len(self.entries))

    def _nested_path(self, source_id):
        """Get the authored native parent chain, not a path through body ownership."""
        path = [source_id]
        while len(path) <= MAX_COMPONENT_NESTING + 1:
            key = path[-1]
            row, record = self.rows.get(key), self.records.get(key)
            if row is None or record is None:
                return None
            step = self.entries[row]
            if step.kind != 'component_create':
                return None
            parent_id = step.parameters.get(PARENT_COMPONENT)
            if parent_id is None:
                return tuple(path) if len(path) > 1 and record.occurrence.owner_definition_id is None else None
            parent_row, parent = self.rows.get(parent_id), self.records.get(parent_id)
            if (parent is None or parent_row is None or parent_row >= row or parent_id in path
                    or record.occurrence.owner_definition_id != parent.definition.identity):
                return None
            path.append(parent_id)
        return None

    def _follows_ancestor(self, path, parent_index, row, step, endpoint):
        """Only captured/grounded children inherit a specific assembly displacement."""
        source_id = path[0]
        if (carrier := self._group_carriers.get((step.id, source_id))) is not None:
            return endpoint.get('component') == carrier
        children = endpoint.get('children')
        if step.kind == RIGID_GROUP_KIND:
            if not isinstance(children, dict) or source_id not in children:
                return False
            return (True if children[source_id] == self.records[source_id].occurrence.identity else None)
        if step.kind == MESH_COMPONENT_POSE:
            # It only establishes an independent mesh frame. There is no
            # descendant solid-motion certificate for a grounded child.
            unsupported = True
        else:
            unsupported = step.kind not in (*COMPONENT_PLACEMENT_KINDS, *ASSEMBLY_JOINT_KINDS)
        from UI.model.component_ground import active_grounds

        grounded = active_grounds(self.entries[:row], self.graph.results)
        branches = zip(path[:parent_index], path[1:parent_index + 1], strict=True)
        for child, parent in branches:
            lock = grounded.get(child)
            if lock is None:
                return False
            if (lock.parent != parent or lock.child_occurrence != self.records[child].occurrence.identity
                    or lock.parent_occurrence != self.records[parent].occurrence.identity):
                return None
        return None if unsupported else True

    def nested_frame_with_witness(self, source_id):
        """Follow a finite native child through explicit assembly captures."""
        path = self._nested_path(source_id)
        if path is None:
            return None
        birth = self.rows[source_id]
        records = [self.records[key] for key in path]
        indices = {record.occurrence.identity: i for i, record in enumerate(records)}
        chain = tuple((key, record.occurrence.identity) for key, record in zip(path[1:], records[1:], strict=True))
        pose = _pose_location(records[0].occurrence.pose)
        witness = source_id
        for row, step, endpoint in self.poses:
            index = indices.get(endpoint.get('occurrence'))
            if index is None:
                continue
            if row <= birth:
                # Current native children are authored before an ancestor
                # has a pose; refuse a future workflow without birth proof.
                return None
            if index == 0:
                # A solved group position set gives each independent child
                # its own motion. Grounded children inherit an ancestor row.
                if step.kind != POSITION_SET_KIND or endpoint.get('component') != source_id:
                    return None
                follows = True
            else:
                follows = self._follows_ancestor(path, index, row, step, endpoint)
            if follows is None:
                return None
            if not follows:
                continue
            before = self.graph.solid_id_at(row)
            move = _actual_rigid_motion(self.graph, before, step.id, endpoint.get('members'))
            if move is None or witness == step.id:
                return None
            pose = move * pose
            witness = step.id
        label = ' / '.join(record.definition.name for record in reversed(records))
        return NestedOriginFrame(chain, witness, pose, label)

    def _frame_through(self, identity, end):
        root = self.roots.get(identity)
        if root is None or root[0] >= end:
            return None
        birth, occurrence = root
        pose = _pose_location(occurrence.pose)
        return self._advance(identity, birth, pose, end)

    def _advance(self, identity, birth, pose, end):
        witness = self.entries[birth].id
        for row, step, endpoint in self.poses:
            if row >= end:
                break
            if row <= birth or endpoint.get('occurrence') != identity:
                continue
            if step.kind == MESH_COMPONENT_POSE:
                candidate = self.graph.results.get(step.id)
                if not isinstance(candidate, MeshOccurrencePose):
                    return None
                expected = _pose_location(candidate.before.values).wrapped.Transformation()
                if not _same_transform(pose.wrapped.Transformation(), expected):
                    return None
                pose = candidate.location
            else:
                before = self.graph.solid_id_at(row)
                move = _actual_rigid_motion(self.graph, before, step.id, endpoint.get('members'))
                if move is None:
                    return None
                pose = move * pose
            witness = step.id
        return witness, pose

    def frame(self, identity):
        found = self.frame_with_witness(identity)
        return found[1] if found is not None else None

    def display_frame(self, identity):
        """Resolve viewport glyphs with the same proof used by sketch links."""
        if identity not in self._display_frames:
            try:
                if identity in self.linked:
                    witnessed = self.linked_frame_with_witness(identity)
                    result = witnessed[1] if witnessed is not None else None
                elif (source := self.nested.get(identity)) is not None:
                    nested = self.nested_frame_with_witness(source)
                    result = nested.location if nested is not None else None
                else:
                    result = self.frame(identity)
            except (ValueError, RuntimeError):
                result = None
            self._display_frames[identity] = result
        return self._display_frames[identity]
