"""Finish an exact Form surface while keeping the editable history distinct."""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad
from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Surface

from UI.model.feature_graph import Feature, FeatureGraph, RebuildError, feature_dependencies
from UI.model.form_plane import FORM_PLANE_KIND
from UI.model.form_plane_cross_refinement import set_form_cross_pole
from UI.model.form_plane_output import FORM_PLANE_OUTPUT_ARCHIVE, FORM_PLANE_OUTPUT_KIND, build_form_plane_output
from UI.model.parametric_surface_extension import TRIM_PARAMETRIC_SURFACE_KIND
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.surface_body import SurfaceBody
from test_form_plane_cross_refinement import base_case, insert, set_pair
from test_form_plane_local_column import sample
from test_planar_patch_surface import _brep


def fixture():
    plate = Feature.create('Tilted source support', 'datum_plane', {
        'origin': [7., -3., 12.], 'normal': [1., -1., 2.], 'x_dir': [1., 1., 0.],
    })
    shape = Feature.create('Editable U/V Form', FORM_PLANE_KIND, set_pair(insert(base_case())), plate.id)
    previous = Feature.create('Pre-existing trim', TRIM_PARAMETRIC_SURFACE_KIND,
                              {'ranges': [.1, .9, .12, .91]}, shape.id)
    finished = Feature.create('Completed exact surface', FORM_PLANE_OUTPUT_KIND, {}, shape.id)
    trim = Feature.create('Trim of completed result', TRIM_PARAMETRIC_SURFACE_KIND,
                          {'ranges': [.16, .84, .19, .85]}, finished.id)
    return plate, shape, previous, finished, trim


def adapter(body):
    return BRepAdaptor_Surface(body.face.wrapped, True)


