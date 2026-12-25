"""Short-lived exact 3D texture anchor picking inside Appearance."""

from dataclasses import dataclass
import math

import numpy as np
import pyvista as pv

from UI.model.procedural_texture_alignment import align_pattern_without_rescale, reposition_pattern_origin
from UI.model.procedural_texture_placement import fit_pattern_repeat
from UI.model.texture_placement import chart_anchor, center_placement, exact_texture_hit, fit_image_between


_PATTERN_MODES = frozenset({'pattern_fit', 'pattern_align', 'pattern_origin'})
_TWO_POINT_MODES = frozenset({'fit', 'pattern_fit', 'pattern_align'})


@dataclass
class _PickDraft:
    dialog: object
    part: object
    face: int
    chart: object
    recipe: dict
    mode: str
    editor: object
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

    def active_for(self, editor):
        return self.draft is not None and self.draft.editor is editor

    def start(self, mode):
        self.cancel()
        panel = self.owner
        procedural = mode in _PATTERN_MODES
        editor = panel.pattern_editor if procedural else panel.image_pattern_editor
        invalid = ('Select one visible face and reopen the pattern editor.' if procedural else
                   'Select one visible face and reopen the image texture editor.')
        if ((mode not in ('center', 'fit') and not procedural) or not panel._current_scene() or not panel._face_mode
                or len(panel.targets) != 1 or editor.isHidden() or editor.review_targets != panel.targets):
            editor.set_error(invalid)
            return False
        face, = panel.targets
        if panel._body_from_face(face) is None:
            editor.set_error(invalid)
            return False
        try:
            recipe = editor.settings()
            if recipe is None:
                raise ValueError('Choose an image first.')
            if mode == 'fit' and 'repeat_count' in recipe:
                raise ValueError('Turn off fitted repeats before placing the image by two points.')
            if procedural and ('repeat_count' in recipe or 'repeat_count_v' in recipe):
                raise ValueError('Turn off fitted repeats before using on-face pattern placement.')
            chart = panel.browser.face_appearance_index(panel.bodies).pattern_frame(face, recipe)
        except (ValueError, RuntimeError) as error:
            editor.set_error(str(error))
            return False
        self.draft = _PickDraft(panel, panel.part, face, chart, recipe, mode, editor)
        hint = {'center': 'Click the image center on the selected face.',
                'fit': 'Click the first end of the image midline.',
                'pattern_fit': 'Click the start of one repeat on the selected face.',
                'pattern_align': 'Click the start of the pattern direction.',
                'pattern_origin': 'Click the new pattern origin on the selected face.'}
        editor.set_placement_hint(hint[mode])
        panel.owner.plotter.setFocus()
        return True

    def cancel(self):
        draft = self.draft
        self.draft = None
        if self.marker is not None:
            self.owner.manager.plotter.remove_actor(self.marker, render=False)
            self.marker = None
            self.owner.manager.plotter.render()
        if draft is not None:
            draft.editor.set_placement_hint('')
        return draft is not None

    def _still_reviewed(self, draft):
        panel = self.owner
        if (panel.part is not draft.part or not panel._current_scene() or not panel._face_mode
                or panel.targets != {draft.face} or draft.editor.isHidden()
                or draft.editor.review_targets != {draft.face} or panel._body_from_face(draft.face) is None):
            return False
        try:
            return draft.editor.settings() == draft.recipe
        except (ValueError, RuntimeError):
            return False

    def accept_click(self):
        draft = self.draft
        if draft is None:
            return False
        panel, editor = self.owner, draft.editor
        if not self._still_reviewed(draft):
            self.cancel()
            editor.set_error('The model or pattern settings changed. Start texture placement again.'
                             if draft.mode in _PATTERN_MODES
                             else 'The model or image settings changed. Start texture placement again.')
            return True
        manager = panel.manager
        position = manager.plotter.iren.get_event_position()
        if manager._get_face_under_mouse()[0] != draft.face:
            editor.set_error('Click the selected face, not a neighboring face.')
            return True
        approx = tuple(manager.cell_picker.GetPickPosition())
        native = draft.part.faces()[draft.face]
        try:
            near, far = display_pick_ray(manager.plotter.renderer, position)
            scale = getattr(draft.chart, 'width', None) or math.sqrt(max(1e-8, native.area))
            hit = exact_texture_hit(native, near, far, approx, tolerance=min(10., max(.02, scale * .015)))
            anchor = chart_anchor(draft.chart, hit)
            if draft.mode in _TWO_POINT_MODES and draft.first is None:
                cloud = pv.PolyData(np.asarray([hit], dtype=np.float64))
                self.marker = manager.plotter.add_mesh(
                    cloud, name='texture_placement_first_point', point_size=11., color='#ffbe55',
                    render_points_as_spheres=True, pickable=False, reset_camera=False, render=False,
                    lighting=False, show_scalar_bar=False)
                self.marker.UseBoundsOff()
                draft.first = anchor
                hint = {'fit': 'Click the second end of the image midline.',
                        'pattern_fit': 'Click the end of the same repeat.',
                        'pattern_align': 'Click the end of the pattern direction.'}
                editor.set_placement_hint(hint[draft.mode])
                editor.set_error('')
                manager.plotter.render()
                return True
            if draft.mode == 'pattern_fit':
                editor.apply_placement(fit_pattern_repeat(draft.chart, draft.recipe, draft.first, anchor))
            elif draft.mode == 'pattern_align':
                editor.apply_placement(align_pattern_without_rescale(draft.chart, draft.recipe, draft.first, anchor))
            elif draft.mode == 'pattern_origin':
                editor.apply_placement(reposition_pattern_origin(draft.chart, draft.recipe, anchor))
            else:
                result = (center_placement(anchor) if draft.mode == 'center' else
                          fit_image_between(draft.chart, draft.first, anchor,
                                            across_seam=draft.recipe.get('across_seam') is True))
                editor.apply_placement(result)
        except (ValueError, RuntimeError) as error:
            editor.set_error(str(error))
            return True
        self.cancel()
        editor.set_error('')
        editor.setFocus()
        return True
