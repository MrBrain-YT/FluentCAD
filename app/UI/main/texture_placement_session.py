"""Short-lived exact 3D texture anchor picking inside Appearance."""

from dataclasses import dataclass
import math

import numpy as np
import pyvista as pv

from UI.model.texture_placement import chart_anchor, center_placement, exact_texture_hit, fit_image_between


@dataclass
class _PickDraft:
    dialog: object
    part: object
    face: int
    chart: object
    recipe: dict
    mode: str
    first: object = None


def display_pick_ray(renderer, xy):
    if not renderer.IsInViewport(*xy):
        raise ValueError('Click in the main modeling viewport.')
    points = []
    for depth in (0., 1.):
        renderer.SetDisplayPoint(*xy, depth)
        renderer.DisplayToWorld()
        x, y, z, w = renderer.GetWorldPoint()
        if not w or not all(math.isfinite(v) for v in (x, y, z, w)):
            raise ValueError('The texture pick has no valid camera ray.')
        points.append((x / w, y / w, z / w))
    return tuple(points)


class TexturePlacementSession:
    def __init__(self, owner):
        self.owner = owner
        self.draft = None
        self.marker = None

    @property
    def editor(self):
        return self.owner.image_pattern_editor

    def start(self, mode):
        self.cancel()
        panel = self.owner
        if (mode not in ('center', 'fit') or not panel._current_scene() or not panel._face_mode
                or len(panel.targets) != 1 or self.editor.isHidden()
                or self.editor.review_targets != panel.targets):
            self.editor.set_error('Select one visible face and reopen the image texture editor.')
            return False
        face, = panel.targets
        if panel._body_from_face(face) is None:
            self.editor.set_error('Select one visible face and reopen the image texture editor.')
            return False
        try:
            recipe = self.editor.settings()
            if recipe is None:
                raise ValueError('Choose an image first.')
            if mode == 'fit' and 'repeat_count' in recipe:
                raise ValueError('Turn off fitted repeats before placing the image by two points.')
            chart = panel.browser.face_appearance_index(panel.bodies).pattern_frame(face, recipe)
        except (ValueError, RuntimeError) as error:
            self.editor.set_error(str(error))
            return False
        self.draft = _PickDraft(panel, panel.part, face, chart, recipe, mode)
        self.editor.set_placement_hint('Click the image center on the selected face.' if mode == 'center' else
                                       'Click the first end of the image midline.')
        panel.owner.plotter.setFocus()
        return True

    def cancel(self):
        active = self.draft is not None
        self.draft = None
        if self.marker is not None:
            self.owner.manager.plotter.remove_actor(self.marker, render=False)
            self.marker = None
            self.owner.manager.plotter.render()
        if active:
            self.editor.set_placement_hint('')
        return active

    def _still_reviewed(self, draft):
        panel = self.owner
        if (panel.part is not draft.part or not panel._current_scene() or not panel._face_mode
                or panel.targets != {draft.face} or self.editor.isHidden() or
                panel._body_from_face(draft.face) is None):
            return False
        try:
            return self.editor.settings() == draft.recipe
        except (ValueError, RuntimeError):
            return False

    def accept_click(self):
        draft = self.draft
        if draft is None:
            return False
        panel = self.owner
        if not self._still_reviewed(draft):
            self.cancel()
            self.editor.set_error('The model or image settings changed. Start texture placement again.')
            return True
        manager = panel.manager
        position = manager.plotter.iren.get_event_position()
        if manager._get_face_under_mouse()[0] != draft.face:
            self.editor.set_error('Click the selected face, not a neighboring face.')
            return True
        approx = tuple(manager.cell_picker.GetPickPosition())
        native = draft.part.faces()[draft.face]
        try:
            near, far = display_pick_ray(manager.plotter.renderer, position)
            scale = getattr(draft.chart, 'width', None) or math.sqrt(max(1e-8, native.area))
            hit = exact_texture_hit(native, near, far, approx, tolerance=min(10., max(.02, scale * .015)))
            anchor = chart_anchor(draft.chart, hit)
            if draft.mode == 'fit' and draft.first is None:
                cloud = pv.PolyData(np.asarray([hit], dtype=np.float64))
                self.marker = manager.plotter.add_mesh(
                    cloud, name='texture_placement_first_point', point_size=11., color='#ffbe55',
                    render_points_as_spheres=True, pickable=False, reset_camera=False, render=False,
                    lighting=False, show_scalar_bar=False)
                self.marker.UseBoundsOff()
                draft.first = anchor
                self.editor.set_placement_hint('Click the second end of the image midline.')
                self.editor.set_error('')
                manager.plotter.render()
                return True
            result = (center_placement(anchor) if draft.mode == 'center' else
                      fit_image_between(draft.chart, draft.first, anchor,
                                        across_seam=draft.recipe.get('across_seam') is True))
            self.editor.apply_placement(result)
        except (ValueError, RuntimeError) as error:
            self.editor.set_error(str(error))
            return True
        self.cancel()
        self.editor.set_error('')
        self.editor.setFocus()
        return True
