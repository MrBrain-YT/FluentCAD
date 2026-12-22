"""Exact radial foot witnesses, trim interval proofs, link replay and archive gates."""

import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

import build123d as cad
import numpy as np
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace

from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.legacy_conversion import encode_body
from UI.model.project_to_surface import (make_surface_projection, named_surface_projection_curves,
                                         rebuild_surface_projection)
from UI.model.sketch_trimmed_round_closest import (
    CONE_PATCH_CIRCLE_CLOSEST, CYLINDER_PATCH_CIRCLE_CLOSEST, SPHERE_PATCH_LINE_CLOSEST,
    TORUS_CIRCLE_CLOSEST, TORUS_LINE_CLOSEST,
    closest_circle_on_radial_patch, closest_on_sphere_patch, closest_on_torus,
)
from UI.model.snapshot import load_snapshot, save_snapshot
from test_sheet_base_flange import archive_version


def by_kind(solid, kind):
    return next(face for face in solid.faces() if face.geom_type == kind)


def circle(radius, z=0., a=0., b=360.):
    return cad.Edge.make_circle(radius, plane=cad.Plane((0, 0, z)), start_angle=a, end_angle=b)


def line(a, b):
    return cad.Edge.make_line(a, b)


def is_nearest(case, body_face, source, result):
    case.assertEqual(result.geom_type, cad.GeomType.CIRCLE)
    case.assertTrue(result.is_valid)
    witness = []
    for i in range(17):
        p = source.position_at(i / 16.)
        vertex = cad.Vertex(*p)
        face_distance = body_face.distance_to(vertex)
        case.assertAlmostEqual(result.distance_to(vertex), face_distance, delta=3.e-6)
        witness.append(face_distance)
    case.assertTrue(all(math.isfinite(x) for x in witness))


