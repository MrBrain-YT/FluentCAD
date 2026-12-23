"""Interactive picking and exact preview for Project to Surface."""
from copy import deepcopy
from dataclasses import dataclass

import build123d as cad

from UI.model.document_units import LENGTH_UNITS
from UI.model.exact_spline_plane_section import roles_can_pair, section_support_role, section_support_roles
from UI.model.exact_spline_spline_section import SPLINE_SPLINE_SECTION_MODES
from UI.model.feature_graph import FeatureGraph
from UI.model.ModelConverter import b123d_to_pro_mesh
from UI.model.sketch_trimmed_round_closest import ROUND_PATCH_PROJECTION_MODES
from UI.model.sketch_piecewise_cylinder_closest import PIECEWISE_CYLINDER_CLOSEST
from UI.model.sketch_piecewise_cone_closest import PIECEWISE_CONE_CLOSEST
from UI.model.sketch_piecewise_sphere_closest import PIECEWISE_SPHERE_CLOSEST
from UI.model.sketch_piecewise_torus_closest import PIECEWISE_TORUS_ARC_CLOSEST, PIECEWISE_TORUS_CLOSEST
from UI.model.sketch_eccentric_planar_region import (
    ECCENTRIC_CONIC_CLOSEST, ECCENTRIC_PLANAR_MODES, ECCENTRIC_SEGMENT_CLOSEST, ECCENTRIC_SPLINE_CLOSEST,
)
from UI.model.project_to_surface import (
    AFFINE_SPLINE_VECTOR_MODES, ANALYTIC_INTERSECTION_MODES, CIRCULAR_CLOSEST_MODES, ECCENTRIC_CIRCLE_CYLINDER_CLOSEST,
    EXACT_SPLINE_FACE_PAIR_MODES, EXACT_SPLINE_SECTION_MODES, ELLIPTICAL_CYLINDER_CLOSEST, CLOSEST_CYLINDER_TRIM, CLOSEST_CYLINDER_SECTOR_ARC, CLOSEST_SPATIAL_CYLINDER,
    LINEAR_CLOSEST_MODES, CIRCULAR_BOUNDARY_ROLE_MODES, PIECEWISE_ROUND_CLOSEST_MODES, SECTION_GROUP_MODES, SKEW_CURVE_MODES, VECTOR_ROUND_MODES, PLANAR_RECTANGLE_CLOSEST, PLANAR_DISK_CLOSEST, PLANAR_CONVEX_CLOSEST, PLANAR_POLYGON_CLOSEST, PLANAR_ANNULUS_CLOSEST, PLANAR_CONIC_CONVEX_CLOSEST, PLANAR_CONIC_REGION_CLOSEST, PLANAR_CONIC_PIERCED_CLOSEST, PLANAR_SPLINE_CONVEX_CLOSEST, PLANAR_SPLINE_REGION_CLOSEST, PLANAR_SPLINE_PIERCED_CLOSEST, PLANAR_SEGMENT_PIERCED_CLOSEST, PLANAR_CONIC_ROUND_MODES, PLANAR_SPLINE_ROUND_MODES, SPLINE_CYLINDER_CLOSEST, ROUND_SPLINE_MODES,
    make_face_pair_intersection, make_sketch_curve_intersection, make_surface_projection, named_surface_projection_curves,
    named_surface_projection_lines, allowed_affine_spline_source, same_surface_projection,
)


@dataclass(frozen=True)
class SectionPreviewPiece:
    key: str
    native_type: str
    role: str
    length: float


@dataclass(frozen=True)
class SectionPreviewRow:
    key: str
    support: int
    branch: int
    closed: bool
    pieces: int
    length: float
    nesting_depth: int | None = None
    details: tuple[SectionPreviewPiece, ...] = ()


def ordered_opening_roles(roles):
    return tuple(sorted({role for role in roles if role.startswith('opening:')},
                        key=lambda role: tuple(map(int, role.split(':')[1:]))))


def _planar_role_colors(roles):
    palette = ('#49d1bb', '#ba95ec', '#a6cf63', '#ef92b1')
    opening = ordered_opening_roles(roles)
    colors = {role: palette[i % len(palette)] for i, role in enumerate(opening)}
    return {**colors, 'outer': '#f0a74c', 'projected': '#73aaf2', 'polygon': '#ecc668'}


