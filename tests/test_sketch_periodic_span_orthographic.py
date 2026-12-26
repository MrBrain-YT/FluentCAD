"""Exact orthographic projection of a directed finite trim across a periodic seam."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge
import numpy as np

from test_round_face_modifications import _frozen
from test_sketch_exact_orthographic import at_fraction, projected
from test_sketch_periodic_orthographic import POINTS, SPANS, WEIGHTS
from UI.model.curve_spans import native_curve
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.nurbs import periodic_nurbs_edge
from UI.model.sketch_links import make_sketch_link, validate_sketch_links
from UI.model.sketch_spline_orthographic import (
    EXACT_ORTHOGRAPHIC_PERIODIC, EXACT_ORTHOGRAPHIC_PERIODIC_SPAN, EXACT_ORTHOGRAPHIC_PERIODIC_SPAN_ARCHIVE,
    exact_orthographic_periodic_span, qualifies_exact_periodic_span,
)
from UI.model.snapshot import load_snapshot, save_snapshot


def interval(edge, start, end):
    basis, lo, hi = native_curve(edge)
    maker = BRepBuilderAPI_MakeEdge(basis, lo+start*(hi-lo), lo+end*(hi-lo))
    return cad.Edge(maker.Edge())


def source_solid(offset=(0., 0., 0.)):
    full = periodic_nurbs_edge([(x, y, 1.) for x, y, _ in POINTS], 3, WEIGHTS, SPANS)
    part = interval(full, .90, 1.25)
    chord = cad.Edge.make_line(part.position_at(1.), part.position_at(0.))
    face = cad.Face(cad.Wire([part, chord]))
    return cad.Solid.extrude(face, (0., 0., 5.)).translate(offset)


def periodic_cap_edge(shape, z=6.):
    return next(i for i, edge in enumerate(shape.edges())
                if edge.geom_type == cad.GeomType.BSPLINE and native_curve(edge)[0].IsPeriodic()
                and abs(edge.position_at(.5).Z-z) < 1.e-7)


class ExactPeriodicSpanOrthographicTest(TestCase):
    def assert_directed(self, source, image, target):
        from UI.model.sketch_projected_endpoints import oriented_edge_endpoints

        curve, a, b = native_curve(source)
        result, lo, hi = native_curve(image)
        self.assertTrue(curve.IsPeriodic())
        self.assertFalse(image.is_closed)
        self.assertTrue(image.is_valid)
        self.assertFalse(result.IsPeriodic())
        self.assertEqual(source.is_forward, image.is_forward)
        self.assertEqual(curve.Degree(), result.Degree())
        self.assertEqual(curve.IsRational(), result.IsRational())
        self.assertAlmostEqual(b-a, hi-lo, places=9)
        for t in np.linspace(0., 1., 43):
            actual = at_fraction(image, t)
            self.assertLess((actual-projected(at_fraction(source, t), target)).length, 2.e-8)
            self.assertAlmostEqual(target.to_local_coords(actual).Z, 0., places=9)
        anchors = [tuple(projected(at_fraction(source, t), target)) for t in (0., 1.)]
        signed_parameters = (lo, hi) if source.is_forward else (hi, lo)
        np.testing.assert_allclose(oriented_edge_endpoints(image, anchors), signed_parameters, atol=1.e-9)

    def test_native_finite_and_wrapped_periodic_domains_keep_original_direction(self):
        target = cad.Plane(origin=(11., -7., 5.), x_dir=(1., -.25, 0.), z_dir=(.2, .8, 1.))
        for full in (cad.Edge.make_spline(POINTS, periodic=True),
                     periodic_nurbs_edge(POINTS, 3, WEIGHTS, SPANS)):
            self.assertFalse(qualifies_exact_periodic_span(full, target))
            with self.assertRaisesRegex(ValueError, 'open trim'):
                exact_orthographic_periodic_span(full, target)
            for start, end in ((.13, .72), (.90, 1.25), (1.14, 1.60)):
                part = interval(full, start, end)
                for source in (part, part.reversed()):
                    with self.subTest(start=start, end=end, forward=source.is_forward):
                        self.assertTrue(qualifies_exact_periodic_span(source, target))
                        result = exact_orthographic_periodic_span(source, target)
                        self.assert_directed(source, result, target)

    def test_parallel_source_stays_legacy_and_edge_on_trim_stays_a_finite_curve(self):
        full = periodic_nurbs_edge([(x, y, 2.) for x, y, _ in POINTS], 3, WEIGHTS, SPANS)
        part = interval(full, .05, .28)
        self.assertFalse(qualifies_exact_periodic_span(part, cad.Plane.XY))
        self.assertTrue(qualifies_exact_periodic_span(part, cad.Plane.XZ))
        result = exact_orthographic_periodic_span(part, cad.Plane.XZ)
        self.assert_directed(part, result, cad.Plane.XZ)
        for t in np.linspace(0., 1., 11):
            self.assertAlmostEqual(at_fraction(result, t).Z, 2., places=9)

    def test_real_brep_edge_binding_survives_archive_and_receiver_edit(self):
        model = _frozen(source_solid())
        frame = Feature.create('Receiving work plane', 'datum_plane', {
            'origin': [1., -2., 0.], 'normal': [.2, .8, 1.], 'x_dir': [1., -.25, 0.],
        })
        sketch = Feature.create('Projection from trimmed stock', 'planar_sketch', {'entities': []}, frame.id)
        graph = FeatureGraph([model, frame, sketch])
        original = graph.results[model.id]
        target = graph.results[frame.id]
        names = graph.body_names[model.id]
        index = periodic_cap_edge(original)
        source = original.edges()[index]
        self.assertTrue(qualifies_exact_periodic_span(source, target))
        link, geometry = make_sketch_link('project', 'edge', model.id, original, index, names, target)
        self.assertIs(link[EXACT_ORTHOGRAPHIC_PERIODIC_SPAN], True)
        self.assertNotIn(EXACT_ORTHOGRAPHIC_PERIODIC, link)
        wrong = {**link, EXACT_ORTHOGRAPHIC_PERIODIC: True}
        with self.assertRaisesRegex(ValueError, 'exact orthographic'):
            validate_sketch_links([wrong])
        name, image = geometry.edges[0]
        self.assert_directed(source, image, target)
        graph.edit(sketch.id, parameters={'entities': [], 'links': [link]})
        with TemporaryDirectory() as work:
            snapshot = Path(work, 'Exact finite projection.fcad')
            save_snapshot(snapshot, graph.latest_solid, [], [], feature_graph=graph)
            opened = load_snapshot(snapshot, include_feature_graph=True)[-1]
            with ZipFile(snapshot) as archive:
                manifest = json.loads(archive.read('manifest.json'))
                self.assertEqual(manifest['version'], EXACT_ORTHOGRAPHIC_PERIODIC_SPAN_ARCHIVE)
                bad = Path(work, 'Downgraded finite projection.fcad')
                with ZipFile(bad, 'w') as tampered:
                    for member in archive.namelist():
                        if member == 'manifest.json':
                            tampered.writestr(member, json.dumps({**manifest, 'version': 678}))
                        else:
                            tampered.writestr(member, archive.read(member))
            with self.assertRaisesRegex(ValueError, 'archive data'):
                load_snapshot(bad, include_feature_graph=True)
        self.assertEqual(opened.to_data(), graph.to_data())
        opened.edit(frame.id, parameters={
            'origin': [3., 0., 2.], 'normal': [.4, .6, 1.], 'x_dir': [1., -2./3., 0.],
        })
        new_target = opened.results[frame.id]
        updated_name, updated = opened.results[sketch.id].linked_edges[0]
        self.assertEqual(updated_name, name)
        self.assert_directed(source, updated, new_target)
        self.assertGreater((at_fraction(image, .4)-at_fraction(updated, .4)).length, .25)

    def test_lost_brep_edge_repair_retains_trim_recipe_and_identity(self):
        from UI.model.sketch_lost_projections import lost_projections, relink_lost_projection

        first = _frozen(source_solid())
        second = _frozen(source_solid((7., -4., 0.)))
        frame = Feature.create('Receiving work plane', 'datum_plane', {
            'normal': [.2, .8, 1.], 'x_dir': [1., -.25, 0.],
        })
        sketch = Feature.create('B-rep projected edge', 'planar_sketch', {'entities': []}, frame.id)
        graph = FeatureGraph([first, second, frame, sketch])
        target = graph.results[frame.id]
        old_shape = graph.results[first.id]
        link, geometry = make_sketch_link('project', 'edge', first.id, old_shape,
                                          periodic_cap_edge(old_shape), graph.body_names[first.id], target)
        graph.edit(sketch.id, parameters={'entities': [], 'links': [link]})
        replacement_shape = graph.results[second.id]
        graph.edit(first.id, parameters=_frozen(cad.Box(3., 4., 5.)).parameters)
        row, = lost_projections(graph, sketch.id)
        self.assertEqual(row.identifier, link['id'])
        baseline = graph.to_data()
        replacement = graph.results[second.id]
        self.assertEqual(len(replacement.edges()), len(replacement_shape.edges()))
        index = periodic_cap_edge(replacement)
        args = ('project', 'edge', second.id, replacement, index, graph.body_names[second.id],
                target, row.identifier)
        wrong, preview = make_sketch_link(*args, periodic_span=False)
        self.assertNotIn(EXACT_ORTHOGRAPHIC_PERIODIC_SPAN, wrong)
        with self.assertRaisesRegex(ValueError, 'original orthographic projection mode'):
            relink_lost_projection(graph, sketch.id, row.identifier, wrong, preview)
        self.assertEqual(graph.to_data(), baseline)
        exact, preview = make_sketch_link(*args, periodic_span=True)
        repaired = relink_lost_projection(graph, sketch.id, row.identifier, exact, preview)
        self.assertFalse(lost_projections(repaired, sketch.id))
        verified, = repaired.feature_step(sketch.id).parameters['links']
        self.assertEqual(verified['id'], row.identifier)
        self.assertEqual(verified['source_id'], second.id)
        self.assertIs(verified[EXACT_ORTHOGRAPHIC_PERIODIC_SPAN], True)
        name, result = repaired.results[sketch.id].linked_edges[0]
        self.assertEqual(name, geometry.edges[0][0])
        self.assert_directed(replacement.edges()[index], result, target)
        self.assertEqual(graph.to_data(), baseline)

    def test_native_project_command_previews_one_trimmed_brep_edge(self):
        from PySide6 import QtCore, QtTest, QtWidgets
        import test_independent_sketch_projection as independent_fixture
        import test_sketch_scene_constraints as viewport_fixture

        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        model = _frozen(source_solid())
        frame = Feature.create('Receiving work plane', 'datum_plane', {
            'normal': [.2, .8, 1.], 'x_dir': [1., -.25, 0.],
        })
        sketch = Feature.create('Projection preview', 'planar_sketch', {'entities': []}, frame.id)
        graph = FeatureGraph([model, frame, sketch])
        manager, _ = viewport_fixture.SketchSceneConstraintsTest.viewport(self, sketch, graph)
        owner = independent_fixture.IndependentSketchProjectionTest.owner(self, manager)
        self.assertTrue(owner.start_sketch_link_command('project', 'edge'))
        panel = owner.sketch_modifier_panel
        session = manager.sketch_modifier
        session.source_id = model.id
        session.shape = manager.history_edit_graph.results[model.id]
        index = periodic_cap_edge(session.shape)
        session.preselected = (index,)
        baseline = manager.history_edit_graph.to_data()
        session.hover()
        link, = session.links
        self.assertIs(link[EXACT_ORTHOGRAPHIC_PERIODIC_SPAN], True)
        from UI.model.sketch_brep_blend_endpoints import BREP_BLEND_ENDS

        self.assertEqual(len(link[BREP_BLEND_ENDS]), 2)
        named, preview = session.projected_geometry[0].edges[0]
        self.assertEqual(session.projected_geometry[0].endpoint_anchors[0][0], named)
        self.assert_directed(session.shape.edges()[index], preview, graph.results[frame.id])
        self.assertTrue(session.preview_actors)
        self.assertTrue(all(not actor.GetPickable() for actor in session.preview_actors))
        self.assertEqual(manager.history_edit_graph.to_data(), baseline)
        QtTest.QTest.mouseClick(panel.done_button, QtCore.Qt.LeftButton)
        self.assertIsNone(manager.sketch_modifier)
        self.assertEqual(manager.history_edit_graph.to_data(), baseline)