class TorusClosestTest(unittest.TestCase):
    def setUp(self):
        self.face = by_kind(cad.Solid.make_torus(12., 4.), cad.GeomType.TORUS)

    def test_oblique_meridian_segment_projects_to_single_true_minor_arc(self):
        source = line((19, 0, -2), (15, 0, 7))
        result = closest_on_torus(source, self.face)
        is_nearest(self, self.face, source, result)
        self.assertAlmostEqual(result.radius, 4.)
        for t in (0., .3, .8, 1.):
            x, y, z = result.position_at(t)
            self.assertAlmostEqual(y, 0.)
            self.assertAlmostEqual(math.hypot(x - 12, z), 4.)
        self.assertLess(result.position_at(0.).Z, 0.)
        self.assertGreater(result.position_at(1.).Z, 0.)
        reverse = closest_on_torus(source.reversed(), self.face)
        self.assertLess((reverse.position_at(1.) - result.position_at(0.)).length, 1.e-7)

    def test_equatorial_inside_and_outside_give_different_native_parallel_rims(self):
        for x, radius in ((7., 8.), (18., 16.)):
            with self.subTest(x=x):
                source = line((x, -3, 0), (x, 5, 0))
                output = closest_on_torus(source, self.face)
                self.assertAlmostEqual(output.radius, radius)
                self.assertGreater(output.position_at(1.).Y, 0.)
                is_nearest(self, self.face, source, output)

    def test_coaxial_circle_closed_span_and_reversed_major_arc(self):
        for source in (circle(13., 5.), circle(13., 5., 18., 320.).reversed()):
            with self.subTest(closed=source.is_closed):
                result = closest_on_torus(source, self.face, circle=True)
                self.assertEqual(result.is_closed, source.is_closed)
                self.assertAlmostEqual(result.radius, 12. + 4. / math.sqrt(26.))
                if result.is_closed:
                    self.assertAlmostEqual(result.center().Z, 20. / math.sqrt(26.))
                np.testing.assert_allclose(tuple(result.position_at(0.))[:2],
                                           np.array(tuple(source.position_at(0.))[:2]) * result.radius / 13.,
                                           atol=1.e-7)
                self.assertAlmostEqual(result.length / result.radius, source.length / source.radius)
                is_nearest(self, self.face, source, result)

    def test_regular_double_trim_preserves_wrapping_and_rejects_outside_curve(self):
        adaptor = BRepAdaptor_Surface(self.face.wrapped)
        face = cad.Face(BRepBuilderAPI_MakeFace(adaptor.Torus(), math.radians(320), math.radians(420),
                                               math.radians(-55), math.radians(110)).Face())
        source = circle(15, 4, 345, 395)
        output = closest_on_torus(source, face, circle=True)
        self.assertAlmostEqual(output.length / output.radius, math.radians(50))
        is_nearest(self, face, source, output)
        for candidate in (circle(13, 4), circle(13, 4, 40, 70), circle(9, -4, 0, 20),
                          circle(13, 4, 20, 350)):
            with self.subTest(length=candidate.length), self.assertRaisesRegex(ValueError, 'boundary'):
                closest_on_torus(candidate, face, circle=True)

    def test_singular_branch_or_unsupported_source_is_not_guessed(self):
        invalid = ((line((-17, 0, 0), (16, 0, 0)), 'axis'),
                   (line((12, 0, -4), (12, 0, 5)), 'core'),
                   (line((1, -15, 0), (1, 15, 0)), 'core'),
                   (line((18, -2, 2), (18, 2, 5)), 'equatorial'),
                   (line((20, 0, 0), (21, 0, 0)), 'point'))
        for source, clue in invalid:
            with self.subTest(clue=clue), self.assertRaisesRegex(ValueError, clue):
                closest_on_torus(source, self.face)
        with self.assertRaisesRegex(ValueError, 'core'):
            closest_on_torus(circle(12), self.face, circle=True)
        with self.assertRaisesRegex(ValueError, 'axis'):
            closest_on_torus(circle(13, 5).moved(cad.Pos(2, 0, 0)), self.face, circle=True)

    def test_translated_rotated_torus_has_same_metric_projection(self):
        transform = cad.Pos(21, -6, 18) * cad.Rot(27, -49, 31)
        source = line((19, 0, -2), (15, 0, 7))
        witness = closest_on_torus(source, self.face).moved(transform)
        mapped = closest_on_torus(source.moved(transform), self.face.moved(transform))
        for t in (0., .1, .5, .67, 1.):
            self.assertLess((mapped.position_at(t) - witness.position_at(t)).length, 1.e-7)


