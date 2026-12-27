"""Reviewed point-only Project to Surface, independent of the curve picker."""
from copy import deepcopy
from dataclasses import replace
from math import dist
from typing import Callable, NamedTuple

from PySide6 import QtCore, QtWidgets
import pyvista as pv

from UI.main.sketch_point_projection_direction import PointProjectionDirection, point_axis_choices
from UI.main.sketch_point_surface_pick import NamedSketchPointPick, PointSurfaceFacePick
from UI.main.sketch_tool_settings import SketchModifierPanel
from UI.model.conical_surface_offset import conical_sector
from UI.model.cylindrical_surface_offset import cylindrical_rectangle
from UI.model.project_to_surface import (
    make_bezier_point_projection, make_conical_point_projection, make_cylindrical_point_projection, make_planar_datum_projection,
    make_planar_point_projection, make_rectangular_bezier_point_projection,
    make_spherical_patch_point_projection, make_spherical_point_projection,
    make_spherical_polar_patch_point_projection, make_spherical_sector_point_projection,
    make_toroidal_point_projection,
    same_surface_projection,
)
from UI.model.sketch_round_vertex_projection import CURVED_VERTEX_CLOSEST_MODES, curved_vertex_link_family
from UI.model.sketch_bezier_point_projection import bezier_point_domain, rectangular_bezier_point_domain
from UI.model.sketch_round_point_recipe import (
    BEZIER_POINT_RECIPE, CONICAL_POINT_RECIPE, CYLINDRICAL_POINT_RECIPE, RECTANGULAR_BEZIER_POINT_RECIPE,
    ROUND_POINT_RECIPE_BY_MODE, ROUND_POINT_RECIPES,
    SPHERICAL_PATCH_POINT_RECIPE, SPHERICAL_POINT_RECIPE, SPHERICAL_POLAR_PATCH_POINT_RECIPE,
    SPHERICAL_SECTOR_POINT_RECIPE, TOROIDAL_POINT_RECIPE,
)
from UI.model.sketch_lost_projections import (
    check_lost_relink_pick, detach_sketch_links, lost_planar_projection_point, relink_lost_projection,
)
from UI.model.sketch_planar_point_projection import (
    DATUM_POINT_KIND, PLANAR_DATUM_POINT_CLOSEST, PLANAR_POINT_CLOSEST, PLANAR_POINT_MODES, PLANAR_POINT_VECTOR_MODES,
    named_planar_source_point, native_datum_source_point,
)
from UI.model.sketch_planar_elliptic_point import PLANAR_ELLIPTIC_POINT_REGION, planar_elliptic_point_region
from UI.model.sketch_planar_round_point import PLANAR_ROUND_POINT_REGION, planar_round_point_kind
from UI.model.sketch_projection_support import projection_support_faces
from UI.model.sketch_projection_support_overlay import ProjectionSupportOverlay
from UI.model.sketch_spherical_patch_point import spherical_patch_point_domain
from UI.model.sketch_spherical_point_projection import spherical_point_domain
from UI.model.sketch_spherical_polar_patch_point import spherical_polar_patch_point_domain
from UI.model.sketch_spherical_sector_point import spherical_sector_point_domain
from UI.model.sketch_toroidal_point_projection import TOROIDAL_POINT_REGION, toroidal_point_region


DATUM_PICK_ITEM = '@construction-point'


class _RoundFaceOptions(NamedTuple):
    validate: Callable
    project: Callable
    face_label: str
    direction_error: str
    preview: str


