"""Directed planar Split Face preserves circles and ellipses as native conics."""
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Curve
from PySide6 import QtWidgets

from UI.model.feature_graph import Feature, FeatureGraph, RebuildError
from UI.model.sketch_surface_intersections import project_curve_to_plane
from UI.model.split_face import split_face
from UI.model.split_face_groups import SPLIT_FACE_GROUPS, group_options, review_split_face_groups
from UI.model.split_face_projected_edges import (
    CLIP_PLANAR_SPLIT, EXACT_SPLIT_PROJECTION, PLANAR_NATIVE_CONIC_SPLIT, PLANAR_NATIVE_CONIC_SPLIT_VERSION,
)
from UI.model.snapshot import load_snapshot, save_snapshot
from test_round_face_modifications import _brep, _frozen
from test_zz_split_face_projected_edges import target_ref


def fixture(*, circle=True, clip=False, both=False):
    first = cad.Solid.make_box(24., 20., 6., cad.Plane((-12., -10., -6.)))
    bodies = [first]
    if both:
        bodies.append(cad.Solid.make_box(24., 20., 6., cad.Plane((28., -10., -6.))))
    stock = _frozen(*bodies)
    angle = math.radians(45. if circle else 60.)
    features, tools = [stock], []
    for station in ((0., 40.) if both else (0.,)):
        if circle:
            normal, xdir = (0., -math.sin(angle), math.cos(angle)), (1., 0., 0.)
            entity = {'type': 'circle', 'center': 'o', 'radius': 4.}
        else:
            normal, xdir = (math.sin(angle), 0., math.cos(angle)), (math.cos(angle), 0., -math.sin(angle))
            entity = {'type': 'ellipse', 'center': 'o', 'radius_x': 6., 'radius_y': 3., 'is_closed': not clip}
            if clip:
                entity.update(radius_y=4., start_angle=50., end_angle=310.)
        begin = [station+12. if clip else station, 0., 9.]
        plane = Feature.create('Tilted source plane', 'datum_plane', {'origin': begin, 'normal': list(normal), 'x_dir': list(xdir)})
        tool = Feature.create('Native conic tool', 'planar_sketch',
                              {'points': {'o': [0., 0.]}, 'entities': [entity]}, plane.id)
        tools.append(tool)
        features.extend((plane, tool))
    return FeatureGraph(features), stock, tools


def top_indices(shape):
    return [i for i, face in enumerate(shape.faces()) if face.normal_at().Z > 1.-1.e-9]


def parameters(graph, stock, tool, index=None, *, clip=False):
    if index is None:
        index, = top_indices(graph.latest_solid)
    row = {'faces': [target_ref(graph, stock, index)], 'tools': [{'kind': 'sketch', 'feature_id': tool.id}],
           'split_projection': 'vector', 'split_axis': {'kind': 'world', 'axis': 'Z'},
           EXACT_SPLIT_PROJECTION: True, 'split_reverse_vector': True, PLANAR_NATIVE_CONIC_SPLIT: True}
    if clip:
        row[CLIP_PLANAR_SPLIT] = True
    return row


def apply_cut(graph, stock, row):
    return split_face(graph.latest_solid, row['faces'], row['tools'], source_id=stock.id,
                      names=graph.body_names[stock.id], results=graph.results, **group_options(row))


