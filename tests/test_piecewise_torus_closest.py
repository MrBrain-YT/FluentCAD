"""Finite torus closest paths preserve exact meridian/rim roles and history."""
from copy import deepcopy
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import build123d as cad
from OCP.Geom import Geom_ToroidalSurface
from PySide6 import QtWidgets

from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.project_to_surface import (
    SurfaceProjectionReferenceLost, make_surface_projection, named_surface_projection_lines,
    rebuild_surface_projection,
)
from UI.model.sketch_links import make_sketch_link
from UI.model.sketch_piecewise_torus_closest import (
    PIECEWISE_TORUS_ARCHIVE, PIECEWISE_TORUS_CLOSEST, _TorusChart, closest_piecewise_torus,
)
from UI.model.sketch_projection_curves import projectable_sketch_curves
from UI.model.sketch_trimmed_round_closest import TORUS_LINE_CLOSEST
from UI.model.snapshot import load_snapshot, save_snapshot
from test_analytic_isocurve_trim import trimmed
from test_planar_patch_surface import _brep
from test_round_guide_path_sweep import round_frame
from test_sheet_base_flange import archive_version
import test_independent_sketch_projection as owner_fixture
import test_sketch_scene_constraints as viewport
import test_zz_sweep_native_guides as frozen_fixture


U = (.55, 1.3)
V = (-.5, .65)


def torus(u=U, v=V, holes=()):
    return trimmed(Geom_ToroidalSurface(round_frame(), 8., 2.), u, v, holes)


def segment():
    return cad.Edge.make_line((10, 0, -1), (3, 10, 6))


class ToroidalClosestGeometryTest(unittest.TestCase):
    def assert_true_path(self, path, source, face):
        for piece in path.pieces:
            a, b = piece.domain
            self.assertEqual(piece.edge.geom_type, cad.GeomType.CIRCLE)
            self.assertTrue(piece.edge.is_valid)
            for fraction in (0., .13, .52, .87, 1.):
                probe = cad.Vertex(*source.position_at(a + (b - a) * fraction))
                self.assertAlmostEqual(piece.edge.distance_to(probe), face.distance_to(probe), delta=1.e-6)
                vertex = cad.Vertex(*piece.edge.position_at(fraction))
                self.assertLess(face.distance_to(vertex), 2.e-7)

    def test_exact_distinct_meridian_and_parallel_join_after_a_collapsed_corner_plateau(self):
        face, source = torus(), segment()
        original = _brep(face), _brep(source)
        path = closest_piecewise_torus(source, face)
        self.assertEqual(path.roles, ('start-middle', 'inside-top'))
        first, last = path.pieces
        self.assertGreater(first.domain[0], 0.)
        self.assertLess(first.domain[1], last.domain[0])
        self.assertAlmostEqual(first.edge.radius, 2.)
        self.assertAlmostEqual(first.edge.arc_center.length, 8.)
        self.assertAlmostEqual(last.edge.radius, 8. + 2. * math.cos(V[1]))
        self.assertAlmostEqual(last.edge.arc_center.Z, 2. * math.sin(V[1]))
        self.assertLess((first.edge.position_at(1.) - last.edge.position_at(0.)).length, 1.e-8)
        self.assert_true_path(path, source, face)
        self.assertEqual((_brep(face), _brep(source)), original)
        pose = cad.Pos(4., -8., 13.) * cad.Rot(23., -19., 58.)
        carried = closest_piecewise_torus(source.reversed().moved(pose), face.moved(pose))
        self.assertEqual(carried.roles, path.roles[::-1])
        self.assert_true_path(carried, source.reversed().moved(pose), face.moved(pose))
        for first, last in zip(carried.edges, reversed(path.edges), strict=True):
            for t in (0., .29, .61, 1.):
                self.assertLess((first.position_at(t) - last.reversed().moved(pose).position_at(t)).length, 2.e-7)

    def test_coaxial_reference_and_exact_endpoint_plateaus_across_minor_seam(self):
        phi = .85
        x, y = 11. * math.cos(phi), 11. * math.sin(phi)
        source = cad.Edge.make_line((x,y,-3.), (x,y,4.))
        face = torus(v=(math.tau-.4, math.tau+.4))
        path = closest_piecewise_torus(source, face)
        self.assertEqual(path.roles, ('inside-middle',))
        first, = path.pieces
        self.assertGreater(first.domain[0], 0.)
        self.assertLess(first.domain[1], 1.)
        self.assertAlmostEqual(first.edge.length, 1.6)
        self.assert_true_path(path, source, face)

    def test_minor_boundary_events_catch_two_crossings_without_endpoint_sign_change(self):
        source = cad.Edge.make_line((-7.,9.,1.4), (7.,9.,1.4))
        face = torus(u=(0.,math.tau), v=(-.4,.65))
        chart = _TorusChart.from_edge(source, face)
        rows = chart.intervals()
        self.assertEqual([role for _, _, role in rows],
                         [('inside','middle'), ('inside','top'), ('inside','middle')])
        self.assertAlmostEqual(rows[1][0], 1. - rows[1][1])
        self.assertLess(rows[1][0], .5)
        for t in rows[1][:2]:
            depth, z = chart.meridian(t)
            self.assertAlmostEqual(math.atan2(z, depth), .65, places=10)
        # The middle rim piece is exact, but returning only that piece
        # would misrepresent the two genuinely noncircular intervals.
        with self.assertRaisesRegex(ValueError, 'both toroidal angles'):
            closest_piecewise_torus(source, face)

    def test_equal_candidates_axis_core_and_nonrectangular_support_refused(self):
        with self.assertRaisesRegex(ValueError, 'minor boundaries'):
            closest_piecewise_torus(cad.Edge.make_line((5.,0.,-.5), (5.,0.,.5)),
                                    torus(u=(0.,math.tau), v=(-.6,.6)))
        with self.assertRaisesRegex(ValueError, 'azimuth boundaries'):
            closest_piecewise_torus(cad.Edge.make_line((-11.,0.,1.), (-9.,-1.,2.)),
                                    torus(u=(-.6,.6), v=(-.8,.8)))
        with self.assertRaisesRegex(ValueError, 'torus rotation axis'):
            closest_piecewise_torus(cad.Edge.make_line((-12.,0.,1.), (10.,0.,2.)), torus())
        with self.assertRaisesRegex(ValueError, 'meridian center'):
            closest_piecewise_torus(cad.Edge.make_line((7.,0.,0.), (9.,0.,0.)),
                                    torus(u=(0.,math.tau),v=(0.,math.tau)))
        with self.assertRaises(ValueError):
            closest_piecewise_torus(segment(), torus(holes=((.8,.15,.07),)))