_ROUND_FACE_OPTIONS = {
    CYLINDRICAL_POINT_RECIPE: _RoundFaceOptions(cylindrical_rectangle, make_cylindrical_point_projection, 'Cylindrical side {number}',
                 'Cylindrical point projection requires Closest Point. Vector modes need a planar face.',
                 'Closest point on cylinder: X {x:.3f}, Y {y:.3f}, Z {z:.3f} mm.'),
    CONICAL_POINT_RECIPE: _RoundFaceOptions(conical_sector, make_conical_point_projection, 'Conical side {number}',
             'Conical point projection requires Closest Point. Vector modes need a planar face.',
             'Closest point on cone: X {x:.3f}, Y {y:.3f}, Z {z:.3f} mm.'),
    SPHERICAL_POINT_RECIPE: _RoundFaceOptions(spherical_point_domain, make_spherical_point_projection, 'Spherical face {number}',
               'Spherical point projection requires Closest Point. Vector modes need a planar face.',
               'Closest point on sphere: X {x:.3f}, Y {y:.3f}, Z {z:.3f} mm.'),
    SPHERICAL_SECTOR_POINT_RECIPE: _RoundFaceOptions(
        spherical_sector_point_domain, make_spherical_sector_point_projection, 'Spherical sector face {number}',
        'Spherical point projection requires Closest Point. Vector modes need a planar face.',
        'Closest point on spherical sector: X {x:.3f}, Y {y:.3f}, Z {z:.3f} mm.'),
    SPHERICAL_PATCH_POINT_RECIPE: _RoundFaceOptions(
        spherical_patch_point_domain, make_spherical_patch_point_projection, 'Spherical patch face {number}',
        'Spherical point projection requires Closest Point. Vector modes need a planar face.',
        'Closest point on four-sided spherical patch: X {x:.3f}, Y {y:.3f}, Z {z:.3f} mm.'),
    SPHERICAL_POLAR_PATCH_POINT_RECIPE: _RoundFaceOptions(
        spherical_polar_patch_point_domain, make_spherical_polar_patch_point_projection,
        'Spherical patch with one pole {number}',
        'Spherical point projection requires Closest Point. Vector modes need a planar face.',
        'Closest point on polar spherical patch: X {x:.3f}, Y {y:.3f}, Z {z:.3f} mm.'),
    TOROIDAL_POINT_RECIPE: _RoundFaceOptions(
        toroidal_point_region, make_toroidal_point_projection, 'Toroidal face {number}',
        'Toroidal point projection requires Closest Point. Vector modes need a planar face.',
        'Closest point on torus: X {x:.3f}, Y {y:.3f}, Z {z:.3f} mm.'),
    BEZIER_POINT_RECIPE: _RoundFaceOptions(
        bezier_point_domain, make_bezier_point_projection, 'Bézier face {number}',
        'Bézier point projection requires Closest Point. Vector modes need a planar face.',
        'Closest point on Bézier face: X {x:.3f}, Y {y:.3f}, Z {z:.3f} mm.'),
    RECTANGULAR_BEZIER_POINT_RECIPE: _RoundFaceOptions(
        rectangular_bezier_point_domain, make_rectangular_bezier_point_projection, 'Trimmed Bézier face {number}',
        'Bézier point projection requires Closest Point. Vector modes need a planar face.',
        'Closest point on trimmed Bézier face: X {x:.3f}, Y {y:.3f}, Z {z:.3f} mm.'),
}
_ROUND_FACE_KINDS = tuple(dict.fromkeys(recipe.face_kind.name for recipe in _ROUND_FACE_OPTIONS))


def point_sources(graph, receiver, modes=PLANAR_POINT_MODES):
    sources = {}
    if graph is None:
        return sources
    kinds = set(modes)
    datum_enabled = PLANAR_DATUM_POINT_CLOSEST in kinds or any(recipe.datum_mode in kinds for recipe in ROUND_POINT_RECIPES)
    named_enabled = PLANAR_POINT_CLOSEST in kinds or any(recipe.named_mode in kinds for recipe in ROUND_POINT_RECIPES)
    for feature in graph.features:
        if feature.id == receiver:
            break
        sketch = graph.results.get(feature.id)
        if (datum_enabled and feature.kind == DATUM_POINT_KIND
                and native_datum_source_point(sketch) is not None):
            sources[feature.id] = (feature.name, (DATUM_PICK_ITEM,))
            continue
        state = getattr(sketch, 'constraint_status', None)
        if named_enabled and feature.kind == 'planar_sketch' and state is not None:
            names = tuple(name for name in state.points if named_planar_source_point(sketch, name) is not None)
            if names:
                sources[feature.id] = (feature.name, names)
    return sources