class SpherePatchClosestTest(unittest.TestCase):
    def setUp(self):
        self.sphere = cad.Solid.make_sphere(10.)
        self.full = by_kind(self.sphere, cad.GeomType.SPHERE)

    def patch(self, u0, u1, v0, v1):
        support = BRepAdaptor_Surface(self.full.wrapped).Sphere()
        return cad.Face(BRepBuilderAPI_MakeFace(support, *(math.radians(x) for x in (u0, u1, v0, v1))).Face())

    def test_oblique_line_on_band_retains_exact_single_arc_and_direction(self):
        face = self.patch(0, 140, -30, 45)
        source = line((15, 2, 3), (-2, 8, 4))
        result = closest_on_sphere_patch(source, face)
        is_nearest(self, face, source, result)
        for progress in (0., .3, .8, 1.):
            self.assertAlmostEqual(result.position_at(progress).length, 10.)
        first = source.position_at(0.).normalized() * 10.
        self.assertLess((first - result.position_at(0.)).length, 1.e-7)

    def test_hidden_latitude_extremum_invalidates_even_contained_endpoints(self):
        face = self.patch(0, 360, -30, 40)
        source = line((7., -10., 7.), (7., 10., 7.))
        with self.assertRaisesRegex(ValueError, 'boundary'):
            closest_on_sphere_patch(source, face)
        larger = self.patch(0, 360, -30, 55)
        output = closest_on_sphere_patch(source, larger)
        self.assertAlmostEqual(output.position_at(.5).Z, math.sqrt(.5) * 10.)

    def test_coaxial_small_circle_and_arc_on_regular_caps(self):
        cap = self.patch(0, 360, 25, 90)
        source = circle(8, 9)
        result = closest_on_sphere_patch(source, cap, circle=True)
        self.assertTrue(result.is_closed)
        self.assertAlmostEqual(result.radius, 80. / math.hypot(8., 9.))
        is_nearest(self, cap, source, result)
        small = self.patch(320, 420, 25, 76)
        arc = circle(8, 9, 10, 55).reversed()
        output = closest_on_sphere_patch(arc, small, circle=True)
        is_nearest(self, small, arc, output)
        self.assertAlmostEqual(output.length / output.radius, math.radians(45))
        with self.assertRaisesRegex(ValueError, 'boundary'):
            closest_on_sphere_patch(source, small, circle=True)

    def test_inclined_small_circle_has_certified_latitude_and_azimuth_bounds(self):
        axis = cad.Vector(0., .4, math.sqrt(.84))
        plane = cad.Plane(axis * 10, x_dir=(1, 0, 0), z_dir=axis)
        arc = cad.Edge.make_circle(4., plane=plane, start_angle=12., end_angle=122.)
        # First prove the full azimuth range and true nearest distance; this
        # arc is not parallel to any latitude circle of the target sphere.
        cap = self.patch(0, 360, 30, 89.9)
        result = closest_on_sphere_patch(arc, cap, circle=True)
        is_nearest(self, cap, arc, result)
        tangent_axis = result.tangent_at(0.).cross(result.tangent_at(.4)).normalized()
        self.assertAlmostEqual(abs(tangent_axis.dot(axis)), 1.)
        with self.assertRaisesRegex(ValueError, 'boundary'):
            closest_on_sphere_patch(arc, self.patch(0, 30, 10, 89.9), circle=True)
        with self.assertRaisesRegex(ValueError, 'boundary'):
            closest_on_sphere_patch(arc, self.patch(0, 360, 60, 89.9), circle=True)

    def test_wholly_outside_spherical_runs_map_to_exact_latitude_rim(self):
        cap = self.patch(0, 100, 35, 75)
        for source, use_circle in ((circle(12, 1, 10, 50), True),
                                   (line((13, 3, 2), (5, 13, 3)), False)):
            with self.subTest(circle=use_circle):
                result = closest_on_sphere_patch(source, cap, circle=use_circle)
                self.assertAlmostEqual(result.position_at(.6).Z, 10. * math.sin(math.radians(35.)))
                is_nearest(self, cap, source, result)

    def test_pole_crossing_and_wrong_azimuth_refused(self):
        cap = self.patch(10, 150, -25, 90)
        for source, clue in ((line((7, 0, 17), (-7, 0, 17)), 'pole'),
                             (line((10, -5, 3), (-10, -5, 3)), 'boundary')):
            with self.subTest(clue=clue), self.assertRaisesRegex(ValueError, clue):
                closest_on_sphere_patch(source, cap)


class CircularSectorClosestTest(unittest.TestCase):
    def test_conical_and_cylindrical_arcs_clamp_only_the_station(self):
        shapes = ((cad.Solid.make_cylinder(7., 6., angle=170.), cad.GeomType.CYLINDER, 7.),
                  (cad.Solid.make_cone(7., 4., 6., angle=170.), cad.GeomType.CONE, 4.))
        for solid, kind, radius in shapes:
            with self.subTest(kind=kind):
                face = by_kind(solid, kind)
                source = circle(6., 20., 43., 130.).reversed()
                result = closest_circle_on_radial_patch(source, face)
                is_nearest(self, face, source, result)
                self.assertAlmostEqual(result.radius, radius)
                self.assertAlmostEqual(result.position_at(.3).Z, 6.)
                self.assertAlmostEqual(result.length / result.radius, math.radians(87.))
                with self.assertRaisesRegex(ValueError, 'boundary'):
                    closest_circle_on_radial_patch(circle(6, 7, 40, 200), face)

    def test_closest_outside_arc_is_not_clipped_to_wrong_angular_branch(self):
        face = by_kind(cad.Solid.make_cylinder(7., 6., angle=270.), cad.GeomType.CYLINDER)
        with self.assertRaisesRegex(ValueError, 'boundary'):
            closest_circle_on_radial_patch(circle(5, 3, 245, 375), face)


