"""Integration of interior UV contours with Form history, selection and native results."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from UI.main.form_t_mesh_editor import cage_faces, subdivision_lines
from UI.model.form_body_preflight import inspect_form_body
from UI.model.form_plane import form_chart, build_form_plane
from UI.model.form_plane_t_mesh import T_MESH_HOLES, edit_t_mesh_segments, move_t_mesh_anchors
from UI.model.form_t_cutouts import edit_cutouts, selected_contours
from UI.model.form_t_repair_output import finish_t_mesh
from UI.model.snapshot import load_snapshot, save_snapshot
from test_form_plane_t_mesh import base, SEGMENTS
from test_form_t_repair import graph_for, small_mesh
from test_sheet_base_flange import archive_version
from test_elliptic_spline_projection_links import rewrite_manifest

HOLE = [[.2, .2], [.4, .2], [.4, .7], [.2, .7]]


def internal_selection(chart):
    # Three adjacent cells make a rectangle. Its left portion is split
    # at a T-junction, so the common boundary has an extra point.
    result = []
    for face in cage_faces(chart.t_mesh.edges):
        u, v = zip(*[(chart.u_knots[i], chart.v_knots[j]) for i, j in face])
        if min(u) >= 1/6 and max(u) <= 3/6 and min(v) >= 1/6 and max(v) <= 2/6:
            result.append(face)
    return result


class FormCutoutTest(TestCase):
    def test_wall_accepts_35_cubic_poles_in_either_direction(self):
        from UI.model.freeform_surface_thicken import freeform_thicken
        from test_form_t_topology import line
        plane = {'origin': [0., 0., 0.], 'span': [120., 150.], 'spans': [2, 2], 'heights': [0.] * 25}
        for axis in 'uv':
            lines = [line(axis, i / 32, 0., .5) for i in range(1, 32) if i != 16]
            source = edit_t_mesh_segments(plane, lines)
            for aperture in (False, True):
                with self.subTest(axis=axis, cut=aperture):
                    recipe = edit_cutouts(source, [HOLE]) if aperture else source
                    face = build_form_plane(recipe).face
                    wall = freeform_thicken(face, .2, symmetric=True)
                    self.assertTrue(wall.is_valid)
                    self.assertEqual(len(wall.faces()), 10 if aperture else 6)
                    self.assertAlmostEqual(wall.volume, 3240. if aperture else 3600., places=5)

    def test_subdivision_and_explicit_repair_keep_contours_and_all_selected_lines(self):
        from UI.model.form_t_subdivide import repair_subdivision
        args = edit_cutouts(edit_t_mesh_segments(base(edited=True), SEGMENTS), [HOLE])
        chart = form_chart(args)
        cells = internal_selection(chart)
        split = edit_t_mesh_segments(args, subdivision_lines(args, chart, cells[:2]))
        self.assertEqual(len(form_chart(split).t_mesh.cells), len(chart.t_mesh.cells) + 6)
        self.assertEqual(split[T_MESH_HOLES], args[T_MESH_HOLES])
        lines = subdivision_lines(args, chart, cells)
        with self.assertRaisesRegex(ValueError, 'partition of unity'):
            edit_t_mesh_segments(args, lines)
        graph, step = graph_for(args)
        saved = deepcopy(graph.to_data())
        fixed, extended = repair_subdivision(graph, step.id, lines)
        self.assertEqual(graph.to_data(), saved)
        self.assertEqual(fixed[T_MESH_HOLES], args[T_MESH_HOLES])
        self.assertEqual(extended['axis'], 'v')
        # Compare the evaluated surfaces directly. Default area integration
        # changes quadrature nodes when a knot is inserted.
        from OCP.BRepAdaptor import BRepAdaptor_Surface
        before, after = (BRepAdaptor_Surface(build_form_plane(recipe).face.wrapped, True)
                         for recipe in (args, fixed))
        for i in range(17):
            for j in range(17):
                u, v = i / 16, j / 16
                self.assertLess(before.Value(u, v).Distance(after.Value(u, v)), 2.e-8)
        for line in lines:
            self.assertTrue(any(line['axis'] == after['axis'] and line['at'] == after['at']
                                and after['from'] <= line['from'] and after['to'] >= line['to']
                                for after in fixed['t_spline_mesh']['segments']))

    def test_internal_cells_cancel_segments_at_a_t_junction(self):
        args = edit_t_mesh_segments(base(), SEGMENTS)
        chart = form_chart(args)
        cells = internal_selection(chart)
        self.assertEqual(len(cells), 3)
        loops = selected_contours(chart, cells)
        self.assertEqual(len(loops), 1)
        self.assertEqual(len(loops[0]), 4)
        self.assertEqual(set(map(tuple, loops[0])), {(u, v) for u in (1/6, .5) for v in (1/6, 2/6)})
        face = build_form_plane(edit_cutouts(args, loops)).face
        self.assertAlmostEqual(face.area, 12 * 14 * (1 - 1/18), places=6)
        corner = cage_faces(chart.t_mesh.edges)[0]
        with self.assertRaises(ValueError):
            selected_contours(chart, [corner])

    def test_invalid_cutout_is_atomic_and_removal_restores_legacy_recipe(self):
        args = small_mesh()
        original = deepcopy(args)
        trimmed = edit_cutouts(args, [HOLE])
        with self.assertRaises(ValueError):
            edit_t_mesh_segments(trimmed, [])
        for invalid in ([], [HOLE, HOLE], [[[.2, .2], [.8, .8], [.2, .8], [.8, .2]]]):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                form_chart(dict(args, t_mesh_holes=invalid))
        with self.assertRaises(ValueError):
            form_chart(dict(base(), t_mesh_holes=[HOLE]))
        self.assertEqual(edit_cutouts(trimmed, []), original)
        self.assertEqual(args, original)

    def test_cutouts_survive_refinement_finish_move_archive_and_legacy_rejection(self):
        initial = edit_t_mesh_segments(base(edited=True), SEGMENTS[:1])
        args = edit_cutouts(initial, [HOLE, [[.55, .4], [.75, .4], [.75, .6], [.55, .6]]])
        refined = edit_t_mesh_segments(args, SEGMENTS)
        self.assertEqual(refined[T_MESH_HOLES], args[T_MESH_HOLES])
        graph, step = graph_for(refined)
        result = finish_t_mesh(graph, step.id)
        output = result.features[-1]
        self.assertTrue(inspect_form_body(result, output.id).passed)
        old = result.results[output.id].face
        self.assertEqual(len(old.inner_wires()), 2)
        self.assertFalse(old.wrapped.IsPartner(result.results[step.id].face.wrapped))
        moved = move_t_mesh_anchors(refined, [(5, 5)], [0., 0., .45])
        result.edit(step.id, parameters=moved)
        self.assertNotAlmostEqual(old.area, result.results[output.id].face.area, places=6)
        with TemporaryDirectory() as work:
            path = Path(work, 'trim.fcad')
            save_snapshot(path, result.latest_solid, [], [], feature_graph=result)
            self.assertEqual(archive_version(path), 915)
            reopened = load_snapshot(path, include_feature_graph=True)[-1]
            self.assertEqual(result.to_data(), reopened.to_data())
            self.assertTrue(inspect_form_body(reopened, output.id).passed)
            self.assertEqual(len(reopened.results[output.id].face.inner_wires()), 2)
            altered = Path(work, 'old.fcad')
            rewrite_manifest(path, altered, lambda manifest: manifest.update(version=909))
            with self.assertRaises(ValueError):
                load_snapshot(altered, include_feature_graph=True)

    def test_preflight_refuses_substituted_trim_of_same_area(self):
        args = edit_cutouts(small_mesh(), [HOLE])
        graph, step = graph_for(args)
        graph = finish_t_mesh(graph, step.id)
        output = graph.features[-1]
        alternate = edit_cutouts(small_mesh(), [[[x + .3, y] for x, y in HOLE]])
        other, source = graph_for(alternate)
        linked = finish_t_mesh(other, source.id)
        switched = linked.results[linked.features[-1].id]
        self.assertAlmostEqual(switched.face.area, graph.results[output.id].face.area, places=6)
        graph.results[output.id] = switched
        self.assertFalse(inspect_form_body(graph, output.id).passed)

    def test_wall_and_source_rebuild_with_changed_hole(self):
        args = edit_cutouts(small_mesh(), [HOLE])
        graph, step = graph_for(args, stock=True)
        finished = finish_t_mesh(graph, step.id, thickness=.4, symmetric=True)
        self.assertEqual(len(finished.latest_solid.solids()), 2)
        wall = finished.latest_solid.solids()[-1]
        self.assertEqual(len(wall.faces()), 10)
        self.assertAlmostEqual(wall.volume, .4 * 12 * 14 * .9, places=5)
        finished.edit(step.id, parameters=edit_cutouts(args, [[[x, y / 2] for x, y in HOLE]]))
        self.assertFalse(finished.blocked)
        self.assertAlmostEqual(finished.latest_solid.solids()[-1].volume, .4 * 12 * 14 * .95, places=5)

    def test_wall_reopens_and_retains_opening_in_step_for_fusion(self):
        import build123d as cad
        from UI.model.fusion_archive import prepare_fusion_archive

        graph, step = graph_for(edit_cutouts(small_mesh(), [HOLE]))
        finished = finish_t_mesh(graph, step.id, thickness=.4)
        with TemporaryDirectory() as work:
            path = Path(work, 'through-hole.fcad')
            save_snapshot(path, finished.latest_solid, [], [], feature_graph=finished)
            reopened = load_snapshot(path, include_feature_graph=True)[-1]
            self.assertEqual(reopened.to_data(), finished.to_data())
            self.assertFalse(reopened.blocked)
            job = prepare_fusion_archive(reopened.latest_solid, work, 'f3z', graph=reopened, cloud_consent=True)
            written = cad.import_step(job / 'part_0001.step')
            solid, = written.solids()
            self.assertTrue(solid.is_valid)
            self.assertAlmostEqual(solid.volume, .4 * 12 * 14 * .9, places=5)
            self.assertEqual(sum(bool(face.inner_wires()) for face in solid.faces()), 2)