def _round_face_options(face, required_recipe=None, torus_region=None):
    for recipe, options in _ROUND_FACE_OPTIONS.items():
        if recipe.face_kind != face.geom_type or (required_recipe is not None and recipe != required_recipe):
            continue
        try:
            domain = options.validate(face)
            if torus_region is not None and (recipe is not TOROIDAL_POINT_RECIPE or torus_region != domain):
                continue
        except (ValueError, RuntimeError):
            continue
        return options
    return None


def _supported_point_face(face, kinds, round_recipe, torus_region):
    kind = face.geom_type.name
    return kind in kinds and (kind == 'PLANE' or _round_face_options(face, round_recipe, torus_region) is not None)


def point_projection_supports(graph, receiver, *, kinds=('PLANE', *_ROUND_FACE_KINDS),
                              match_planar_region=False, planar_region=None, elliptic_region=None,
                              round_recipe=None, torus_region=None):
    targets = {}
    if graph is None:
        return targets
    for feature in graph.features:
        if feature.id == receiver:
            break
        result = graph.results.get(feature.id)
        faces = tuple(i for i, face in enumerate(projection_support_faces(result))
                      if _supported_point_face(face, kinds, round_recipe, torus_region) and (
                          not match_planar_region or face.geom_type.name != 'PLANE'
                          or (planar_round_point_kind(face) == planar_region
                              and planar_elliptic_point_region(face) == elliptic_region)))
        if faces:
            targets[feature.id] = (feature.name, faces)
    return targets


def planar_supports(graph, receiver, *, match_planar_region=False, planar_region=None, elliptic_region=None):
    return point_projection_supports(graph, receiver, kinds=('PLANE',),
                                     match_planar_region=match_planar_region, planar_region=planar_region,
                                     elliptic_region=elliptic_region)