def linked_model(stock, kind, args, *, parameters=None, plane_params=None):
    frozen = Feature.create('Native stock', 'frozen_body', {'brep': encode_body(stock)})
    datum = Feature.create('Sketch plane', 'datum_plane', plane_params or {})
    source = Feature.create('Source', 'planar_sketch', args, datum.id)
    graph = FeatureGraph([frozen, datum, source], parameters or {})
    solid = graph.latest_solid
    index = next(n for n, face in enumerate(solid.faces()) if face.geom_type == kind)
    (name, _), = named_surface_projection_curves(graph.results[source.id])
    link, geometry = make_surface_projection(source.id, graph.results[source.id], name, frozen.id,
                                             solid, index, graph.body_names[frozen.id], closest=True)
    destination = Feature.create('Linked closest arc', 'planar_sketch', {'entities': [], 'links': [link]}, datum.id)
    return graph.inserting(len(graph.features), [destination]), frozen, source, destination, link, geometry


class RoundClosestLinkTest(unittest.TestCase):
    def test_torus_link_edits_reopens_and_does_not_rename_output(self):
        stock = cad.Solid.make_torus(12., 4.)
        graph, frozen, source, destination, link, geometry = linked_model(stock, cad.GeomType.TORUS, {
            'entities': [{'type': 'circle', 'center': 'C', 'radius': 'rad'}], 'points': {'C': [0., 0.]},
        }, parameters={'rad': 15.}, plane_params={'origin': [0., 0., 7.]})
        self.assertEqual(link['direction_mode'], TORUS_CIRCLE_CLOSEST)
        self.assertTrue(link['target_face']['body_frame'])
        expected = geometry.edges[0][0]
        with TemporaryDirectory() as directory:
            archive = Path(directory) / 'arc.fcad'
            save_snapshot(archive, graph.latest_solid, [], [], feature_graph=graph)
            self.assertEqual(archive_version(archive), 266)
            opened = load_snapshot(archive, include_feature_graph=True)[-1]
        opened.set_parameters({'rad': 9.})
        name, edge = opened.results[destination.id].linked_edges[0]
        self.assertEqual(name, expected)
        self.assertAlmostEqual(edge.radius, 12. - 12. / math.hypot(7., 3.))
        independently = rebuild_surface_projection(link, opened.results[source.id], opened.results[frozen.id],
                                                   opened.body_names[frozen.id])
        self.assertAlmostEqual(independently.edges[0][1].length, edge.length)

    def test_archive_gate_also_applies_when_new_mode_is_only_in_redo(self):
        graph, _, _, destination, _, _ = linked_model(
            cad.Solid.make_torus(12., 4.), cad.GeomType.TORUS, {
                'entities': [{'type': 'line', 'points': ['A', 'B']}],
                'points': {'A': [17, -5], 'B': [17, 5]},
            })
        before = FeatureGraph.from_data(graph.to_data())
        before.edit(destination.id, parameters={'entities': []})
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'in-redo.fcad'
            bad = Path(directory) / 'bad.fcad'
            save_snapshot(path, before.latest_solid, [], [], feature_graph=before,
                          graph_history={'undo': [], 'redo': [graph.to_data()]})
            self.assertEqual(archive_version(path), 266)
            self.assertFalse(load_snapshot(path, include_feature_graph=True)[-1].results[destination.id].linked_edges)
            with ZipFile(path) as source, ZipFile(bad, 'w') as downlevel:
                for name in source.namelist():
                    data = source.read(name)
                    if name == 'manifest.json':
                        manifest = json.loads(data)
                        manifest['version'] = 251
                        data = json.dumps(manifest).encode()
                    downlevel.writestr(name, data)
            with self.assertRaisesRegex(ValueError, 'surface projection archive'):
                load_snapshot(bad, include_feature_graph=True)

    def test_lost_torus_relinks_without_retargeting_to_identical_neighbor(self):
        from UI.model.sketch_lost_projections import lost_projections, relink_lost_projection

        graph, stock, source, destination, link, previous = linked_model(
            cad.Solid.make_torus(12., 4.), cad.GeomType.TORUS, {
                'entities': [{'type': 'line', 'points': ['A', 'B']}],
                'points': {'A': [17, -3], 'B': [17, 3]},
            })
        alternate = Feature.create('Other ring', 'frozen_body', {
            'brep': encode_body(cad.Solid.make_torus(11., 3.))})
        graph = graph.inserting(1, [alternate])
        broken = graph.without_features([stock])
        row, = lost_projections(broken, destination.id)
        self.assertTrue(row.can_relink and row.can_break)
        name, last = broken.results[destination.id].linked_edges[0]
        self.assertAlmostEqual(last.radius, 16.)
        self.assertEqual(name, previous.edges[0][0])
        key, _edge = named_surface_projection_curves(broken.results[source.id])[0]
        target = broken.results[alternate.id]
        index = next(i for i, face in enumerate(target.faces()) if face.geom_type == cad.GeomType.TORUS)
        new, geometry = make_surface_projection(source.id, broken.results[source.id], key, alternate.id, target,
                                                index, broken.body_names[alternate.id], closest=True, link_id=link['id'])
        repaired = relink_lost_projection(broken, destination.id, link['id'], new, geometry)
        self.assertFalse(lost_projections(repaired, destination.id))
        restored, changed = repaired.results[destination.id].linked_edges[0]
        self.assertEqual(restored, name)
        self.assertAlmostEqual(changed.radius, 14.)

    def test_link_dispatches_trimmed_sphere_and_torus_line_without_guessing_mode(self):
        args = {'entities': [{'type': 'line', 'points': ['A', 'B']}], 'points': {'A': [17, 2], 'B': [14, 6]}}
        for solids, kind, mode in ((cad.Solid.make_torus(12, 4), cad.GeomType.TORUS, TORUS_LINE_CLOSEST),
                                   (cad.Solid.make_sphere(10., angle1=-15., angle2=55.), cad.GeomType.SPHERE,
                                    SPHERE_PATCH_LINE_CLOSEST)):
            with self.subTest(mode=mode):
                _, _, _, _, link, result = linked_model(solids, kind, args)
                self.assertEqual(link['direction_mode'], mode)
                self.assertEqual(result.edges[0][1].geom_type, cad.GeomType.CIRCLE)

    def test_sector_recipe_modes_distinct_and_legacy_full_sphere_retained(self):
        # This arc crosses no radial side, so the new recipe is deterministic.
        args = {'points': {'A': [6, 0], 'B': [3, 3 * math.sqrt(3)], 'C': [0, 6]},
                'entities': [{'type': 'arc', 'points': ['A', 'C', 'B']}]}
        for stock, kind, mode in (
            (cad.Solid.make_cylinder(6., 10., angle=170.), cad.GeomType.CYLINDER, CYLINDER_PATCH_CIRCLE_CLOSEST),
            (cad.Solid.make_cone(6., 4., 10., angle=170.), cad.GeomType.CONE, CONE_PATCH_CIRCLE_CLOSEST),
            (cad.Solid.make_sphere(6.), cad.GeomType.SPHERE, 'closest_circle_sphere'),
        ):
            with self.subTest(mode=mode):
                _, _, _, _, link, _ = linked_model(stock, kind, args, plane_params={'origin': [0., 0., 5.]})
                self.assertEqual(link['direction_mode'], mode)