from UI.model.sketch_projection_support import projection_support_faces, projection_support_shape


class SketchSurfaceProjectionSession:
    command = 'project_surface'
    max_target_faces = 12

    def __init__(self, manager, source_id, target_id, settings, *, repair_id=None, sketch_pair=False, face_pair=False, translate=str):
        self.manager = manager
        self.translate = translate
        self.source_id, self.target_id = source_id, target_id
        self.settings = settings
        self.sketch_pair, self.face_pair = sketch_pair, face_pair
        graph = manager.history_edit_graph
        self.repair_id = repair_id
        self.edit_context = (graph, manager.history_edit_id)
        self.repair_context = (graph, manager.history_edit_id) if repair_id is not None else None
        self.original_mode = None
        self.original_round_recipe = None
        self.original_polygon_topology = None
        if repair_id is not None:
            feature = next((item for item in graph.features if item.id == manager.history_edit_id), None)
            original = next((link for link in feature.parameters.get('links', []) if link['id'] == repair_id), None)
            if not original or original['operation'] != self.command:
                raise ValueError('The surface projection is no longer available to relink.')
            self.original_mode = original['direction_mode']
            if self.original_mode in (*PIECEWISE_ROUND_CLOSEST_MODES, *CIRCULAR_BOUNDARY_ROLE_MODES):
                self.original_round_recipe = deepcopy((original['section_topology'],original['section_roles']))
            if self.original_mode in (*ECCENTRIC_PLANAR_MODES, PLANAR_SPLINE_REGION_CLOSEST, PLANAR_SPLINE_PIERCED_CLOSEST, PLANAR_SEGMENT_PIERCED_CLOSEST, PLANAR_CONIC_REGION_CLOSEST, PLANAR_CONIC_PIERCED_CLOSEST):
                self.original_polygon_topology = deepcopy(original['section_topology'])
        straight_only = self.original_mode in ('normal', 'vector', *LINEAR_CLOSEST_MODES, *ANALYTIC_INTERSECTION_MODES,
                                               *VECTOR_ROUND_MODES, *EXACT_SPLINE_SECTION_MODES)
        named = named_surface_projection_lines if straight_only else named_surface_projection_curves
        self.source_hint = ('Select a straight segment of the source sketch.' if straight_only
                            else 'Select a named curve from the source sketch.')
        self.source_mesh = self.source_actor = None
        self.lines = {} if face_pair else dict(named(graph.results[source_id]))
        if self.original_mode in AFFINE_SPLINE_VECTOR_MODES:
            self.lines = {name: edge for name, edge in self.lines.items()
                          if allowed_affine_spline_source(self.original_mode, edge)}
        if self.original_mode in CIRCULAR_CLOSEST_MODES:
            curve_types = ('CIRCLE','ELLIPSE') if self.original_mode in (ECCENTRIC_CONIC_CLOSEST, PLANAR_CONIC_CONVEX_CLOSEST,PLANAR_CONIC_REGION_CLOSEST,PLANAR_CONIC_PIERCED_CLOSEST,*PLANAR_CONIC_ROUND_MODES) else (
                'ELLIPSE',) if self.original_mode == ELLIPTICAL_CYLINDER_CLOSEST else ('CIRCLE',)
            self.lines = {name: edge for name, edge in self.lines.items() if edge.geom_type.name in curve_types}
        if self.original_mode in (ECCENTRIC_SPLINE_CLOSEST, PLANAR_SPLINE_CONVEX_CLOSEST, PLANAR_SPLINE_REGION_CLOSEST, PLANAR_SPLINE_PIERCED_CLOSEST, *PLANAR_SPLINE_ROUND_MODES, SPLINE_CYLINDER_CLOSEST, *ROUND_SPLINE_MODES):
            self.lines={name:edge for name,edge in self.lines.items() if edge.geom_type.name in ('BEZIER','BSPLINE')}
        if self.original_mode in ('normal_curve', 'vector_curve', *SKEW_CURVE_MODES):
            self.lines = {name: edge for name, edge in self.lines.items() if edge.geom_type.name != 'LINE'}
        if not self.lines and not face_pair:
            raise ValueError('Choose an earlier sketch containing supported named curves.')
        if face_pair:
            self.source_hint = 'Select the first support face (blue).'
            self.source_mesh = b123d_to_pro_mesh(projection_support_shape(graph.results[source_id]))
            self.source_actor = manager.plotter.add_mesh(self.source_mesh, color='#467b9e', opacity=.32,
                                                         pickable=True, reset_camera=False, render=False)
        self.target_shape = graph.results[target_id]
        self.target_actors = {}
        self.target_actor = self.target_mesh = None
        if sketch_pair:
            targets = named_surface_projection_curves(self.target_shape)
            if not targets:
                raise ValueError('Choose a second earlier sketch containing supported named curves.')
            self.target_actors = {manager.draw_sketch_edge(edge, '#7761a0', 3): key for key, edge in targets}
        else:
            self.target_mesh = b123d_to_pro_mesh(projection_support_shape(self.target_shape))
            self.target_actor = manager.plotter.add_mesh(self.target_mesh, color='#7761a0' if face_pair else '#778a9b',
                                                         opacity=.35, pickable=not face_pair, reset_camera=False, render=False)
        self.actors = {manager.draw_sketch_edge(edge, '#436d83', 3): key for key, edge in self.lines.items()}
        self.source = self.face = self.preview_key = self.preview_link = None
        self.multiple_faces = False
        self.closest_guides = False
        self.faces = []
        self.preview_links = ()
        self.preview = []
        self.section_actors = {}
        self.section_piece_actors = {}
        self.review_rows = ()
        self.review_callback = None
        self.highlighted_section = None
        manager.refresh_camera_clipping()
        self.status('Select a curve from the first sketch (blue).' if sketch_pair else self.source_hint)
        manager.plotter.render()

    def status(self, message):
        self.manager.status_callback(self.translate(message))

    def set_review_callback(self, callback):
        self.review_callback = callback
        callback(self.review_rows)

    def _review(self, rows):
        self.review_rows = tuple(rows)
        if self.review_callback is not None:
            self.review_callback(self.review_rows)

    def highlight_section(self, key, *, render=True):
        selected_actors = self.section_actors.get(key) or self.section_piece_actors.get(key)
        selected = key if selected_actors else None
        if selected == self.highlighted_section:
            return
        self.highlighted_section = selected
        for actors in self.section_actors.values():
            for actor in actors:
                emphasized = selected_actors is None or any(actor is item for item in selected_actors)
                actor.GetProperty().SetLineWidth(5 if emphasized else 3)
                actor.GetProperty().SetOpacity(1. if emphasized else .24)
        if render and self.section_actors:
            self.manager.plotter.render()

    def clear_preview(self, render=True, *, notify_review=True):
        for actor in self.preview:
            self.manager.plotter.remove_actor(actor, render=False)
        changed = bool(self.preview)
        self.preview.clear()
        self.section_actors.clear()
        self.section_piece_actors.clear()
        self.highlighted_section = None
        if notify_review:
            self._review(())
        self.preview_key = self.preview_link = None
        self.preview_links = ()
        if render and changed:
            self.manager.plotter.render()

    def close(self):
        self.clear_preview(render=False)
        target = self.target_actors if self.sketch_pair else (self.target_actor,)
        source = (self.source_actor,) if self.face_pair else tuple(self.actors)
        for actor in (*source, *target):
            self.manager.plotter.remove_actor(actor, render=False)
        self.manager.plotter.render()

    def _picked_source(self):
        if self.face_pair:
            return self._pick_mesh_face(self.source_actor, self.source_mesh)
        picker = self.manager._pick_actor(self.actors, tolerance=.008)
        return self.actors.get(picker.GetActor()) if picker is not None else None

    def _pick_mesh_face(self, actor, mesh):
        picker = self.manager._pick_actor([actor], tolerance=.006)
        if picker is not None and 0 <= picker.GetCellId() < mesh.n_cells:
            return int(mesh.cell_data['face_id'][picker.GetCellId()])
        return None

    def _picked_face(self):
        return self._pick_mesh_face(self.target_actor, self.target_mesh)

    def _face_pick_stage(self, second):
        if self.face_pair:
            self.source_actor.SetPickable(not second)
            self.target_actor.SetPickable(second)

    def _outline_source(self, face_index):
        face = projection_support_faces(self.manager.history_edit_graph.results[self.source_id])[face_index]
        return tuple(self.manager.draw_sketch_edge(edge, '#549bad', 4, pickable=False)
                     for edge in face.edges())

    def _picked_target(self):
        if not self.sketch_pair:
            return self._picked_face()
        picker = self.manager._pick_actor(self.target_actors, tolerance=.008)
        return self.target_actors.get(picker.GetActor()) if picker is not None else None

    def _build_link(self, face, graph, mode, vector):
        if self.face_pair:
            return make_face_pair_intersection(
                self.source_id, graph.results[self.source_id], graph.body_names.get(self.source_id), self.source,
                self.target_id, graph.results[self.target_id], graph.body_names.get(self.target_id), face,
                link_id=self.repair_id, exact_spline=mode == 'intersection_exact_spline_pair',
                exact_extruded=mode == 'intersection_exact_extruded_pair',
                exact_spline_spline=mode in SPLINE_SPLINE_SECTION_MODES,
                preserve_spline_spline=self.original_mode if self.original_mode in SPLINE_SPLINE_SECTION_MODES else None,
                preserve_exact_pair=self.original_mode if self.original_mode in EXACT_SPLINE_FACE_PAIR_MODES else None)
        if self.sketch_pair:
            return make_sketch_curve_intersection(
                self.source_id, graph.results[self.source_id], self.source,
                self.target_id, graph.results[self.target_id], face, link_id=self.repair_id,
                all_pieces=mode == 'intersection_group',
                exact_affine=mode == 'intersection_exact_affine_sketch')
        link, geometry = make_surface_projection(
            self.source_id, graph.results[self.source_id], self.source,
            self.target_id, graph.results[self.target_id], face, graph.body_names.get(self.target_id), vector,
            closest=mode == 'closest', intersection=mode in ('intersection', 'intersection_curtain', 'intersection_group', 'intersection_exact_spline'), link_id=self.repair_id,
            all_pieces=mode == 'intersection_group',
            exact_spline_section=mode == 'intersection_exact_spline',
            preserve_exact_section=self.original_mode if self.original_mode in EXACT_SPLINE_SECTION_MODES else None,
            use_curtain=mode == 'intersection_curtain', preserve_skew=self.original_mode in SKEW_CURVE_MODES,
            preserve_trim=self.original_mode == CLOSEST_CYLINDER_TRIM,
            preserve_sector_arc=self.original_mode == CLOSEST_CYLINDER_SECTOR_ARC,
            preserve_spatial=self.original_mode == CLOSEST_SPATIAL_CYLINDER,
            preserve_piecewise_cylinder=self.original_mode == PIECEWISE_CYLINDER_CLOSEST,
            preserve_piecewise_cone=self.original_mode == PIECEWISE_CONE_CLOSEST,
            preserve_piecewise_sphere=self.original_mode == PIECEWISE_SPHERE_CLOSEST,
            preserve_piecewise_torus=self.original_mode == PIECEWISE_TORUS_CLOSEST,
            preserve_piecewise_torus_arc=self.original_mode == PIECEWISE_TORUS_ARC_CLOSEST,
            preserve_eccentric=self.original_mode == ECCENTRIC_CIRCLE_CYLINDER_CLOSEST,
            preserve_rectangle=self.original_mode == PLANAR_RECTANGLE_CLOSEST,
            preserve_disk=self.original_mode == PLANAR_DISK_CLOSEST,
            preserve_convex=self.original_mode == PLANAR_CONVEX_CLOSEST,
            preserve_conic_convex=self.original_mode==PLANAR_CONIC_CONVEX_CLOSEST,
            preserve_conic_region=self.original_mode==PLANAR_CONIC_REGION_CLOSEST,
            preserve_conic_pierced=self.original_mode==PLANAR_CONIC_PIERCED_CLOSEST,
            preserve_conic_round=self.original_mode if self.original_mode in PLANAR_CONIC_ROUND_MODES else None,
            preserve_spline_convex=self.original_mode==PLANAR_SPLINE_CONVEX_CLOSEST,
            preserve_spline_region=self.original_mode==PLANAR_SPLINE_REGION_CLOSEST,
            preserve_spline_pierced=self.original_mode==PLANAR_SPLINE_PIERCED_CLOSEST,
            preserve_spline_round=self.original_mode if self.original_mode in PLANAR_SPLINE_ROUND_MODES else None,
            preserve_round_spline=self.original_mode if self.original_mode in ROUND_SPLINE_MODES else None,
            preserve_affine_spline=self.original_mode if self.original_mode in AFFINE_SPLINE_VECTOR_MODES else None,
            preserve_polygon=self.original_mode == PLANAR_POLYGON_CLOSEST,
            preserve_annulus=self.original_mode == PLANAR_ANNULUS_CLOSEST,
            preserve_segment_pierced=self.original_mode == PLANAR_SEGMENT_PIERCED_CLOSEST,
            preserve_eccentric_planar=self.original_mode if self.original_mode in ECCENTRIC_PLANAR_MODES else None)
        if self.original_mode is not None and link['direction_mode'] != self.original_mode:
            raise ValueError('Relink must keep the original surface projection direction and mode.')
        if (self.original_round_recipe is not None
                and self.original_round_recipe != (link.get('section_topology'),link.get('section_roles'))):
            raise ValueError('Relink must keep the original round boundary roles and native pieces.')
        if (self.original_polygon_topology is not None
                and self.original_polygon_topology != link.get('section_topology')):
            message = ('Relink must keep the original nearest conic curve types.'
                       if self.original_mode in (ECCENTRIC_CONIC_CLOSEST, PLANAR_CONIC_REGION_CLOSEST, PLANAR_CONIC_PIERCED_CLOSEST)
                       else 'Relink must keep the original nearest spline curve types.')
            if self.original_mode in (ECCENTRIC_SEGMENT_CLOSEST, PLANAR_SEGMENT_PIERCED_CLOSEST):
                message = 'Relink must keep the original nearest segment curve types.'
            raise ValueError(message)
        return link, geometry

    def _preview_faces(self, faces):
        manager = self.manager
        graph = manager.history_edit_graph
        if self.edit_context != (graph, manager.history_edit_id):
            self.clear_preview()
            self.status('The sketch changed. Reopen the projection tool.')
            return
        mode, vector = self.settings()
        intersection = self.sketch_pair or self.face_pair or mode in ('intersection', 'intersection_curtain', 'intersection_group', 'intersection_exact_spline')
        apply_label = 'Apply Intersection' if intersection else 'Apply Projection'
        key = (id(graph), self.source, faces, mode, vector, self.multiple_faces, self.face,
               tuple(self.faces), self.closest_guides)
        if key == self.preview_key:
            return
        had_preview = bool(self.preview)
        same_path = self.preview_key is not None and self.preview_key[:-1] == key[:-1]
        saved_rows = self.review_rows if same_path else ()
        selected = self.highlighted_section if same_path else None
        self.clear_preview(render=False, notify_review=not same_path)
        self.preview_key = key
        if self.face_pair and self.source is not None:
            self.preview.extend(self._outline_source(self.source))
        if self.source is not None and faces:
            try:
                pairs = [self._build_link(face, graph, mode, vector) for face in faces]
                self.preview_links = tuple(link for link, _ in pairs)
                self.preview_link = self.preview_links[0]
                groups = [link['section_topology'] for link, _ in pairs if link['direction_mode'] in SECTION_GROUP_MODES]
                rows, circular_results = [], []
                for support, (link, geometry) in enumerate(pairs, 1):
                    topology = link.get('section_topology', ())
                    if self.closest_guides and link['direction_mode'] in (*ECCENTRIC_PLANAR_MODES,*PIECEWISE_ROUND_CLOSEST_MODES,*PLANAR_SPLINE_ROUND_MODES,*PLANAR_CONIC_ROUND_MODES,PLANAR_SPLINE_CONVEX_CLOSEST,PLANAR_SPLINE_REGION_CLOSEST,PLANAR_SPLINE_PIERCED_CLOSEST,PLANAR_SEGMENT_PIERCED_CLOSEST,PLANAR_CONIC_CONVEX_CLOSEST,PLANAR_CONIC_REGION_CLOSEST,PLANAR_CONIC_PIERCED_CLOSEST,PLANAR_RECTANGLE_CLOSEST, PLANAR_DISK_CLOSEST, PLANAR_CONVEX_CLOSEST, PLANAR_POLYGON_CLOSEST, PLANAR_ANNULUS_CLOSEST):
                        self._closest_path_guides(self.lines[self.source], geometry.edges)
                    by_branch = {}
                    roles = link.get('section_roles', ())
                    colors = (_planar_role_colors(roles) if link['direction_mode'] in CIRCULAR_BOUNDARY_ROLE_MODES
                              else {})
                    for piece_index, (name, edge) in enumerate(geometry.edges):
                        color = '#d77a22'
                        if topology:
                            branch = int(name.split(':')[-2])
                            color = ('#d77a22', '#39b5ab', '#bc85de', '#90b557')[(branch - 1) % 4]
                        if colors:
                            color = colors.get(roles[piece_index], color)
                        actor = manager.draw_sketch_edge(edge, color, 5, pickable=False)
                        self.preview.append(actor)
                        if link['direction_mode'] in (*ROUND_PATCH_PROJECTION_MODES, ELLIPTICAL_CYLINDER_CLOSEST, ECCENTRIC_CIRCLE_CYLINDER_CLOSEST, SPLINE_CYLINDER_CLOSEST, *ROUND_SPLINE_MODES):
                            circular_results.append(edge)
                            if self.closest_guides:
                                self._closest_guides(self.lines[self.source], edge)
                        if topology:
                            by_branch.setdefault(branch, []).append((actor, edge.length, edge.geom_type.name))
                    if topology and (self.face is not None or self.faces):
                        for branch, certificate in enumerate(topology, 1):
                            group = by_branch[branch]
                            key = f'{support}:{branch}'
                            details = ()
                            if len(topology) == 1 and len(roles) == len(group):
                                details = tuple(
                                    SectionPreviewPiece(f'{key}/{i}', native, role, length)
                                    for i, ((_, length, native), role) in enumerate(zip(group, roles, strict=True), 1)
                                )
                                self.section_piece_actors.update(
                                    (detail.key, (actor,)) for detail, (actor, _, _) in zip(details, group, strict=True))
                            rows.append(SectionPreviewRow(key, support, branch, certificate['closed'],
                                                          len(group), sum(length for _, length, _ in group),
                                                          certificate.get('nesting_depth'), details))
                            self.section_actors[key] = tuple(actor for actor, _, _ in group)
                self._review(rows)
                if selected is not None and tuple(rows) == saved_rows:
                    self.highlight_section(selected, render=False)
                if groups:
                    pieces = sum(len(chain['types']) for group in groups for chain in group)
                    chains = sum(map(len, groups))
                    if intersection:
                        prompt = ('Intersection preview: {chains} curves, {pieces} native edges. Click Apply Intersection.'
                                  if self.face is not None or self.faces else
                                  'Intersection preview: {chains} curves, {pieces} native edges. Click to select.')
                    else:
                        prompt = ('Closest path preview: {chains} curves, {pieces} native edges. Click Apply Projection.'
                                  if self.face is not None or self.faces else
                                  'Closest path preview: {chains} curves, {pieces} native edges. Click to select.')
                    manager.status_callback(self.translate(prompt).format(chains=chains, pieces=pieces))
                elif circular_results and len(circular_results) == len(pairs):
                    unit = manager.document_units
                    length = sum(edge.length for edge in circular_results) / LENGTH_UNITS[unit]
                    prompt = ('Exact circular projection: {length:.6g} {unit}. Click Apply Projection.'
                              if self.face is not None or self.faces else
                              'Exact circular projection: {length:.6g} {unit}. Click the face to select it.')
                    manager.status_callback(self.translate(prompt).format(length=length, unit=unit))
                elif self.multiple_faces and self.faces:
                    self.status('Click more faces to add them, or click a selected face to remove it.')
                else:
                    if self.sketch_pair:
                        self.status('Click the second sketch curve to select it.' if self.face is None
                                                else 'Spatial intersection preview ready. Click Apply Intersection.')
                    else:
                        self.status('Click the previewed face to select it.' if self.face is None
                                                else f'Preview is on the trimmed face. Click {apply_label}.')
            except (ValueError, RuntimeError) as exc:
                had_preview = had_preview or bool(self.preview)
                self.clear_preview(render=False)
                self.preview_key = key
                if self.face_pair and self.source is not None:
                    self.preview.extend(self._outline_source(self.source))
                self.status(str(exc))
        elif self.source is not None:
            self.status('Point to the second sketch curve (violet).' if self.sketch_pair
                        else 'Select the second support face (violet).' if self.face_pair
                        else 'Point to a supported face to preview the curve.')
        if self.preview or had_preview:
            manager.plotter.render()

    def set_closest_guides(self, enabled):
        self.closest_guides = bool(enabled)
        self.hover()

    def _closest_guides(self, source, result):
        # Source distance along a line is not linear in the projected angle.
        # Endpoints are exact correspondence witnesses; do not connect equal
        # normalized interior parameters and imply a false closest distance.
        for t in ((0.,) if source.is_closed else (0., 1.)):
            first, last = source.position_at(t), result.position_at(t)
            if (first - last).length > 1.e-6:
                artist = self.manager.draw_sketch_edge(cad.Edge.make_line(first, last), '#85b6cf', 2,
                                                       pickable=False)
                self.preview.append(artist)

    def _closest_path_guides(self, source, named_edges):
        if not named_edges:
            return
        first, last = named_edges[0][1].position_at(0.), named_edges[-1][1].position_at(1.)
        for point, target in ((source.position_at(0.), first), (source.position_at(1.), last)):
            if (point - target).length > 1.e-6:
                self.preview.append(self.manager.draw_sketch_edge(cad.Edge.make_line(point, target), '#85b6cf', 2,
                                                                  pickable=False))

    def hover(self):
        if self.edit_context != (self.manager.history_edit_graph, self.manager.history_edit_id):
            self.clear_preview()
            return
        if self.source is None:
            key = self._picked_source()
            if key == self.preview_key:
                return
            had_preview = bool(self.preview)
            self.clear_preview(render=False)
            self.preview_key = key
            if key is not None:
                if self.face_pair:
                    self.preview.extend(self._outline_source(key))
                else:
                    self.preview.append(self.manager.draw_sketch_edge(self.lines[key], '#d77a22', 4, pickable=False))
            if had_preview or self.preview:
                self.manager.plotter.render()
        else:
            selected = tuple(self.faces) if self.multiple_faces else (() if self.face is None else (self.face,))
            face = self._picked_target() if not selected else None
            self._preview_faces(selected or (() if face is None else (face,)))

    refresh_preview = hover

    def _accept_exact_pair_pick(self, index, *, first):
        mode = self.settings()[0]
        if self.face_pair and mode in SPLINE_SPLINE_SECTION_MODES:
            graph=self.manager.history_edit_graph
            faces=projection_support_faces(graph.results[self.source_id] if first else self.target_shape)
            if faces[index].geom_type.name not in ('BEZIER','BSPLINE'):
                self.status('Choose a native spline face for the exact pair.')
                return False
            return True
        if not self.face_pair or mode != 'intersection_exact_spline_pair':
            return True
        graph = self.manager.history_edit_graph
        source_faces = projection_support_faces(graph.results[self.source_id])
        target_faces = projection_support_faces(self.target_shape)
        if first:
            role = section_support_role(source_faces[index], self.original_mode)
            other = section_support_roles(target_faces, self.original_mode)
            accepted = roles_can_pair({role}, other)
        else:
            role = section_support_role(source_faces[self.source], self.original_mode)
            other = section_support_role(target_faces[index], self.original_mode)
            accepted = roles_can_pair({role}, {other})
        if not accepted:
            self.status('Exact face section needs one planar face and one compatible native spline face.')
        return accepted


    def apply(self):
        if self.edit_context != (self.manager.history_edit_graph, self.manager.history_edit_id):
            self.clear_preview()
            return False
        if self.source is None:
            picked = self._picked_source()
            if picked is not None and not self._accept_exact_pair_pick(picked, first=True):
                return False
            self.source = picked
            if self.source is not None:
                self.clear_preview()
                self._face_pick_stage(True)
                if self.face_pair:
                    self.preview.extend(self._outline_source(self.source))
                    self.manager.plotter.render()
                self.status('Select a curve from the second sketch (violet).' if self.sketch_pair
                            else 'Select the second support face (violet).' if self.face_pair
                            else 'Now select a face on the target body.')
            return False
        if (face := self._picked_target()) is not None:
            if not self._accept_exact_pair_pick(face, first=False):
                return False
            if self.multiple_faces and face in self.faces:
                self.faces.remove(face)
            elif self.multiple_faces:
                if len(self.faces) >= self.max_target_faces:
                    self.status('Select at most 12 target faces per projection.')
                    return False
                self.faces.append(face)
            else:
                self.face = face
            self._preview_faces(tuple(self.faces) if self.multiple_faces else (self.face,))
        return False

    def set_multiple_faces(self, enabled):
        if self.repair_id is not None or self.sketch_pair or self.face_pair:
            return
        self.multiple_faces = bool(enabled)
        if self.multiple_faces:
            self.faces = [] if self.face is None else [self.face]
            self.face = None
        else:
            self.face = self.faces[0] if self.faces else None
            self.faces.clear()
        self.hover()

    def reset_selection(self):
        self.source = self.face = None
        self._face_pick_stage(False)
        self.faces.clear()
        self.clear_preview()
        self.status('Select a curve from the first sketch (blue).' if self.sketch_pair
                                     else self.source_hint)

    def confirm(self):
        faces = tuple(self.faces) if self.multiple_faces else (() if self.face is None else (self.face,))
        if not faces or self.source is None:
            self.status('Select one curve in each sketch before applying.' if self.sketch_pair
                        else 'Select both support faces before applying.' if self.face_pair
                        else 'Select a source curve and a target face before applying.')
            return False
        if self.edit_context != (self.manager.history_edit_graph, self.manager.history_edit_id):
            self.status('The sketch changed. Reopen the projection tool.')
            return False
        self._preview_faces(faces)
        if len(self.preview_links) != len(faces):
            return False
        manager = self.manager
        graph, sketch_id = manager.history_edit_graph, manager.history_edit_id
        if self.repair_id is not None:
            from UI.model.sketch_lost_projections import relink_lost_projection

            try:
                if self.repair_context != (graph, sketch_id):
                    raise ValueError('The sketch changed. Reopen Manage Lost Projections.')
                mode, vector = self.settings()
                replacement, geometry = self._build_link(faces[0], graph, mode, vector)
                candidate = relink_lost_projection(graph, sketch_id, self.repair_id, replacement, geometry)
            except (ValueError, RuntimeError) as exc:
                self.status(str(exc))
                return False
            self._install(candidate, 'Spatial intersection relinked.' if self.sketch_pair or self.face_pair else 'Surface projection relinked.')
            return True
        params = deepcopy(next(feature.parameters for feature in graph.features if feature.id == sketch_id))
        links = params.setdefault('links', [])
        if any(same_surface_projection(link, proposed) for link in links for proposed in self.preview_links):
            self.status('These curves already have an intersection in this sketch.' if self.sketch_pair or self.face_pair
                        else 'This segment is already projected to that face in this direction.')
            return False
        links.extend(self.preview_links)
        try:
            candidate = FeatureGraph.from_data(graph.to_data(), previous=graph)
            candidate.edit(sketch_id, parameters=params)
            if (candidate.blocked.keys() - graph.blocked.keys()
                    or any(issues.keys() - graph.link_issues.get(key, {}).keys()
                           for key, issues in candidate.link_issues.items())):
                raise ValueError('Projection would leave a dependent feature or projected link unresolved.')
        except (ValueError, RuntimeError) as exc:
            self.status(str(exc))
            return False
        self._install(candidate, 'Spatial intersection added. Continue selecting or click Done.' if self.sketch_pair or self.face_pair
                      else 'Surface projection added. Continue selecting or click Done.')
        return True

    def _install(self, candidate, message):
        manager = self.manager
        self.source = self.face = None
        self._face_pick_stage(False)
        self.faces.clear()
        self.clear_preview(render=False)
        manager.record_sketch_constraint_change(candidate)
        manager.history_edit_graph = candidate
        self.edit_context = (candidate, manager.history_edit_id)
        manager.history_selection = None
        manager.render_history_sketch()
        self.status(message)
