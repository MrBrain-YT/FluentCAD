"""Temporarily draw and pick the exact saved bend references on the sheet skins."""
from dataclasses import dataclass

import numpy as np
import pyvista as pv

from UI.main.bezier_z_drag import project
from UI.main.mesh_cut_face_picker import mesh_cut_face_at_cursor
from UI.main.viewport_pick_visibility import logical_cursor


BEND_LINE_GUIDES = 'sheet-bend-line-references'
MAX_PICK_LINES = 64
_HIT_RADIUS = 9.
_TIE = 1.25


@dataclass(frozen=True)
class BendLineGuide:
    identity: tuple
    start: tuple
    end: tuple


def _closest(cursor, start, end):
    delta = end - start
    size = float(delta @ delta)
    if size < 9.:
        return None
    t = float(np.clip((cursor-start) @ delta / size, 0., 1.))
    return float(np.linalg.norm(cursor-(start+t*delta))), t


class BendLineScenePicker:
    def __init__(self, manager, part, plane, rows):
        self.manager = manager
        self.view = manager.plotter
        self.normal = np.asarray(tuple(plane.z_dir))
        self.actor = None
        self.active_keys = frozenset()
        self.skins = []
        self.rows = tuple(rows)
        if not 1 <= len(rows) <= MAX_PICK_LINES:
            return
        from build123d import GeomType

        native = part.solids()[-1]
        for face in native.faces():
            if face.geom_type != GeomType.PLANE or abs(abs(face.normal_at().dot(plane.z_dir))-1.) > 1.e-8:
                continue
            depth = plane.to_local_coords(face.center()).Z
            guides = tuple(BendLineGuide(key, tuple(a + self.normal * depth), tuple(b + self.normal * depth))
                           for key, a, b in self.rows)
            self.skins.append((face, guides))

    @property
    def available(self):
        return len(self.skins) == 2

    def show(self, eligible=None):
        if self.actor is not None or not self.available:
            return False
        # The overlay is an explicit drawing aid, not a document entity. Use
        # a tiny outward separation for depth rendering only; hit tests below
        # always use the physical, unshifted witness and the actual solid.
        keys = frozenset(row[0] for row in self.rows)
        self.active_keys = keys if eligible is None else keys.intersection(eligible)
        if not self.active_keys:
            return False
        points = []
        for face, guides in self.skins:
            outward = np.asarray(tuple(face.normal_at())) * 1.e-4
            for guide in guides:
                if guide.identity not in self.active_keys:
                    continue
                points.extend((np.asarray(guide.start)+outward, np.asarray(guide.end)+outward))
        self.actor = self.view.add_mesh(self._segments(points),
                                        name=BEND_LINE_GUIDES, color='#f8c46f', line_width=3, pickable=False,
                                        reset_camera=False, render=False)
        self.actor.UseBoundsOff()
        self.view.render()
        return True

    @staticmethod
    def _segments(points):
        mesh = pv.PolyData(np.asarray(points))
        ids = np.arange(len(points), dtype=np.int64).reshape(-1, 2)
        mesh.lines = np.column_stack((np.full(len(ids), 2), ids)).ravel()
        return mesh

    def clear(self):
        self.active_keys = frozenset()
        if self.actor is not None:
            self.view.remove_actor(self.actor, reset_camera=False, render=False)
            self.actor = None
            self.view.render()

    def hit(self, occluders):
        if self.actor is None:
            return None
        try:
            witness = mesh_cut_face_at_cursor(self.manager, occluders)
        except ValueError:
            return None
        clicked = self.manager.current_part.faces()[witness.index]
        guides = next((guides for face, guides in self.skins if face.is_same(clicked)), ())
        cursor = logical_cursor(self.view)
        if cursor is None:
            return None
        hits = []
        for guide in guides:
            if guide.identity not in self.active_keys:
                continue
            front, back = (project(self.view, point) for point in (guide.start, guide.end))
            if front is None or back is None:
                continue
            distance_and_parameter = _closest(cursor, front[:2], back[:2])
            if distance_and_parameter is None:
                continue
            distance, parameter = distance_and_parameter
            if distance <= _HIT_RADIUS:
                # Prove the snapped screen point separately. A nearby click
                # on the right face does not make an occluded guide selectable.
                snapped = front[:2] + parameter*(back[:2]-front[:2])
                width, height = self.view.ren_win.GetSize()
                x = float(snapped[0]*width/self.view.width())
                y = float(height-1-snapped[1]*height/self.view.height())
                if not (0. <= x < width and 0. <= y < height):
                    continue
                try:
                    snap = mesh_cut_face_at_cursor(self.manager, occluders, display_position=(x, y))
                except ValueError:
                    continue
                if snap.index == witness.index and snap.actor is witness.actor:
                    hits.append((distance, guide.identity))
        hits.sort(key=lambda hit: hit[0])
        if not hits or len(hits)>1 and hits[1][0]-hits[0][0] < _TIE:
            return None
        return hits[0][1]