class FormPlaneOutputTest(TestCase):
    def assert_geometry(self, first, second):
        a, b = map(adapter, (first, second))
        for limits in ('FirstUParameter', 'LastUParameter', 'FirstVParameter', 'LastVParameter'):
            self.assertEqual(getattr(a, limits)(), getattr(b, limits)())
        for u, v in ((0., 0.), (.11, .13), (.31, .37), (.74, .82), (1., 1.)):
            self.assertLess((sample(a, u, v)-sample(b, u, v)).length, 2.e-8)
        self.assertAlmostEqual(first.face.area, second.face.area, places=8)
        self.assertEqual(first.face.wrapped.Orientation(), second.face.wrapped.Orientation())

    def test_exact_native_copy_replays_as_surface_without_disturbing_earlier_history(self):
        plate, shape, previous, finished, trim = fixture()
        original = FeatureGraph([plate, shape, previous])
        saved_source = _brep(original.results[shape.id].face)
        saved_trim = _brep(original.results[previous.id].face)
        design = original.inserting(len(original.features), [finished, trim])
        editable, output = (design.results[feature.id] for feature in (shape, finished))
        self.assertEqual((type(output), output.operation), (SurfaceBody, FORM_PLANE_OUTPUT_KIND))
        self.assertFalse(output.face.is_same(editable.face))
        self.assertNotEqual(BRep_Tool.Surface_s(output.face.wrapped), BRep_Tool.Surface_s(editable.face.wrapped))
        self.assert_geometry(editable, output)
        self.assertLess(design.results[trim.id].face.area, output.face.area)
        self.assertEqual({row[1] for row in design.surface_body_steps()}, {shape.id, previous.id, finished.id, trim.id})
        self.assertEqual(set(feature_dependencies(design.feature_step(finished.id))), {shape.id})
        self.assertEqual(set(feature_dependencies(design.feature_step(trim.id))), {finished.id})
        self.assertEqual(design.feature_step(shape.id).parameters, shape.parameters)
        self.assertEqual(design.feature_step(previous.id).input_id, shape.id)
        self.assertIsNone(design.latest_solid)
        self.assertEqual(_brep(editable.face), saved_source)
        self.assertEqual(_brep(design.results[previous.id].face), saved_trim)
        self.assertEqual(len(original.features), 3)

    def test_upstream_pose_and_cage_edit_rebuild_then_suppression_propagates_without_old_surface(self):
        plate, shape, previous, finished, trim = fixture()
        graph = FeatureGraph([plate, shape, previous, finished, trim])
        before = sample(adapter(graph.results[finished.id]), .20, .22)
        graph.edit(shape.id, parameters=set_form_cross_pole(shape.parameters, 'row', 2, [.08, -.04, 1.8]))
        updated = sample(adapter(graph.results[finished.id]), .20, .22)
        self.assertGreater((updated-before).length, .005)
        self.assert_geometry(graph.results[shape.id], graph.results[finished.id])
        graph.edit(plate.id, parameters={**plate.parameters, 'origin': [17., -5., 8.]})
        moved = sample(adapter(graph.results[finished.id]), .20, .22)
        self.assertLess((moved-updated-cad.Vector(10., -2., -4.)).length, 2.e-8)
        self.assert_geometry(graph.results[shape.id], graph.results[finished.id])
        graph.edit(shape.id, suppressed=True)
        for feature in (previous, finished, trim):
            self.assertNotIn(feature.id, graph.results)
            self.assertIn(feature.id, graph.blocked)
        graph.edit(shape.id, suppressed=False)
        self.assertFalse(graph.blocked)
        self.assert_geometry(graph.results[shape.id], graph.results[finished.id])

    def test_refuses_substitute_surface_and_unsupported_fields(self):
        plate, shape, previous, finished, _ = fixture()
        graph = FeatureGraph([plate, shape, previous])
        for source in (None, graph.results[plate.id], graph.results[previous.id]):
            with self.assertRaisesRegex(ValueError, 'earlier editable Form Plane'):
                build_form_plane_output(source, {})
        with self.assertRaisesRegex(ValueError, 'extra settings'):
            build_form_plane_output(graph.results[shape.id], {'offset': .5})
        wrong_ref = Feature.create('Wrong source', FORM_PLANE_OUTPUT_KIND, {}, previous.id)
        with self.assertRaisesRegex(RebuildError, 'earlier editable Form Plane'):
            graph.inserting(len(graph.features), [wrong_ref])
        disguised = SurfaceBody(cad.Face.make_rect(10., 4.), FORM_PLANE_KIND)
        with self.assertRaisesRegex(ValueError, 'native spline face'):
            build_form_plane_output(disguised, {})
        self.assertNotIn(finished.id, graph.results)

    def test_archive_version_gates_ordinary_output_and_keeps_source_editable(self):
        plate, shape, previous, finished, trim = fixture()
        graph = FeatureGraph([plate, shape, previous, finished, trim])
        old_parameters = deepcopy(shape.parameters)
        with TemporaryDirectory() as work:
            snapshot, old = (Path(work) / name for name in ('Exact output.fcad', 'Wrong version.fcad'))
            save_snapshot(snapshot, None, [], [], feature_graph=graph)
            opened = load_snapshot(snapshot, include_feature_graph=True)[-1]
            self.assertEqual(opened.to_data(), graph.to_data())
            self.assert_geometry(opened.results[shape.id], opened.results[finished.id])
            self.assertEqual(opened.feature_step(shape.id).parameters, old_parameters)
            with ZipFile(snapshot) as reader, ZipFile(old, 'w') as writer:
                for name in reader.namelist():
                    data = reader.read(name)
                    if name == 'manifest.json':
                        manifest = json.loads(data)
                        self.assertEqual(manifest['version'], FORM_PLANE_OUTPUT_ARCHIVE)
                        manifest['version'] = 764
                        data = json.dumps(manifest)
                    writer.writestr(name, data)
            with self.assertRaisesRegex(ValueError, 'Form archive'):
                load_snapshot(old)

    def test_native_rectangular_trim_is_not_an_entire_authored_form_plane(self):
        plate, shape, previous, _, _ = fixture()
        graph = FeatureGraph([plate, shape, previous])
        original = graph.results[shape.id].face
        cropped = graph.results[previous.id].face
        self.assertTrue(cropped.is_valid)
        self.assertEqual(len(cropped.edges()), 4)
        self.assertEqual(cropped.geom_type, cad.GeomType.BSPLINE)
        self.assertLess(cropped.area, original.area)
        fake = SurfaceBody(cropped, FORM_PLANE_KIND)
        before = _brep(cropped)
        with self.assertRaisesRegex(ValueError, 'full native side|parameter boundaries'):
            build_form_plane_output(fake, {})
        self.assertEqual(_brep(cropped), before)

    def test_four_field_finished_surface_has_independent_copy_of_every_real_side_and_vertex(self):
        from UI.model.form_bridge_quilt import _chart_boundary_edges
        from UI.model.form_plane_local_lattice import extend_form_local_lattice
        from test_form_plane_local_lattice import moved_lattice

        support, _, _, _, _ = fixture()
        plane = Feature.create('Четыре поля', FORM_PLANE_KIND,
                               extend_form_local_lattice(moved_lattice(), 4, .81), support.id)
        output = Feature.create('Готовая форма', FORM_PLANE_OUTPUT_KIND, {}, plane.id)
        graph = FeatureGraph([support, plane, output])
        original, finished = (graph.results[feature.id].face for feature in (plane, output))
        first, second = _chart_boundary_edges(original), _chart_boundary_edges(finished)
        for key, edge in first.items():
            copy = second[key]
            self.assertFalse(edge.wrapped.IsPartner(copy.wrapped))
            self.assertEqual(BRep_Tool.Tolerance_s(edge.wrapped), BRep_Tool.Tolerance_s(copy.wrapped))
            self.assertEqual(edge.wrapped.Orientation(), copy.wrapped.Orientation())
            for station in (0., .13, .57, .81, 1.):
                self.assertLess((edge.position_at(station) - copy.position_at(station)).length, 2.e-8)
        for vertex in original.vertices():
            target, = (point for point in finished.vertices() if (point.center() - vertex.center()).length < 1.e-10)
            self.assertFalse(target.wrapped.IsPartner(vertex.wrapped))
            self.assertEqual(BRep_Tool.Tolerance_s(target.wrapped), BRep_Tool.Tolerance_s(vertex.wrapped))