class PointSurfaceSession:
    command = 'project_surface_point'
    source_locked = False
    target_locked = False
    empty_catalog_message = 'Choose an earlier source point and a supported planar or round face.'
    face_field = 'Support face'
    face_pick_prompt = 'Click a supported planar or round face of the highlighted target.'
    selection_prompt = 'Choose a source point and a supported planar or round face.'
    overlap_message = 'Several named points overlap here. Choose a name from the list.'

    def __init__(self, manager, translate, *, repair_id=None):
        self.manager = manager
        self.translate = translate
        self.edit_id = manager.history_edit_id
        self.installed = manager.history_edit_graph if self.edit_id is not None else manager.parametric_graph
        self.baseline = self.installed.to_data() if self.installed is not None else None
        self.repair_id = repair_id
        self.last_point = (lost_planar_projection_point(self.installed, self.edit_id, repair_id)
                           if repair_id is not None and self.edit_id is not None else None)
        if repair_id is not None and self.last_point is None:
            raise ValueError('The selected point projection is no longer available to relink.')
        self.original_mode = self.original_planar_region = self.original_elliptic_region = None
        self.original_torus_region = None
        if repair_id is not None:
            receiver = self.installed.feature_step(self.edit_id)
            original = next(link for link in receiver.parameters['links'] if link['id'] == repair_id)
            self.original_mode = original['direction_mode']
            self.original_planar_region = original.get(PLANAR_ROUND_POINT_REGION)
            self.original_elliptic_region = original.get(PLANAR_ELLIPTIC_POINT_REGION)
            self.original_torus_region = original.get(TOROIDAL_POINT_REGION)
            source_modes = (self.original_mode,)
        else:
            source_modes = PLANAR_POINT_MODES
        self.sources = self.catalog_sources(self.installed, self.edit_id, source_modes)
        self.targets = self.catalog_targets(self.installed, self.edit_id)
        if not self.sources or not self.targets:
            raise ValueError(self.empty_catalog_message)
        self.graph, self.receiver = ((self.installed, self.edit_id) if self.edit_id is not None
                                     else manager.new_sketch_candidate(allow_empty=True))
        self.markers = []
        self.face_pick = PointSurfaceFacePick(manager)
        self.point_pick = NamedSketchPointPick(manager)
        self.face_outline = ProjectionSupportOverlay(manager)
        self.preview_key = None
        self.review = None
        self.panel = None

    @staticmethod
    def catalog_sources(graph, receiver, modes):
        return point_sources(graph, receiver, modes)

    def catalog_targets(self, graph, receiver):
        if self.original_mode is None:
            return point_projection_supports(graph, receiver)
        recipe = ROUND_POINT_RECIPE_BY_MODE.get(self.original_mode)
        if recipe is not None:
            return point_projection_supports(graph, receiver, kinds=(recipe.face_kind.name,), round_recipe=recipe,
                                             torus_region=self.original_torus_region)
        return planar_supports(graph, receiver, match_planar_region=True, planar_region=self.original_planar_region,
                               elliptic_region=self.original_elliptic_region)

    def label_face(self, target, index):
        face = projection_support_faces(self.graph.results.get(target))[index]
        options = _round_face_options(face, ROUND_POINT_RECIPE_BY_MODE.get(self.original_mode),
                                      self.original_torus_region)
        if options is not None:
            label = options.face_label
        elif (region := planar_elliptic_point_region(face)) is not None:
            label = ('Elliptical face with openings {number}' if sum(region.values())
                     else 'Elliptical planar face {number}')
        else:
            label = {'disk': 'Circular planar face {number}', 'annulus': 'Planar ring face {number}'}.get(
                planar_round_point_kind(face), 'Face {number}')
        return self.translate(label).format(number=index + 1)

    def title(self):
        return 'Relink Projected Point' if self.repair_id is not None else 'Point to Surface'

    def source_label(self):
        return ('Source sketch or construction point' if any(
            names == (DATUM_PICK_ITEM,) for _, names in self.sources.values()) else 'Source sketch')

    def point_label(self):
        return 'Named sketch point'

    def point_options(self, source):
        return tuple((name, self.translate('Construction point') if name == DATUM_PICK_ITEM else name)
                     for name in self.sources.get(source, ('', ()))[1])

    def current(self):
        manager = self.manager
        return (manager.sketch_editing and manager.history_edit_id == self.edit_id
                and (manager.history_edit_graph if self.edit_id is not None else manager.parametric_graph) is self.installed)

    def clipping_bounds(self):
        points = list(self.point_pick.positions.values())
        if self.markers and self.review is not None:
            points.extend(self.review[2:4])
            if self.last_point is not None:
                points.append(self.last_point)
        if self.face_pick.actor is not None:
            bounds = self.face_pick.actor.GetBounds()
            points.extend((bounds[::2], bounds[1::2]))
        if not points:
            return None
        return tuple(v for axis in zip(*points, strict=True) for v in (min(axis), max(axis)))

    def _render_with_picks(self):
        self.manager.refresh_camera_clipping()
        self.manager.plotter.render()

    def clear_preview(self, render=True):
        if self.markers:
            for marker in self.markers:
                self.manager.highlight_renderer.RemoveActor(marker)
            self.markers.clear()
            if render and not getattr(self.manager.plotter, '_closed', False):
                self._render_with_picks()
        self.preview_key = None

    def _outline(self, hover=None):
        target = self.panel.target.currentData()
        index = self.panel.face.currentData()
        choice = (target, index) if target is not None and index is not None else None
        self.face_outline.refresh(self.graph, (choice,) if choice else (), target,
                                  focus=choice, hover=(target, hover) if hover is not None else None)

    def _pick_buttons(self):
        panel = self.panel
        panel.pick_face.setText(self.translate('Stop picking face' if self.face_pick.actor is not None
                                               else 'Pick Face in Viewport'))
        panel.pick_point.setText(self.translate('Stop picking point' if self.point_pick.source is not None
                                                else 'Pick Point in Viewport'))
        panel.pick_face.setEnabled(not self.target_locked and self.current() and panel.target.currentData() in self.targets)
        panel.pick_point.setEnabled(not self.source_locked and self.current()
                                    and bool(self.point_options(panel.source.currentData())))

    def toggle_point_pick(self):
        panel = self.panel
        if panel is None or self.source_locked:
            return False
        if self.point_pick.source is not None:
            return self.refresh_preview()
        source = panel.source.currentData()
        if not self.current() or source not in self.sources:
            return False
        result = self.graph.results.get(source)
        positions = {}
        for name, _ in self.point_options(source):
            if (position := self.source_point(self.graph, source, name)) is not None:
                positions[name] = tuple(position)
        try:
            self.point_pick.begin(source, result, positions)
        except (ValueError, RuntimeError) as exc:
            panel.set_message(self.translate(str(exc)))
            return False
        self.face_pick.close()
        self.clear_preview(render=False)
        panel.apply_button.setEnabled(False)
        self._pick_buttons()
        self._outline()
        panel.set_message(self.translate('Click a highlighted point. Points are shown in front of other geometry.'))
        self._render_with_picks()
        return True

    def _point_candidates(self):
        source = self.panel.source.currentData()
        if self.current() and source == self.point_pick.source:
            return self.point_pick.candidates(self.graph.results.get(source))
        return ()

    def _point_prompt(self, names):
        message = (self.overlap_message if len(names) > 1
                   else 'Click the highlighted point to preview the projection.' if names
                   else 'Click a highlighted point. Points are shown in front of other geometry.')
        self.panel.set_message(self.translate(message))

    def _select_point(self):
        panel = self.panel
        if not self.current() or self.graph.results.get(self.point_pick.source) is not self.point_pick.result:
            return self._invalid_pick()
        names = self._point_candidates()
        if len(names) != 1:
            self._point_prompt(names)
            return False
        index = panel.point.findData(names[0])
        if index < 1:
            return self._invalid_pick()
        with QtCore.QSignalBlocker(panel.point):
            panel.point.setCurrentIndex(index)
        self.refresh_preview()
        return True

    def _invalid_pick(self):
        self.face_pick.close()
        self.point_pick.close()
        self.face_outline.clear(render=False)
        self.clear_preview(render=False)
        self.review = None
        self._pick_buttons()
        self.panel.pick_face.setEnabled(False)
        self.panel.pick_point.setEnabled(False)
        self.panel.apply_button.setEnabled(False)
        self.panel.set_message(self.translate('The sketch changed. Reopen Point to Surface.'))
        self._render_with_picks()
        return False

    def toggle_face_pick(self):
        panel = self.panel
        if panel is None or self.target_locked:
            return False
        if self.face_pick.actor is not None:
            self.face_pick.close()
            return self.refresh_preview()
        target = panel.target.currentData()
        if not self.current() or target not in self.targets:
            return False
        try:
            self.face_pick.begin(target, self.graph.results.get(target))
        except (ValueError, RuntimeError) as exc:
            panel.set_message(self.translate(str(exc)))
            return False
        self.point_pick.close()
        self.clear_preview(render=False)
        panel.apply_button.setEnabled(False)
        self._pick_buttons()
        panel.set_message(self.translate(self.face_pick_prompt))
        self._render_with_picks()
        return True

    def close(self):
        self.face_pick.close()
        self.point_pick.close()
        self.face_outline.clear(render=False)
        self.clear_preview(render=False)
        self.review = None
        self.panel = None
        self._render_with_picks()

    def _picked_face(self):
        panel = self.panel
        if panel is None or not self.current():
            return None
        target = panel.target.currentData()
        if self.face_pick.target != target or target not in self.targets:
            return None
        return self.face_pick.face_at_pointer(self.graph.results.get(target))

    def hover(self):
        if self.panel is None:
            return
        if not self.current():
            self.refresh_preview()
        elif self.point_pick.source is not None:
            names = self._point_candidates()
            if self.point_pick.shade(names):
                self._point_prompt(names)
                self.manager.plotter.render()
        elif self.face_pick.actor is not None:
            index = self._picked_face()
            target = self.face_pick.target
            self._outline(index if index in self.targets[target][1] else None)
        elif self.review is not None and not self.markers and not self.manager.control_modifier_active():
            self.refresh_preview()

    def apply(self):
        if self.panel is None:
            return False
        if self.point_pick.source is not None:
            return self._select_point()
        if self.face_pick.actor is None:
            return False
        target = self.face_pick.target
        if not self.current() or self.graph.results.get(target) is not self.face_pick.result:
            return self._invalid_pick()
        index = self._picked_face()
        if index not in self.targets[target][1]:
            self.panel.set_message(self.translate(self.face_pick_prompt))
            return False
        panel = self.panel
        self.face_pick.close()
        match = panel.face.findData(index)
        if match > 0:
            with QtCore.QSignalBlocker(panel.face):
                panel.face.setCurrentIndex(match)
            # Selecting a support only updates preview; Apply remains explicit.
            self.refresh_preview()
            return True
        self.refresh_preview()
        return False

    def source_point(self, graph, source, name):
        result = graph.results.get(source)
        if name != DATUM_PICK_ITEM:
            return named_planar_source_point(result, name)
        step = graph.feature_step(source)
        return native_datum_source_point(result) if step is not None and step.kind == DATUM_POINT_KIND else None

    def build(self, graph, choice, link_id=None):
        source, name, target, index = choice
        identifier = self.repair_id if link_id is None else link_id
        support = graph.results.get(target), index, graph.body_names.get(target)
        faces = projection_support_faces(support[0])
        if not 0 <= index < len(faces):
            raise ValueError('The selected projection face is unavailable.')
        kind = faces[index].geom_type.name
        original_recipe = ROUND_POINT_RECIPE_BY_MODE.get(self.original_mode)
        if self.original_mode is not None and kind != (original_recipe.face_kind.name if original_recipe else 'PLANE'):
            raise ValueError('Relink must keep the original surface projection direction and mode.')
        options = _round_face_options(faces[index], original_recipe, self.original_torus_region)
        if kind != 'PLANE' and options is None:
            raise ValueError('The selected face does not match the reviewed round point projection.')
        if options is not None:
            if (self.panel is not None and self.panel.direction is not None
                    and self.panel.direction.mode.currentData() != 'closest'):
                raise ValueError(options.direction_error)
            result = (self.source_point(graph, source, name) if name == DATUM_PICK_ITEM
                      else graph.results.get(source))
            return options.project(source, result, target, *support, link_id=identifier,
                              point_name=None if name == DATUM_PICK_ITEM else name)
        vector = self.panel.vector(graph) if self.panel is not None else None
        if name == DATUM_PICK_ITEM:
            point = self.source_point(graph, source, name)
            return make_planar_datum_projection(source, point, target, *support, link_id=identifier, vector=vector)
        return make_planar_point_projection(source, graph.results.get(source), name, target, *support,
                                            link_id=identifier, vector=vector)

    def refresh_preview(self):
        panel = self.panel
        if panel is None:
            return False
        self.face_pick.close()
        self.point_pick.close()
        self._pick_buttons()
        self.clear_preview(render=False)
        self.review = None
        panel.apply_button.setEnabled(False)
        choice = panel.choice()
        message = self.selection_prompt
        if not self.current():
            self.face_outline.clear(render=False)
            message = 'The sketch changed. Reopen Point to Surface.'
        elif all(value is not None for value in choice):
            try:
                link, geometry = self.build(self.graph, choice)
                if self.repair_id is not None:
                    check_lost_relink_pick(self.graph, self.receiver, self.repair_id, link, geometry)
                origin = self.source_point(self.graph, choice[0], choice[1])
                origin, point = tuple(origin), tuple(geometry.points[0])
                self.review = choice, link, origin, point
                self.preview_key = choice
                if dist(origin, point) > 1.e-7:
                    self.markers.append(self.manager._highlight_geometry(pv.Line(origin, point), '#f2ce65', width=2.))
                for position, color, size in ((origin, '#f2ce65', 11.), (point, '#55dbcc', 14.)):
                    self.markers.append(self.manager._highlight_geometry(pv.PolyData([tuple(position)]), color, size=size))
                if self.last_point is not None and dist(self.last_point, point) > 1.e-8:
                    self.markers.append(self.manager._highlight_geometry(
                        pv.PolyData([self.last_point]), '#e88365', size=13.))
                panel.apply_button.setEnabled(True)
                if self.last_point is not None:
                    template = 'Replacement point: X {x:.3f}, Y {y:.3f}, Z {z:.3f} mm.'
                elif link['direction_mode'] in PLANAR_POINT_VECTOR_MODES:
                    template = 'Point along vector: X {x:.3f}, Y {y:.3f}, Z {z:.3f} mm.'
                elif link['direction_mode'] in CURVED_VERTEX_CLOSEST_MODES:
                    template = _ROUND_FACE_OPTIONS[curved_vertex_link_family(link).recipe].preview
                elif recipe := ROUND_POINT_RECIPE_BY_MODE.get(link['direction_mode']):
                    template = _ROUND_FACE_OPTIONS[recipe].preview
                elif PLANAR_ELLIPTIC_POINT_REGION in link:
                    template = 'Closest point on ellipse: X {x:.3f}, Y {y:.3f}, Z {z:.3f} mm.'
                elif (region := link.get(PLANAR_ROUND_POINT_REGION)) is not None:
                    template = ('Closest point on disk: X {x:.3f}, Y {y:.3f}, Z {z:.3f} mm.' if region == 'disk'
                                else 'Closest point on ring: X {x:.3f}, Y {y:.3f}, Z {z:.3f} mm.')
                else:
                    template = 'Closest point: X {x:.3f}, Y {y:.3f}, Z {z:.3f} mm.'
                message = self.translate(template).format(**dict(zip('xyz', point, strict=True)))
            except (ValueError, RuntimeError) as exc:
                message = str(exc)
        if self.current():
            self._outline()
        panel.set_message(self.translate(message))
        self._render_with_picks()
        return self.review is not None

    def confirm(self):
        panel = self.panel
        if panel is None or self.review is None or not panel.apply_button.isEnabled():
            return False
        manager = self.manager
        choice, original, source, point = self.review
        if not self.current() or panel.choice() != choice or self.installed.to_data() != self.baseline:
            self.face_outline.clear(render=False)
            self.clear_preview()
            self.review = None
            panel.apply_button.setEnabled(False)
            panel.set_message(self.translate('The sketch changed. Reopen Point to Surface.'))
            return False
        try:
            if self.edit_id is None:
                from UI.model.feature_graph import FeatureGraph

                base = FeatureGraph.from_data(self.graph.to_data(), previous=self.graph)
            else:
                base = manager.merged_history_graph()
            link, geometry = self.build(base, choice, original['id'])
            new_source = self.source_point(base, choice[0], choice[1])
            if not same_surface_projection(link, original) or dist(point, geometry.points[0]) > 1.e-8 or dist(source, new_source) > 1.e-8:
                raise ValueError('The point, face or direction changed after the preview.')
            if self.repair_id is not None:
                if lost_planar_projection_point(base, self.receiver, self.repair_id) != self.last_point:
                    raise ValueError('The saved projection point changed after the preview.')
                candidate = relink_lost_projection(base, self.receiver, self.repair_id, link, geometry)
            else:
                parameters = deepcopy(base.feature_step(self.receiver).parameters)
                links = parameters.setdefault('links', [])
                if any(same_surface_projection(existing, link) for existing in links):
                    raise ValueError('This point is already projected onto that face.')
                links.append(link)
                candidate = base.replacing(replace(base.feature_step(self.receiver), parameters=parameters))
                if (candidate.blocked.keys() - base.blocked.keys()
                        or any(issues.keys() - base.link_issues.get(key, {}).keys()
                               for key, issues in candidate.link_issues.items())):
                    raise ValueError('Projection would leave a dependent feature or projected link unresolved.')
                if not panel.keep_link.isChecked():
                    candidate = detach_sketch_links(candidate, self.receiver, (link['id'],))
        except (ValueError, RuntimeError) as exc:
            self.clear_preview()
            self.review = None
            panel.apply_button.setEnabled(False)
            panel.set_message(self.translate(str(exc)))
            return False
        self.clear_preview(render=False)
        if self.edit_id is None:
            manager.promote_current_sketch(allow_empty=True, draft=(base, self.receiver))
        manager.history_selection = None
        manager.flush_history_tools(candidate=candidate)
        manager.record_sketch_constraint_change(candidate, before_graph=base)
        return True