class NativePlanarConicSplitTest(unittest.TestCase):
    def assert_solid_cut(self, before, after):
        self.assertTrue(after.is_valid)
        self.assertEqual(len(after.solids()), len(before.solids()))
        self.assertEqual(len(after.faces()), len(before.faces())+1)
        self.assertAlmostEqual(after.volume, before.volume, places=7)
        self.assertAlmostEqual(sum(f.area for f in after.faces() if f.normal_at().Z > .9999), 480., places=6)

    def test_tilted_circle_becomes_an_exact_ellipse_but_legacy_recipe_keeps_rational_edge(self):
        graph, stock, (tool,) = fixture()
        source = graph.latest_solid
        before = _brep(source)
        row = parameters(graph, stock, tool)
        cut, (seam,) = apply_cut(graph, stock, row)
        self.assert_solid_cut(source, cut)
        self.assertTrue(seam.is_closed)
        self.assertEqual(seam.geom_type, cad.GeomType.ELLIPSE)
        native = BRepAdaptor_Curve(seam.wrapped).Ellipse()
        self.assertAlmostEqual(native.MajorRadius(), 4.)
        self.assertAlmostEqual(native.MinorRadius(), 4./math.sqrt(2.))
        for t in (0., .3, .7, 1.):
            self.assertAlmostEqual(seam.position_at(t).Z, 0.)
        legacy_row = {key: value for key, value in row.items() if key != PLANAR_NATIVE_CONIC_SPLIT}
        legacy, (old_edge,) = apply_cut(graph, stock, legacy_row)
        self.assertEqual(old_edge.geom_type, cad.GeomType.BSPLINE)
        self.assertAlmostEqual(legacy.volume, cut.volume, places=7)
        self.assertEqual(_brep(source), before)

    def test_rotated_ellipse_with_equal_projected_axes_becomes_native_circle(self):
        graph, stock, (tool,) = fixture(circle=False)
        cut, (seam,) = apply_cut(graph, stock, parameters(graph, stock, tool))
        self.assert_solid_cut(graph.latest_solid, cut)
        self.assertTrue(seam.is_closed)
        self.assertEqual(seam.geom_type, cad.GeomType.CIRCLE)
        self.assertAlmostEqual(seam.radius, 3.)
        self.assertAlmostEqual(seam.length, 6.*math.pi)

    def test_trimmed_elliptic_arc_can_cut_to_an_original_planar_edge(self):
        graph, stock, (tool,) = fixture(circle=False, clip=True)
        row = parameters(graph, stock, tool, clip=True)
        result, (seam,) = apply_cut(graph, stock, row)
        self.assert_solid_cut(graph.latest_solid, result)
        self.assertEqual(seam.geom_type, cad.GeomType.ELLIPSE)
        self.assertFalse(seam.is_closed)
        self.assertAlmostEqual(BRepAdaptor_Curve(seam.wrapped).Ellipse().MajorRadius(), 4.)
        self.assertEqual(sorted(round(seam.position_at(t).Y, 8) for t in (0., 1.)), [-4., 4.])
        for t in (0., 1.):
            self.assertAlmostEqual(seam.position_at(t).X, 12.)
        with self.assertRaisesRegex(ValueError, 'inside|within|entire|trim|leave'):
            apply_cut(graph, stock, {key: value for key, value in row.items() if key != CLIP_PLANAR_SPLIT})

    def test_reversed_tilted_circle_arc_preserves_directed_trim_on_skew_ray(self):
        target = cad.Face.make_rect(30., 24.)
        plane = cad.Plane((0., 0., 5.), x_dir=(1., 0., 0.),
                          z_dir=(0., -.5, math.sqrt(3.)/2.))
        edge = cad.Edge.make_circle(3., plane=plane, start_angle=28., end_angle=238.)
        ray = (.2, -.1, -1.)
        forward = project_curve_to_plane(edge, tuple(plane.z_dir), target, ray, forward=True, analytic_conic=True)
        reverse = project_curve_to_plane(edge.reversed(), tuple(plane.z_dir), target, ray,
                                         forward=True, analytic_conic=True)
        self.assertEqual(forward.geom_type, cad.GeomType.ELLIPSE)
        self.assertFalse(forward.is_closed)
        self.assertAlmostEqual(forward.length, reverse.length, places=7)
        # Normalized arc-length inversion is separately numerical in OCC.
        # Compare the native loci and the two oriented tangent witnesses.
        for t in (.2, .75):
            self.assertLess(reverse.distance_to(cad.Vertex(*forward.position_at(t))), 2.e-7)
        for end in (0., 1.):
            self.assertLess((forward.position_at(end)-reverse.position_at(1.-end)).length, 2.e-7)
            self.assertLess((forward.tangent_at(end)+reverse.tangent_at(1.-end)).length, 2.e-7)
            original = edge.position_at(end)
            expected = original + cad.Vector(ray)*original.Z
            self.assertLess((forward.position_at(end)-expected).length, 2.e-7)

    def test_invalid_rays_close_without_mutating_the_reviewed_solid(self):
        graph, stock, (tool,) = fixture()
        shape = graph.latest_solid
        before = _brep(shape)
        row = parameters(graph, stock, tool)
        with self.assertRaisesRegex(ValueError, 'behind'):
            apply_cut(graph, stock, {key: value for key, value in row.items() if key != 'split_reverse_vector'})
        planar = shape.faces()[top_indices(shape)[0]]
        vertical = cad.Plane((0., 0., 6.), x_dir=(0., 0., 1.), z_dir=(1., 0., 0.))
        arc = cad.Edge.make_circle(3., plane=vertical)
        with self.assertRaisesRegex(ValueError, 'collapses the source plane'):
            project_curve_to_plane(arc, tuple(vertical.z_dir), planar, (0., 0., -1.), forward=True, analytic_conic=True)
        with self.assertRaisesRegex(ValueError, 'parallel'):
            project_curve_to_plane(arc, tuple(vertical.z_dir), planar, (1., 0., 0.), forward=True, analytic_conic=True)
        self.assertEqual(_brep(shape), before)

    def test_two_independent_cuts_and_exact_archive_replay_keep_owners(self):
        graph, stock, tools = fixture(both=True)
        source = graph.latest_solid
        rows = [parameters(graph, stock, source_tool, index)
                for source_tool, index in zip(tools, top_indices(source), strict=True)]
        cut, seams = review_split_face_groups(source, stock.id, graph.body_names[stock.id], rows, graph.results)
        self.assertEqual(len(cut.faces()), len(source.faces())+2)
        self.assertEqual(len(cut.solids()), 2)
        self.assertAlmostEqual(cut.volume, source.volume, places=7)
        self.assertEqual([edge.geom_type for edge in seams], [cad.GeomType.ELLIPSE]*2)
        op = Feature.create('Both directed analytic conic cuts', 'split_face', {SPLIT_FACE_GROUPS: rows}, stock.id)
        built = graph.inserting(len(graph.features), [op])
        self.assertEqual(built.body_names[op.id], graph.body_names[stock.id])
        invalid = Feature.create('Malformed conic mode', 'split_face', {**rows[0], PLANAR_NATIVE_CONIC_SPLIT: False}, stock.id)
        with self.assertRaisesRegex(RebuildError, 'Invalid stored'):
            graph.inserting(len(graph.features), [invalid])
        with TemporaryDirectory() as work:
            snapshot = Path(work, 'Planar analytic conic cuts.fcad')
            save_snapshot(snapshot, built.latest_solid, [], [], feature_graph=built)
            opened = load_snapshot(snapshot, include_feature_graph=True)[-1]
            self.assertEqual(opened.to_data(), built.to_data())
            with ZipFile(snapshot) as old:
                saved = {name: old.read(name) for name in old.namelist()}
            manifest = json.loads(saved['manifest.json'])
            self.assertEqual(manifest['version'], PLANAR_NATIVE_CONIC_SPLIT_VERSION)
            saved['manifest.json'] = json.dumps({**manifest, 'version': PLANAR_NATIVE_CONIC_SPLIT_VERSION-1})
            with ZipFile(snapshot, 'w') as archive:
                for name, value in saved.items():
                    archive.writestr(name, value)
            with self.assertRaisesRegex(ValueError, 'native planar conic Split Face archive'):
                load_snapshot(snapshot, include_feature_graph=True)