def fixture(source=None):
    stock = frozen_fixture.frozen('Finite toroidal stock', cad.Solid.make_torus(
        8., 2., start_angle=math.degrees(V[0]), end_angle=math.degrees(V[1]),
        major_angle=math.degrees(U[1] - U[0])).rotate(cad.Axis.Z, math.degrees(U[0])))
    source = segment() if source is None else source
    a, b = source.position_at(0.), source.position_at(1.)
    along = (b-a).normalized()
    axis = cad.Vector(0,1,0) if abs(along.Z) > .9 else cad.Vector(0,0,1)
    normal = along.cross(axis).normalized()
    frame = Feature.create('Source plane', 'datum_plane', {
        'origin': list(a), 'normal': list(normal), 'x_dir': list(along)})
    sketch = Feature.create('Line on source plane', 'planar_sketch', {
        'points': {'a': [0.,0.], 'b': ['reach',0.]},
        'entities': [{'type': 'line', 'points': ['a','b']}]}, frame.id)
    target = Feature.create('Destination plane', 'datum_plane', {})
    output = Feature.create('Linked torus curve', 'planar_sketch', {'entities': []}, target.id)
    graph = FeatureGraph([stock, frame, sketch, target, output], {'reach': source.length})
    (key, _), = named_surface_projection_lines(graph.results[sketch.id])
    index = next(i for i, face in enumerate(graph.results[stock.id].faces()) if face.geom_type == cad.GeomType.TORUS)
    return graph, stock, sketch, output, target, key, index, source.length


def link_for(graph, stock, sketch, key, index):
    return make_surface_projection(sketch.id, graph.results[sketch.id], key, stock.id,
                                   graph.results[stock.id], index, graph.body_names[stock.id], closest=True)