class PointSurfacePanel(SketchModifierPanel):
    def __init__(self, session, done, translate):
        self.finish = done
        self.translate = translate
        super().__init__(translate(session.title()),
                         translate('Apply Relink' if session.repair_id is not None else 'Apply Projection'), done)
        self.session = session
        self.setProperty('ownsReviewStatus', True)
        self.done_button.setText(translate('Cancel'))
        if session.last_point is not None:
            previous = translate('Last saved point: X {x:.3f}, Y {y:.3f}, Z {z:.3f} mm.').format(
                **dict(zip('xyz', session.last_point, strict=True)))
            self.saved = QtWidgets.QLabel(previous)
            self.saved.setObjectName('pointSurfaceLastSaved')
            self.saved.setTextFormat(QtCore.Qt.PlainText)
            self.saved.setWordWrap(True)
            self.form.addRow(self.saved)
        self.source = self.combo('pointSurfaceSource', session.source_label())
        self.point = self.combo('pointSurfacePoint', session.point_label())
        self.pick_point = self._button(translate('Pick Point in Viewport'), lambda: self.call('toggle_point_pick'))
        self.pick_point.setObjectName('pointSurfacePickPoint')
        self.form.addRow(self.pick_point)
        self.target = self.combo('pointSurfaceTarget', 'Target geometry')
        self.face = self.combo('pointSurfaceFace', session.face_field)
        self.pick_face = self._button(translate('Pick Face in Viewport'), lambda: self.call('toggle_face_pick'))
        self.pick_face.setObjectName('pointSurfacePickFace')
        self.form.addRow(self.pick_face)
        self.direction = None
        if session.repair_id is None:
            self.direction = PointProjectionDirection(translate, tuple(point_axis_choices(session.graph, session.receiver)))
            self.label_field(translate('Projection Direction'), self.direction)
            self.direction.changed.connect(self.refresh)
        self.keep_link = QtWidgets.QCheckBox(translate('Projection Link'))
        self.keep_link.setChecked(True)
        self.keep_link.setEnabled(session.repair_id is None)
        self.keep_link.setToolTip(translate('Uncheck to keep the exact world-space point independent of the source.'))
        self.form.addRow(self.keep_link)
        for combo, options in ((self.source, session.sources), (self.target, session.targets)):
            for position, (key, (name, _)) in enumerate(options.items(), 1):
                label = (translate('Construction point: {name}').format(name=name)
                         if combo is self.source and options[key][1] == (DATUM_PICK_ITEM,) else name)
                combo.addItem(f'{position}. {label}', key)
            if len(options) == 1:
                combo.setCurrentIndex(1)
        self.source.setEnabled(not session.source_locked)
        self.point.setEnabled(not session.source_locked)
        self.target.setEnabled(not session.target_locked)
        self.face.setEnabled(not session.target_locked)
        self.source.currentIndexChanged.connect(self.sync_source)
        self.target.currentIndexChanged.connect(self.sync_target)
        self.point.currentIndexChanged.connect(self.refresh)
        self.face.currentIndexChanged.connect(self.refresh)
        self.sync_source()
        self.sync_target()

    def combo(self, key, label):
        combo = QtWidgets.QComboBox()
        combo.setObjectName(key)
        combo.setSizeAdjustPolicy(QtWidgets.QComboBox.AdjustToMinimumContentsLengthWithIcon)
        combo.setMinimumContentsLength(12)
        self.label_field(self.translate(label), combo)
        combo.addItem(self.translate('Select…'), None)
        return combo

    def sync_source(self):
        with QtCore.QSignalBlocker(self.point):
            self.point.clear()
            self.point.addItem(self.translate('Select…'), None)
            options = self.session.point_options(self.source.currentData())
            for name, label in options:
                self.point.addItem(label, name)
            if len(options) == 1 and (self.session.source_locked or options[0][0] == DATUM_PICK_ITEM):
                self.point.setCurrentIndex(1)
        self.refresh()

    def sync_target(self):
        with QtCore.QSignalBlocker(self.face):
            self.face.clear()
            self.face.addItem(self.translate('Select…'), None)
            indices = self.session.targets.get(self.target.currentData(), ('', ()))[1]
            for index in indices:
                self.face.addItem(self.session.label_face(self.target.currentData(), index), index)
            if self.session.target_locked and len(indices) == 1:
                self.face.setCurrentIndex(1)
        self.refresh()

    def vector(self, graph):
        return self.direction.input_for(graph) if self.direction is not None else None

    def choice(self):
        return tuple(combo.currentData() for combo in (self.source, self.point, self.target, self.face))

    def confirm(self):
        if self.session is None or not self.session.confirm():
            return False
        self.finish()
        return True
