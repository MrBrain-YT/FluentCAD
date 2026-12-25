"""A tilted transverse circle on a cone is a rational quartic, not an ellipse."""
from math import cos, sin, tau
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile
import json

import build123d as cad
from PySide6 import QtCore, QtTest, QtWidgets
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge
from OCP.Geom import Geom_Ellipse

import test_independent_sketch_projection as owner_fixture
import test_sketch_scene_constraints as viewport_fixture
from test_sketch_exact_orthographic import at_fraction
from test_tilted_ellipse_cylinder_closest import COS, MAJOR, NORMAL
from UI.main.shell_language import ShellLanguage
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.project_to_surface import (
    SurfaceProjectionReferenceLost, make_surface_projection, named_surface_projection_curves,
)
from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_tilted_ellipse_cone import (
    TILTED_CLOSED_ELLIPSE_CONE_ARCHIVE, TILTED_CLOSED_ELLIPSE_CONE_CLOSEST,
    TILTED_CLOSED_ELLIPSE_CONE_END_RIM, TILTED_CLOSED_ELLIPSE_CONE_START_RIM,
    TILTED_ELLIPSE_CONE_ARCHIVE, TILTED_ELLIPSE_CONE_CLOSEST, TILTED_ELLIPSE_CONE_END_RIM,
    TILTED_ELLIPSE_CONE_MIXED, TILTED_ELLIPSE_CONE_RIM_ARCHIVE, TILTED_ELLIPSE_CONE_START_RIM,
    closest_tilted_ellipse_on_cone, tilted_ellipse_cone_mode,
)
from UI.model.snapshot import load_snapshot, save_snapshot


def conical_face(bottom=6., top=9., angle=360.):
    return next(f for f in cad.Solid.make_cone(bottom, top, 18., angle=angle).faces()
                if f.geom_type == cad.GeomType.CONE)


def source_arc(start=28., end=98., *, x=0., z=8., minor=5.):
    return cad.Edge.make_ellipse(5./COS, minor, plane=cad.Plane(origin=(x, 0., z), x_dir=MAJOR, z_dir=NORMAL),
                                 start_angle=start, end_angle=end)


def design(*, closed=False, altitude=1.):
    cone = Feature.create('Original finite BREP cone', 'primitive', {
        'type': 'cone', 'dimensions': [6., 'upper', 18.],
    })
    datum = Feature.create('Independent source plane', 'datum_plane', {
        'origin': [0., 0., 'altitude'], 'x_dir': list(MAJOR), 'normal': list(NORMAL),
    })
    trim = {'is_closed': True} if closed else {'is_closed': False, 'start_angle': 28., 'end_angle': 245.}
    sketch = Feature.create('Independent conic', 'planar_sketch', {'points': {'c': [0., 0.]}, 'entities': [{
        'type': 'ellipse', 'center': 'c', 'radius_x': 'radial_trace / ' + repr(COS), 'radius_y': 'minor',
        'rotation': 0., **trim,
    }]}, datum.id)
    receiver = Feature.create('Cone projection', 'planar_sketch', {'entities': []}, datum.id)
    graph = FeatureGraph([cone, datum, sketch, receiver], parameters={'upper': 9., 'radial_trace': 5., 'minor': 5., 'altitude': altitude})
    index = next(i for i, face in enumerate(graph.results[cone.id].faces()) if face.geom_type == cad.GeomType.CONE)
    key, _ = named_surface_projection_curves(graph.results[sketch.id])[0]
    return graph, cone, sketch, receiver, key, index