class ToroidalClosestWorkflowTest(unittest.TestCase):
    def test_persistent_two_roles_block_include_on_real_loss_and_recover_after_parameter_undo(self):
        graph, stock, sketch, output, target, key, index, reach = fixture()
        link, geometry = link_for(graph, stock, sketch, key, index)
        self.assertEqual(link['direction_mode'], PIECEWISE_TORUS_CLOSEST)
        roles = ['start-middle', 'inside-top']
        self.assertEqual(link['section_roles'], roles)
        self.assertEqual(link['section_topology'], [{'closed':False,'types':['CIRCLE','CIRCLE']}])
        false_recipe = deepcopy(link)
        false_recipe['section_roles'][-1] = 'inside-bottom'
        with self.assertRaisesRegex(SurfaceProjectionReferenceLost, 'boundary roles'):
            rebuild_surface_projection(false_recipe, graph.results[sketch.id], graph.results[stock.id],
                                       graph.body_names[stock.id])
        graph.edit(output.id, parameters={'entities': [], 'links': [link]})
        live = graph.results[output.id]
        downstream, _ = make_sketch_link('include', 'sketch_curve', output.id, live, 1, None, live.plane)
        include = Feature.create('Dependent toroidal rim', 'planar_sketch',
                                 {'entities': [], 'links': [downstream]}, target.id)
        built = graph.inserting(len(graph.features), [include])
        names = tuple(name for name, _ in geometry.edges)
        built.set_parameters({'reach': reach*.36})
        self.assertIn(link['id'], built.link_issues[output.id])
        self.assertIn(include.id, built.blocked)
        self.assertNotIn(downstream['curve'], dict(projectable_sketch_curves(built.results[output.id])))
        built.set_parameters({'reach': reach})
        self.assertFalse(built.link_issues.get(output.id))
        self.assertNotIn(include.id, built.blocked)
        with TemporaryDirectory() as loc:
            file = Path(loc, 'closest-torus.fcad')
            save_snapshot(file, built.latest_solid, [], [], feature_graph=built)
            self.assertEqual(archive_version(file), PIECEWISE_TORUS_ARCHIVE)
            loaded = load_snapshot(file, include_feature_graph=True)[-1]
            self.assertEqual(tuple(name for name, _ in loaded.results[output.id].linked_edges), names)
            self.assertEqual(loaded.feature_step(output.id).parameters['links'][0]['section_roles'], roles)
            with ZipFile(file) as old:
                entries = {name: old.read(name) for name in old.namelist()}
            meta = json.loads(entries['manifest.json'])
            meta['version'] = PIECEWISE_TORUS_ARCHIVE - 1
            entries['manifest.json'] = json.dumps(meta)
            with ZipFile(file, 'w') as lower:
                for name, data in entries.items():
                    lower.writestr(name, data)
            with self.assertRaisesRegex(ValueError, 'finite toroidal Closest Point archive'):
                load_snapshot(file)

    def test_legacy_single_projection_recipe_is_preferred_when_fully_inside_the_trim(self):
        source = cad.Edge.make_line((9.,9.,0.), (9.,9.,2.))
        graph, stock, sketch, _, _, key, index, _ = fixture(source)
        link, geometry = link_for(graph, stock, sketch, key, index)
        self.assertEqual(link['direction_mode'], TORUS_LINE_CLOSEST)
        self.assertNotIn('section_roles', link)
        self.assertEqual(len(geometry.edges), 1)


class ToroidalClosestViewportTest(unittest.TestCase):
    def test_project_to_surface_real_panel_review_apply_and_undo_for_two_native_arcs(self):
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, stock, source, destination, _, key, face, _ = fixture()
        manager, _ = viewport.SketchSceneConstraintsTest.viewport(self, destination, graph)
        owner = owner_fixture.IndependentSketchProjectionTest.owner(self, manager)
        self.addCleanup(viewport.dispose_viewport_test_widget, owner.window)

        def show(panel):
            panel.session = manager.sketch_modifier
            owner.sketch_modifier_panel = panel
            self.addCleanup(viewport.dispose_viewport_test_widget, panel)

        owner.show_sketch_modifier_panel = show
        before = graph.to_data()
        choices = {'sketch_curve': source.id, 'projection_face': stock.id}
        owner.choose_sketch_link_source = lambda kind, _title, *, allowed: choices[kind]
        self.assertTrue(owner.start_sketch_surface_projection())
        panel, session = owner.sketch_modifier_panel, manager.sketch_modifier
        self.addCleanup(manager.stop_sketch_modifier)
        with patch.object(session, '_picked_source', return_value=key), patch.object(session, '_picked_target', return_value=face):
            session.apply()
            session.apply()
        self.assertEqual(session.preview_link['direction_mode'], PIECEWISE_TORUS_CLOSEST)
        self.assertEqual(len(session.preview), 2)
        row, = session.review_rows
        self.assertEqual(row.pieces, 2)
        session.original_mode = PIECEWISE_TORUS_CLOSEST
        session.original_round_recipe = (
            session.preview_link['section_topology'], session.preview_link['section_roles'],
            session.preview_link.get('section_ring'))
        kept, restored = session._build_link(face, graph, 'closest', None)
        self.assertEqual(kept['section_roles'], session.preview_link['section_roles'])
        self.assertEqual(len(restored.edges), 2)
        self.assertEqual(manager.history_edit_graph.to_data(), before)
        panel.apply_button.click()
        self.assertEqual(len(manager.history_edit_graph.results[destination.id].linked_edges), 2)
        manager.stop_sketch_modifier()
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), before)
        self.assertTrue(manager.redo_solid())
        self.assertEqual(len(manager.history_edit_graph.results[destination.id].linked_edges), 2)
