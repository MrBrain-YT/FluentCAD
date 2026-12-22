"""Frame and saved visual visibility of native root occurrence origins."""

from collections import Counter
import math
from types import SimpleNamespace

import build123d as cad
from OCP.gp import gp_Trsf

from UI.model.component_graph import (
    ASSEMBLY_JOINT_KINDS, DETACHED_KIND, EXTERNAL_KIND, RIGID_GROUP_KIND,
    component_occurrence_projection, valid_component_identity,
)
from UI.model.mesh_component_motion import MESH_COMPONENT_POSE, MeshOccurrencePose
from UI.model.component_placement import (
    COMPONENT_PLACEMENT_KINDS, PLACEMENT_KIND,
)


ORIGIN_PARTS = ('point', 'X', 'Y', 'Z', 'XY', 'XZ', 'YZ')
COMPONENT_ORIGIN_ARCHIVE_VERSION = 311
_SOURCE_KINDS = frozenset({'component_create', EXTERNAL_KIND, DETACHED_KIND})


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
    old, new = list(before.solids()), list(after.solids())
    if not members or len(old) != len(old_ids) or len(new) != len(new_ids):
        return None
    old_counts, new_counts = Counter(old_ids), Counter(new_ids)
    old_by_id, new_by_id = dict(zip(old_ids, old)), dict(zip(new_ids, new))
    witness = None
    for identity in sorted(members):
        if old_counts[identity] != 1 or new_counts[identity] != 1:
            return None
        a, b = old_by_id[identity].wrapped, new_by_id[identity].wrapped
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
        records, _, _ = component_occurrence_projection(
            SimpleNamespace(features=self.entries, results=graph.results)) if graph is not None else ({}, {}, {})
        self.roots = {record.occurrence.identity: (row, record.occurrence)
                      for row, step in enumerate(self.entries)
                      if step.kind in _SOURCE_KINDS and (record := records.get(step.id)) is not None
                      and record.occurrence.owner_definition_id is None}
        self.poses = self._pose_events() if graph is not None else ()

    def _pose_events(self):
        events = []
        for row, step in enumerate(self.entries):
            if step.kind == MESH_COMPONENT_POSE and not step.suppressed:
                events.append((row, step, {'occurrence': step.parameters.get('occurrence')}))
            elif step.id in self.graph.results:
                events.extend((row, step, endpoint) for endpoint in _assembly_endpoints(step))
        return events

    def frame_with_witness(self, identity):
        """Return the exact frame and the last Timeline step that established it."""
        if identity not in self.roots:
            return None
        birth, occurrence = self.roots[identity]
        witness = self.entries[birth].id
        pose = _pose_location(occurrence.pose)
        for row, step, endpoint in self.poses:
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