class RoundClosestControlTest(unittest.TestCase):
    def test_torus_preview_guides_apply_and_undo_are_visual_and_atomic(self):
        from unittest.mock import patch

        from PySide6 import QtWidgets

        import test_independent_sketch_projection as fixture
        import test_sketch_scene_constraints as native
        from UI.model.sketch_lost_projections import detach_sketch_links

        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, frozen, source, destination, _, _ = linked_model(
            cad.Solid.make_torus(12, 4), cad.GeomType.TORUS,
            {'entities': [{'type': 'line', 'points': ['A', 'B']}],
             'points': {'A': [20., -6.], 'B': [20., 6.]}},
        )
        graph.edit(destination.id, parameters={'entities': []})
        manager, _ = native.SketchSceneConstraintsTest.viewport(self, destination, graph)
        owner = fixture.IndependentSketchProjectionTest.owner(self, manager)
        self.addCleanup(native.dispose_viewport_test_widget, owner.window)

        def show(panel):
            panel.session = manager.sketch_modifier
            owner.sketch_modifier_panel = panel
            self.addCleanup(native.dispose_viewport_test_widget, panel)

        owner.show_sketch_modifier_panel = show
        before = graph.to_data()
        prompts = []

        def choose(kind, _title, *, allowed):
            prompts.append(kind)
            expected = {'sketch_curve': source.id, 'projection_face': frozen.id}[kind]
            self.assertIn(expected, allowed)
            return expected

        owner.choose_sketch_link_source = choose
        self.assertTrue(owner.start_sketch_surface_projection())
        panel = owner.sketch_modifier_panel
        session = manager.sketch_modifier
        self.addCleanup(manager.stop_sketch_modifier)
        mode = panel.findChild(QtWidgets.QComboBox, 'sketchSurfaceProjectionDirection')
        guides = panel.findChild(QtWidgets.QCheckBox, 'sketchClosestEndpointGuides')
        self.assertEqual(mode.currentData(), 'closest')
        face = next(n for n, face in enumerate(session.target_shape.faces()) if face.geom_type == cad.GeomType.TORUS)
        with patch.object(session, '_picked_source', return_value=next(iter(session.lines))), \
                patch.object(session, '_picked_target', return_value=face):
            session.apply()
            session.apply()
            self.assertEqual(len(session.preview), 1)
            self.assertEqual(session.preview_link['direction_mode'], TORUS_LINE_CLOSEST)
            guides.setChecked(True)
            self.assertEqual(len(session.preview), 3)
            self.assertTrue(all(not actor.GetPickable() for actor in session.preview))
            self.assertEqual(manager.history_edit_graph.to_data(), before)
            self.assertEqual(prompts, ['sketch_curve', 'projection_face'])
            guides.setChecked(False)
            self.assertEqual(len(session.preview), 1)
            panel.apply_button.click()
        committed = manager.history_edit_graph
        link, = committed.features[-1].parameters['links']
        name, original = committed.results[destination.id].linked_edges[0]
        self.assertEqual(name, link['id'] + ':arc')
        frozen_geometry = detach_sketch_links(committed, destination.id, (link['id'],))
        final, copy = frozen_geometry.results[destination.id].detached_edges[0]
        self.assertEqual(final, name)
        self.assertAlmostEqual(copy.length, original.length)
        manager.stop_sketch_modifier()
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), before)
        self.assertTrue(manager.redo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), committed.to_data())
        app.sendPostedEvents()