class NativePlanarConicViewportTest(unittest.TestCase):
    def test_native_choice_follows_vector_mode_and_reopens_under_viewcube(self):
        import test_fusion_fillet_flow as flow_fixture
        from test_sketch_scene_constraints import dispose_viewport_test_widget
        from UI.main.shell_language import ShellLanguage

        scene = flow_fixture.FusionModifyFlowTest()
        scene.setUpClass()
        scene.setUp()
        self.addCleanup(scene.doCleanups)
        owner, manager = scene.owner, scene.owner.action_manager
        owner.shell_language = ShellLanguage(owner)
        owner.shell_language.locale = 'Russian'
        graph, _, (tool,) = fixture()
        manager.install_parametric_graph(graph, reset_history=True)
        source = manager.current_part
        owner.command_actions['split_face'].trigger()
        dialog = owner.active_operation_dialog
        self.addCleanup(dispose_viewport_test_widget, dialog)
        self.assertTrue(dialog.property('anchorUnderCube'))
        self.assertFalse(dialog.form.isRowVisible(dialog.planar_conics))
        dialog.face_indices = set(top_indices(source))
        dialog.selected_tools = [{'kind': 'sketch', 'feature_id': tool.id}]
        dialog.tool_kind.setCurrentIndex(dialog.tool_kind.findData('sketch'))
        dialog.projection.setCurrentIndex(dialog.projection.findData('vector'))
        dialog.vector.setCurrentIndex(dialog.vector.findData({'kind': 'world', 'axis': 'Z'}))
        dialog.exact_projected.setChecked(True)
        dialog.reverse_vector.setChecked(True)
        dialog.planar_conics.setChecked(True)
        dialog.pick_mode = None
        dialog.update_preview()
        self.assertTrue(dialog.form.isRowVisible(dialog.planar_conics))
        self.assertIn('эллипсы', dialog.planar_conics.text())
        self.assertTrue(dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).isEnabled(), dialog.message.text())
        self.assertIs(manager.current_part, source)
        dialog.accept()
        result = manager.parametric_graph.features[-1]
        self.assertTrue(result.parameters[PLANAR_NATIVE_CONIC_SPLIT])
        owner.edit_split_face(result.id)
        reopened = owner.active_operation_dialog
        self.addCleanup(dispose_viewport_test_widget, reopened)
        self.assertTrue(reopened.planar_conics.isChecked())
        self.assertTrue(reopened.buttons.button(QtWidgets.QDialogButtonBox.Ok).isEnabled(), reopened.message.text())
        reopened.reject()
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), graph.to_data())
