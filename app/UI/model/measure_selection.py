"""Resolve read-only Measure picks without changing editor selection filters."""

from dataclasses import dataclass
from math import isfinite
from numbers import Integral

import numpy as np
import pyvista as pv

import build123d as cad
from vtkmodules.util.numpy_support import vtk_to_numpy
from vtkmodules.vtkCommonDataModel import vtkDataSet

_MODES = {
    'geometry': frozenset(('face', 'edge', 'vertex', 'profile')),
    **{kind: frozenset((kind,)) for kind in ('face', 'edge', 'vertex', 'body', 'profile')},
}


def visible_profile_actors(manager):
    """Return only real, displayed Sketch profile actors (not tool temporaries)."""
    actors = manager.plotter.actors
    return {actor: index for index, profile in enumerate(getattr(manager, 'profiles', ()))
            if not profile.get('temporary') and (actor := actors.get(profile['name'])) is not None
            and actor.GetVisibility() and actor.GetPickable()}


@dataclass(frozen=True)
class MeasureTarget:
    kind: str
    identity: int | tuple
    geometry: object


class MeasureSelection:
    """Hold canonical CAD geometry for the life of one Measure panel."""

    def __init__(self, manager, *, point_picker=None):
        self.manager = manager
        self.point_picker = point_picker
        self.source = manager.current_part
        self._geometry = {}
        self._face_bodies = None
        self._visible_stamp = None
        self._visible_body_ids = frozenset()
        self._snap_points = {}
        self._snap_face = None
        self._snap_view = None

    def _index(self, kind, value):
        if kind == 'profile':
            if self.manager.current_part is not self.source:
                return None
            return MeasureTarget(kind, value, self.manager.profiles[value]['face'])
        if self.source is None or self.manager.current_part is not self.source:
            return None
        if kind == 'vertex':
            point = tuple(map(float, value))
            if len(point) != 3:
                return None
            return MeasureTarget(kind, point, cad.Vertex(*point))
        if not isinstance(value, Integral):
            return None
        value = int(value)
        if kind not in self._geometry:
            channel = {'body': 'solids', 'face': 'faces', 'edge': 'edges'}.get(kind)
            if channel is None:
                return None
            self._geometry[kind] = tuple(getattr(self.source, channel)())
        geometry = self._geometry[kind]
        if 0 <= value < len(geometry):
            return MeasureTarget(kind, value, geometry[value])
        return None

    def _distinct(self, pairs):
        seen, targets = set(), []
        for kind, value in pairs:
            target = self._index(kind, value)
            if target is not None and (identity := (kind, target.identity)) not in seen:
                targets.append(target)
                seen.add(identity)
        return targets

    @property
    def current(self):
        return self.source is not None and self.manager.current_part is self.source

    def _actor(self):
        if not self.current:
            return None
        actor = self.manager.plotter.actors.get('main_part')
        return actor if actor is not None and actor.GetVisibility() else None

    def _bodies(self):
        if self._face_bodies is None:
            membership = {face: body_index for body_index, solid in enumerate(self.source.solids())
                          for face in solid.faces()}
            self._face_bodies = tuple(membership.get(face) for face in self.source.faces())
        return self._face_bodies

    def body_targets(self, identities, *, visible=True):
        targets = self._distinct(('body', identity) for identity in identities)
        if visible:
            available = self.visible_body_ids()
            return [target for target in targets if target.identity in available]
        return targets

    def edge_targets(self, identities):
        return self._visible_preselection(self._distinct(('edge', identity) for identity in identities))

    def visible_body_ids(self):
        actor = self._actor()
        if actor is None:
            return frozenset()
        source = actor.GetMapper().GetInput()
        if not isinstance(source, vtkDataSet):
            return frozenset(range(len(self.source.solids())))
        stamp = source.GetAddressAsString(''), source.GetMTime()
        if stamp != self._visible_stamp:
            ids = source.GetCellData().GetArray('face_id')
            face_owners = self._bodies()
            visible = np.unique(vtk_to_numpy(ids)) if ids is not None else ()
            found = (face_owners[i] for i in visible if 0 <= i < len(face_owners))
            self._visible_body_ids = frozenset(identity for identity in found if identity is not None)
            self._visible_stamp = stamp
        return self._visible_body_ids

    def _visible_preselection(self, targets):
        if not targets or (actor := self._actor()) is None:
            return []
        mesh = actor.GetMapper().GetInput()
        if not isinstance(mesh, vtkDataSet) or (face_ids := mesh.GetCellData().GetArray('face_id')) is None:
            return targets
        visible = set(map(int, np.unique(vtk_to_numpy(face_ids))))
        if len(visible) == len(self.source.faces()):
            return targets
        wanted = {kind for kind in ('edge', 'vertex') if any(t.kind == kind for t in targets)}
        edges, vertices = set(), set()
        if wanted:
            for index in visible:
                face_edges, face_vertices = self.manager._body_face_geometry(index)
                if 'edge' in wanted:
                    edges.update(face_edges)
                if 'vertex' in wanted:
                    vertices.update(face_vertices)
        bodies = {self._bodies()[index] for index in visible} if any(t.kind == 'body' for t in targets) else set()
        allowed = {'face': visible, 'edge': edges, 'vertex': vertices, 'body': bodies}
        return [target for target in targets if target.identity in allowed[target.kind]]

    def preselected(self, mode='geometry'):
        manager = self.manager
        kinds = _MODES[mode]
        profiles = []
        if 'profile' in kinds:
            selected = set(getattr(manager, 'selected_profile_indices', ()))
            selected.add(getattr(manager, 'selected_profile_index', None))
            profiles = self._distinct(('profile', index) for index in visible_profile_actors(manager).values()
                                      if index in selected)
        if not self.current:
            return profiles
        if mode == 'body':
            if getattr(manager, 'project_selection', None) is None:
                return []
            indices = sorted(identity for kind, identity in manager.project_selection.keys() if kind == 'body')
            return self._visible_preselection(self._distinct(('body', identity) for identity in indices))
        faces = sorted(manager.selected_face_ids)
        if manager.selected_face_id in faces and faces[0] != manager.selected_face_id:
            faces.remove(manager.selected_face_id)
            faces.insert(0, manager.selected_face_id)
        candidates = [
            *(('vertex', identity) for identity in manager.selected_vertices),
            *(('edge', identity) for identity in sorted(manager.selected_edge_indices)),
            *(('face', identity) for identity in faces),
        ]
        targets = self._distinct((kind, value) for kind, value in candidates if kind in kinds)
        return profiles + self._visible_preselection(targets)

    def clear_snap(self):
        self._snap_face = None
        self._snap_view = None

    def _face_snap_points(self, index):
        if index not in self._snap_points:
            if 'face' not in self._geometry:
                self._geometry['face'] = tuple(self.source.faces())
            face = self._geometry['face'][index]
            points = [tuple(vertex.center()) for vertex in face.vertices()]
            for edge in face.edges():
                if edge.geom_type == cad.GeomType.CIRCLE:
                    points.append(tuple(edge.arc_center))
                if edge.geom_type in (cad.GeomType.LINE, cad.GeomType.CIRCLE):
                    points.append(tuple(edge.position_at(.5)))
            if face.geom_type == cad.GeomType.PLANE:
                points.append(tuple(face.center(cad.CenterOf.MASS)))
            # Face boundaries can share vertices, and a circular edge's
            # center may also be the center of the face it bounds.
            self._snap_points[index] = tuple(dict.fromkeys(
                tuple(map(float, point)) for point in points if all(map(isfinite, point))))
        return self._snap_points[index]

    def _nearest_snap(self, points, renderer, cursor):
        # Size and tolerance both use framebuffer pixels (VTK's space).
        ratio = getattr(self.manager.plotter, 'devicePixelRatioF', None)
        best = (9. * max(1., ratio() if callable(ratio) else 1.)) ** 2
        nearest = None
        for point in points:
            renderer.SetWorldPoint(*point, 1.)
            renderer.WorldToDisplay()
            x, y, depth = renderer.GetDisplayPoint()
            if not (0. <= depth <= 1.) or not renderer.IsInViewport(round(x), round(y)):
                continue
            distance = (x - cursor[0]) ** 2 + (y - cursor[1]) ** 2
            if distance < best:
                nearest, best = point, distance
        return nearest

    def _visible_snap_points(self, actor, face):
        points = self._face_snap_points(face)
        mapper = actor.GetMapper()
        if not mapper.GetNumberOfClippingPlanes():
            return points
        planes = mapper.GetClippingPlanes()
        planes = tuple(planes.GetItem(i) for i in range(planes.GetNumberOfItems()))
        return tuple(point for point in points
                     if all(plane.EvaluateFunction(point) >= -1e-8 for plane in planes))

    def pick(self, mode='geometry', **options):
        return self.pick_with_snaps(mode, **options)[0]

    def pick_with_snaps(self, mode='geometry', *, show_snaps=False, pin=False, hide=False):
        manager = self.manager
        if mode not in _MODES:
            raise ValueError('Choose a supported measurement selection filter.')
        actor = self._actor()
        plotter = manager.plotter
        renderer, interactor = getattr(plotter, 'renderer', None), getattr(plotter, 'iren', None)
        cursor = interactor.get_event_position() if interactor is not None else None
        if renderer is not None and cursor is not None and not renderer.IsInViewport(*cursor):
            self.clear_snap()
            return None, ()
        if 'profile' in _MODES[mode] and self.manager.current_part is self.source:
            profiles = visible_profile_actors(manager)
            if profiles:
                picker = manager._pick_actor([*profiles, actor], tolerance=.006)
                if picker is not None and (profile := profiles.get(picker.GetActor())) is not None:
                    self.clear_snap()
                    return self._index('profile', profile), ()
        if actor is None or mode == 'profile':
            self.clear_snap()
            return None, ()
        points, face = (), None
        if not show_snaps or 'vertex' not in _MODES[mode]:
            self.clear_snap()
        elif renderer is not None and cursor is not None:
            view = renderer, renderer.GetViewport()
            if self._snap_view != view:
                self.clear_snap()
            if not hide:
                if not pin or self._snap_face is None:
                    face, _ = manager._get_face_under_mouse(actor)
                    self._snap_face = face if face >= 0 else None
                    self._snap_view = view
                if self._snap_face is not None:
                    points = self._visible_snap_points(actor, self._snap_face)
                    if (point := self._nearest_snap(points, renderer, cursor)) is not None:
                        return self._index('vertex', point), points
        if ('vertex' in _MODES[mode] and self.point_picker is not None
                and (point := self.point_picker()) is not None):
            return self._index('vertex', point), points
        if face is None:
            face, _ = manager._get_face_under_mouse(actor)
        if face < 0:
            return None, points
        if mode == 'body':
            bodies = self._bodies()
            return (self._index('body', bodies[face]) if face < len(bodies) else None), points
        kinds = _MODES[mode]
        if 'vertex' in kinds and (vertex := manager._vertex_on_face(face)) is not None:
            return self._index('vertex', vertex), points
        if 'edge' in kinds and (edge := manager._edge_on_face(face, tolerance=8.)) is not None:
            return self._index('edge', edge), points
        return (self._index('face', face) if 'face' in kinds else None), points

    def display_bodies(self, identities):
        actor = self._actor()
        if actor is None or not identities:
            return None
        identities = set(identities)
        face_ids = [face for face, solid in enumerate(self._bodies()) if solid in identities]
        return self.manager._face_mesh(face_ids, actor) if face_ids else None

    def display_geometry(self, target):
        """Use the displayed mesh, not a second tessellation of the BREP."""
        kind, identity = target.kind, target.identity
        if kind == 'profile':
            for actor, index in visible_profile_actors(self.manager).items():
                if index == identity:
                    mapper = actor.GetMapper()
                    mesh = mapper.GetInput() if mapper is not None else None
                    return pv.wrap(mesh) if mesh is not None else None
            return None
        actor = self._actor()
        if actor is None:
            return None
        if kind == 'vertex':
            return pv.PolyData(np.asarray([identity], dtype=float))
        if kind == 'edge':
            self.manager._cache_body_topology()
            return self.manager._edge_mesh(identity)
        ids = ([identity] if kind == 'face' else
               [face for face, solid in enumerate(self._bodies()) if solid == identity])
        return self.manager._face_mesh(ids, actor)