class TiltedEllipseConeTest(TestCase):
    def assert_nearest_path(self, source, image, face, pieces):
        self.assertEqual(image.geom_type, cad.GeomType.BSPLINE)
        self.assertEqual(image.is_closed, source.is_closed)
        self.assertEqual(image.is_forward, source.is_forward)
        spline = image.geom_adaptor().BSpline()
        self.assertEqual(spline.Degree(), 4)
        self.assertEqual(spline.NbKnots(), pieces+1)
        self.assertTrue(spline.IsRational())
        support = face.geom_adaptor().Cone()
        axis = cad.Vector(support.Axis().Direction().Coord())
        origin = cad.Vector(support.Location().Coord())
        tilt = support.SemiAngle()
        for i in range(31):
            q = at_fraction(image, i/30)
            ray = q-origin
            radial = (ray-axis*ray.dot(axis)).normalized()
            source_curve = source.geom_adaptor()
            ellipse = source_curve.Ellipse()
            a = cad.Vector(ellipse.Position().XDirection().Coord()) * ellipse.MajorRadius()
            b = cad.Vector(ellipse.Position().YDirection().Coord()) * ellipse.MinorRadius()
            x = (a-axis*a.dot(axis)).normalized()
            y = (b-axis*b.dot(axis)).normalized()
            u, v = radial.dot(x), radial.dot(y)
            p = cad.Vector(ellipse.Location().Coord()) + a*u + b*v
            self.assertLess(source.distance_to(cad.Vertex(*p)), 2.e-7)
            h = (p-origin).dot(axis)
            r = (p-origin-axis*h).length
            station = (r-support.RefRadius())*sin(tilt) + h*cos(tilt)
            expected = origin + axis*(station*cos(tilt)) + radial*(support.RefRadius()+station*sin(tilt))
            self.assertLess((q-expected).length, 2.e-7)
            self.assertAlmostEqual(face.distance_to(cad.Vertex(*p)), (p-q).length, places=7)
            if i in (0, 30):
                self.assertLess((p-at_fraction(source, i/30)).length, 2.e-7)
        curve = image.geom_adaptor()
        if source.is_closed:
            first, last = (cad.Vector(curve.DN(t, 1).Coord()) for t in (0., float(pieces)))
            self.assertLess((first-last).length, 2.e-7)
        for knot in range(1, pieces):
            before, after = (cad.Vector(curve.DN(knot + offset, 1).Coord()).normalized() for offset in (-1.e-7, 1.e-7))
            self.assertGreater(before.dot(after), 1.-1.e-10)

    def test_quartic_open_spans_and_reversed_native_seam(self):
        for start, end, pieces in ((28., 98., 1), (315., 95., 2), (25., 348., 4)):
            with self.subTest(start=start, end=end):
                source = source_arc(start, end)
                face = conical_face()
                self.assert_nearest_path(source, closest_tilted_ellipse_on_cone(source, face), face, pieces)
                pose = cad.Pos(19., -6., 23.) * cad.Rot(-16., 21., 73.)
                rotated_source, rotated_face = source.reversed().moved(pose), conical_face(9., 6.).moved(pose)
                self.assert_nearest_path(rotated_source, closest_tilted_ellipse_on_cone(rotated_source, rotated_face),
                                         rotated_face, pieces)

    def test_no_fitted_fallback_for_nonconstant_radial_trace_or_unsafe_trim(self):
        for source, face, explanation in (
                (source_arc(x=.1), conical_face(), 'cone axis'),
                (source_arc(minor=4.8), conical_face(), 'circular transverse trace'),
                (source_arc(z=-2.), conical_face(), 'crosses or touches a finite conical rim'),
                (source_arc(), conical_face(angle=210.), 'complete conical band'),
                (source_arc(), conical_face(top=0.), 'away from the apex')):
            with self.subTest(explanation=explanation), self.assertRaisesRegex(ValueError, explanation):
                closest_tilted_ellipse_on_cone(source, face)

    def test_archive_rebuild_recovers_after_ineligible_edit_without_changing_identity(self):
        graph, cone, sketch, receiver, key, index = design()
        target, model = graph.results[cone.id], graph.results[sketch.id]
        link, geometry = make_surface_projection(sketch.id, model, key, cone.id, target, index,
                                                 graph.body_names[cone.id], closest=True)
        self.assertEqual(link['direction_mode'], TILTED_ELLIPSE_CONE_CLOSEST)
        name, result = geometry.edges[0]
        self.assertTrue(geometry.spatial)
        self.assertTrue(name.endswith(':curve'))
        self.assert_nearest_path(dict(named_surface_projection_curves(model))[key], result, target.faces()[index], 3)
        graph.edit(receiver.id, parameters={'entities': [], 'links': [link]})
        with TemporaryDirectory() as work:
            snapshot = Path(work, 'Exact tilted ellipse on conical band.fcad')
            save_snapshot(snapshot, graph.latest_solid, [], [], feature_graph=graph)
            opened = load_snapshot(snapshot, include_feature_graph=True)[-1]
            with ZipFile(snapshot) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'], TILTED_ELLIPSE_CONE_ARCHIVE)
        self.assertEqual(graph.to_data(), opened.to_data())
        params = dict(opened.parameters)
        opened.set_parameters({**params, 'radial_trace': 4.7, 'minor': 4.7})
        self.assertFalse(opened.link_issues)
        current, image = opened.results[receiver.id].linked_edges[0]
        self.assertEqual(current, name)
        self.assertNotAlmostEqual(result.length, image.length, places=4)
        self.assert_nearest_path(dict(named_surface_projection_curves(opened.results[sketch.id]))[key],
                                 image, opened.results[cone.id].faces()[index], 3)
        opened.set_parameters({**params, 'minor': 4.7})
        row, = lost_projections(opened, receiver.id)
        self.assertEqual(row.identifier, link['id'])
        with self.assertRaises(SurfaceProjectionReferenceLost):
            make_surface_projection(sketch.id, opened.results[sketch.id], key, cone.id,
                                    opened.results[cone.id], index, opened.body_names[cone.id],
                                    closest=True, preserve_tilted_cone=TILTED_ELLIPSE_CONE_CLOSEST)
        opened.set_parameters(params)
        self.assertFalse(lost_projections(opened, receiver.id))
        self.assertEqual(opened.results[receiver.id].linked_edges[0][0], name)

    def test_closed_chart_has_one_native_seam_at_the_authored_source_station(self):
        ellipse = Geom_Ellipse(source_arc().geom_adaptor().Ellipse())
        native = cad.Edge(BRepBuilderAPI_MakeEdge(ellipse, .63, .63 + tau).Edge())
        face = conical_face()
        self.assertTrue(native.is_closed)
        pose = cad.Pos(-11., 19., 12.) * cad.Rot(11., 29., -42.)
        for raw, support in ((native, face), (native.reversed().moved(pose), face.moved(pose))):
            image = closest_tilted_ellipse_on_cone(raw, support, mode=TILTED_CLOSED_ELLIPSE_CONE_CLOSEST)
            self.assert_nearest_path(raw, image, support, 4)
            self.assertEqual(len(image.vertices()), 1)
            self.assertLess((at_fraction(image, 0.)-at_fraction(image, 1.)).length, 1.e-9)
            with self.assertRaisesRegex(ValueError, 'original open or closed'):
                closest_tilted_ellipse_on_cone(raw, support, mode=TILTED_ELLIPSE_CONE_CLOSEST)

    def test_closed_mode_reopens_and_refuses_open_replacement_while_keeper_is_cached(self):
        graph, cone, sketch, receiver, key, index = design(closed=True)
        args = (sketch.id, graph.results[sketch.id], key, cone.id, graph.results[cone.id],
                index, graph.body_names[cone.id])
        link, geometry = make_surface_projection(*args, closest=True)
        key_before, exact_before = geometry.edges[0]
        self.assertEqual(link['direction_mode'], TILTED_CLOSED_ELLIPSE_CONE_CLOSEST)
        graph.edit(receiver.id, parameters={'entities': [], 'links': [link]})
        with TemporaryDirectory() as work:
            snapshot = Path(work, 'Exact closed conical nearest loop.fcad')
            save_snapshot(snapshot, graph.latest_solid, [], [], feature_graph=graph)
            opened = load_snapshot(snapshot, include_feature_graph=True)[-1]
            with ZipFile(snapshot) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'], TILTED_CLOSED_ELLIPSE_CONE_ARCHIVE)
        original = opened.feature_step(sketch.id).parameters
        entity, = original['entities']
        opened.edit(sketch.id, parameters={**original, 'entities': [
            {**entity, 'is_closed': False, 'start_angle': 28., 'end_angle': 98.},
        ]})
        row, = lost_projections(opened, receiver.id)
        self.assertEqual(row.identifier, link['id'])
        key_after, exact_after = opened.results[receiver.id].linked_edges[0]
        self.assertEqual(key_before, key_after)
        self.assertTrue(exact_after.is_closed)
        self.assertAlmostEqual(exact_before.length, exact_after.length, places=7)
        replacement, _ = named_surface_projection_curves(opened.results[sketch.id])[0]
        with self.assertRaisesRegex(SurfaceProjectionReferenceLost, 'original open or closed'):
            make_surface_projection(sketch.id, opened.results[sketch.id], replacement, cone.id,
                                    opened.results[cone.id], index, opened.body_names[cone.id], closest=True,
                                    preserve_tilted_cone=TILTED_CLOSED_ELLIPSE_CONE_CLOSEST)
        opened.edit(sketch.id, parameters=original)
        self.assertFalse(lost_projections(opened, receiver.id))
        self.assertEqual(opened.results[receiver.id].linked_edges[0][0], key_before)

    def test_open_and_closed_on_both_rims_preserve_azimuth_closure_and_reversed_native_clock(self):
        for closed in (False, True):
            angles = (0., 360.) if closed else (315., 95.)
            for lo, height in ((True, -7.), (False, 28.)):
                for radii in ((6., 9.), (9., 6.)):
                    with self.subTest(closed=closed, low=lo, radii=radii):
                        pose = cad.Pos(16., -7., 13.) * cad.Rot(23., 14., -32.)
                        raw = source_arc(*angles, z=height).reversed().moved(pose)
                        face = conical_face(*radii).moved(pose)
                        mode = tilted_ellipse_cone_mode(raw, face)
                        modes = ((TILTED_CLOSED_ELLIPSE_CONE_START_RIM, TILTED_CLOSED_ELLIPSE_CONE_END_RIM)
                                 if closed else (TILTED_ELLIPSE_CONE_START_RIM, TILTED_ELLIPSE_CONE_END_RIM))
                        self.assertEqual(mode, modes[not lo])
                        rim = closest_tilted_ellipse_on_cone(raw, face, mode=mode)
                        self.assertEqual(rim.geom_type, cad.GeomType.CIRCLE)
                        self.assertEqual(rim.is_closed, closed)
                        self.assertEqual(rim.is_forward, raw.is_forward)
                        self.assertAlmostEqual(rim.radius, radii[not lo], places=7)
                        expected_center = cad.Vertex(0., 0., 0. if lo else 18.).moved(pose).center()
                        self.assertLess((rim.arc_center-expected_center).length, 2.e-7)
                        for t in (0., .09, .27, .48, .72, .89, 1.):
                            p, q = (at_fraction(edge, t) for edge in (raw, rim))
                            self.assertAlmostEqual((p-q).length, face.distance_to(cad.Vertex(*p)), places=7)

    def test_whole_span_proof_rejects_mixed_interior_even_if_both_ends_select_same_rim(self):
        face = conical_face()
        raw = source_arc(260., 100., z=-1.)
        self.assertEqual(tilted_ellipse_cone_mode(raw, face), TILTED_ELLIPSE_CONE_MIXED)
        cone = face.geom_adaptor().Cone()
        axis = cad.Vector(cone.Axis().Direction().Coord())
        origin = cad.Vector(cone.Location().Coord())

        def foot(t):
            p = at_fraction(raw, t) - origin
            h = p.dot(axis)
            return ((p-axis*h).length-cone.RefRadius())*sin(cone.SemiAngle()) + h*cos(cone.SemiAngle())

        boundary = BRepAdaptor_Surface(face.wrapped, True).FirstVParameter()
        self.assertLess(max(foot(0.), foot(1.)), boundary)
        self.assertGreater(foot(.5), boundary)
        with self.assertRaisesRegex(ValueError, 'crosses or touches'):
            closest_tilted_ellipse_on_cone(raw, face, mode=TILTED_ELLIPSE_CONE_START_RIM)

    def test_rim_archive_does_not_jump_to_other_end_after_edit(self):
        graph, cone, sketch, receiver, key, index = design(altitude=-18.)
        link, geometry = make_surface_projection(sketch.id, graph.results[sketch.id], key, cone.id,
                                                 graph.results[cone.id], index, graph.body_names[cone.id], closest=True)
        identity, original = geometry.edges[0]
        self.assertEqual(link['direction_mode'], TILTED_ELLIPSE_CONE_START_RIM)
        graph.edit(receiver.id, parameters={'entities': [], 'links': [link]})
        with TemporaryDirectory() as work:
            snapshot = Path(work, 'Exact directed conical rim.fcad')
            save_snapshot(snapshot, graph.latest_solid, [], [], feature_graph=graph)
            opened = load_snapshot(snapshot, include_feature_graph=True)[-1]
            with ZipFile(snapshot) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'], TILTED_ELLIPSE_CONE_RIM_ARCHIVE)
        params = dict(opened.parameters)
        opened.set_parameters({**params, 'altitude': 26.})
        self.assertEqual(lost_projections(opened, receiver.id)[0].identifier, link['id'])
        key_cached, cached = opened.results[receiver.id].linked_edges[0]
        self.assertEqual(key_cached, identity)
        self.assertLess((cached.arc_center-original.arc_center).length, 1.e-7)
        with self.assertRaisesRegex(SurfaceProjectionReferenceLost, 'original open or closed conical projection and rim'):
            make_surface_projection(sketch.id, opened.results[sketch.id], key, cone.id, opened.results[cone.id], index,
                                    opened.body_names[cone.id], closest=True,
                                    preserve_tilted_cone=TILTED_ELLIPSE_CONE_START_RIM)
        opened.set_parameters(params)
        self.assertFalse(lost_projections(opened, receiver.id))
        self.assertEqual(opened.results[receiver.id].linked_edges[0][0], identity)

    def test_native_rim_clamp_keeps_arc_endpoint_guides_and_one_undo(self):
        self._native_preview(closed=False, altitude=-18., expected=TILTED_ELLIPSE_CONE_START_RIM)

    def test_native_closed_projection_has_only_one_seam_guide(self):
        self._native_preview(closed=True)

    def test_native_projection_preview_and_rollback_are_one_transaction(self):
        self._native_preview(closed=False)

    def _native_preview(self, *, closed, altitude=1., expected=None):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, cone, sketch, receiver, key, index = design(closed=closed, altitude=altitude)
        rim = expected == TILTED_ELLIPSE_CONE_START_RIM
        expected = expected or (TILTED_CLOSED_ELLIPSE_CONE_CLOSEST if closed else TILTED_ELLIPSE_CONE_CLOSEST)
        native = cad.GeomType.CIRCLE if rim else cad.GeomType.BSPLINE
        caption = 'Точная круговая проекция:' if rim else 'Точная рациональная кривая на конусе:'
        manager, _ = viewport_fixture.SketchSceneConstraintsTest.viewport(self, receiver, graph)
        owner = owner_fixture.IndependentSketchProjectionTest.owner(self, manager)
        self.addCleanup(viewport_fixture.dispose_viewport_test_widget, owner.window)
        initial = manager.history_edit_graph.to_data()

        def choose(kind, title, *, allowed):
            selected = sketch.id if kind == 'sketch_curve' else cone.id
            self.assertIn(selected, allowed)
            return selected

        owner.choose_sketch_link_source = choose
        statuses = []
        owner.report_status = statuses.append
        owner.shell_language = ShellLanguage(owner)
        owner.shell_language.locale = 'Russian'
        manager.status_callback = statuses.append
        self.assertTrue(owner.start_sketch_surface_projection(), statuses)
        panel, session = owner.sketch_modifier_panel, manager.sketch_modifier
        self.addCleanup(manager.stop_sketch_modifier)
        controller = panel.findChild(QtWidgets.QComboBox)
        controller.setCurrentIndex(controller.findData('closest'))
        session.set_closest_guides(True)
        session._picked_source = lambda: key
        session._picked_target = lambda: index
        manager._on_click()
        manager._on_click()
        pending, = session.preview_links
        self.assertEqual(pending['direction_mode'], expected)
        preview, = session.preview_geometry
        self.assertEqual(preview.edges[0][1].geom_type, native)
        self.assertTrue(any(caption in status for status in statuses), statuses)
        self.assertEqual(len(session.preview), 2 if closed else 3)  # curve and endpoint witnesses
        self.assertEqual(manager.history_edit_graph.to_data(), initial)
        QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
        QtTest.QTest.mouseClick(panel.done_button, QtCore.Qt.LeftButton)
        result = manager.history_edit_graph
        link, = result.feature_step(receiver.id).parameters['links']
        self.assertEqual(link['direction_mode'], expected)
        self.assertEqual(result.results[receiver.id].linked_edges[0][1].geom_type, native)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), initial)
        self.assertFalse(manager.undo_solid())