class SpherePatchVectorTest(unittest.TestCase):
    def setUp(self):
        from UI.model.sketch_trimmed_round_closest import vector_on_sphere_patch

        self.project = vector_on_sphere_patch
        self.full = by_kind(cad.Solid.make_sphere(10.), cad.GeomType.SPHERE)

    def patch(self, v0, v1, u0=0, u1=360):
        native = BRepAdaptor_Surface(self.full.wrapped).Sphere()
        return cad.Face(BRepBuilderAPI_MakeFace(native, *(math.radians(x) for x in (u0, u1, v0, v1))).Face())

    def test_missing_front_of_sphere_uses_unique_far_branch(self):
        from UI.model.sketch_trimmed_round_closest import VECTOR_PATCH_SPHERE_EXIT

        cap = self.patch(30, 85)
        source = line((4, -4, -15), (4, 4, -15))
        arc, mode = self.project(source, cap, (0, 0, 1))
        self.assertEqual(mode, VECTOR_PATCH_SPHERE_EXIT)
        for fraction in (0., .25, .75, 1.):
            x, y, z = arc.position_at(fraction)
            self.assertAlmostEqual(x, 4.)
            self.assertAlmostEqual(z, math.sqrt(84. - y*y))
        inverse, _ = self.project(source.reversed(), cap, (0, 0, 1))
        self.assertLess((inverse.position_at(1.) - arc.position_at(0.)).length, 1.e-7)

    def test_partial_near_branch_cannot_be_replaced_by_usable_far_branch(self):
        band = self.patch(-70, 89)
        source = line((2., -6., -15.), (2., 6., -15.))
        with self.assertRaisesRegex(ValueError, 'changes branch or leaves'):
            self.project(source, band, (0, 0, 1))

    def test_nonnegative_hit_changes_interior_when_endpoints_are_inside(self):
        band = self.patch(25, 70)
        source = line((3., -5., -15.), (3., 5., -15.))
        with self.assertRaisesRegex(ValueError, 'leaves'):
            self.project(source, band, (0, 0, 1))

    def test_true_enter_and_forward_branch_identity_not_silently_changed(self):
        from UI.model.sketch_trimmed_round_closest import VECTOR_PATCH_SPHERE_ENTER

        source = line((4, -4, -15), (4, 4, -15))
        edge, mode = self.project(source, self.patch(-80, 80), (0, 0, 1))
        self.assertEqual(mode, VECTOR_PATCH_SPHERE_ENTER)
        self.assertLess(edge.position_at(.5).Z, 0.)
        with self.assertRaisesRegex(ValueError, 'original forward'):
            self.project(source, self.patch(30, 89), (0, 0, 1), expected_mode=mode)

    def test_azimuth_seam_is_exact_and_requested_vector_should_not_be_reversed(self):
        band = self.patch(20, 85, 315, 430)
        source = line((5, -4, -15), (5, 7, -15))
        arc, _ = self.project(source, band, (0, 0, 1))
        self.assertGreater(arc.position_at(.5).Z, 0.)
        with self.assertRaisesRegex(ValueError, 'No forward'):
            self.project(source, band, (0, 0, -1))
        with self.assertRaisesRegex(ValueError, 'leaves'):
            self.project(source, self.patch(20, 85, 330, 430), (0, 0, 1))

    def test_mode_replays_round_trip_from_archive_and_keeps_forward_xyz(self):
        from UI.model.sketch_trimmed_round_closest import VECTOR_PATCH_SPHERE_EXIT

        frozen = Feature.create('Spherical cap', 'frozen_body', {
            'brep': encode_body(cad.Solid.make_sphere(10, angle1=25., angle2=85.))})
        datum = Feature.create('Source plane', 'datum_plane', {'origin': [0, 0, -15]})
        source = Feature.create('Line', 'planar_sketch', {
            'points': {'a': [4., -4.], 'b': [4., 'y']}, 'entities': [{'type': 'line', 'points': ['a', 'b']}],
        }, datum.id)
        graph = FeatureGraph([frozen, datum, source], {'y': 4.})
        idx = next(i for i, face in enumerate(graph.latest_solid.faces()) if face.geom_type == cad.GeomType.SPHERE)
        (name, _), = named_surface_projection_curves(graph.results[source.id])
        link, geometry = make_surface_projection(source.id, graph.results[source.id], name, frozen.id,
                                                 graph.latest_solid, idx, graph.body_names[frozen.id], (0, 0, 1))
        self.assertEqual(link['direction_mode'], VECTOR_PATCH_SPHERE_EXIT)
        self.assertEqual(link['vector'], [0, 0, 1])
        destination = Feature.create('Linked arc', 'planar_sketch', {'entities': [], 'links': [link]}, datum.id)
        graph = graph.inserting(len(graph.features), [destination])
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'cap-vector.fcad'
            save_snapshot(path, graph.latest_solid, [], [], feature_graph=graph)
            self.assertEqual(archive_version(path), 266)
            restored = load_snapshot(path, include_feature_graph=True)[-1]
        restored.set_parameters({'y': 6.})
        key, arc = restored.results[destination.id].linked_edges[0]
        self.assertEqual(key, geometry.edges[0][0])
        self.assertAlmostEqual(arc.position_at(1.).Y, 6.)
        self.assertAlmostEqual(arc.position_at(1.).Z, math.sqrt(48.))
