"""Split Face uses exact central conic closest images as internal spherical cuts."""
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

import build123d as cad
from PySide6 import QtWidgets

from UI.model.feature_graph import Feature, FeatureGraph, RebuildError
from UI.model.split_face import split_face
from UI.model.split_face_groups import SPLIT_FACE_GROUPS, group_options, review_split_face_groups
from UI.model.split_face_projected_edges import EXACT_SPLIT_PROJECTION
from UI.model.split_face_round_curves import (
    CENTRAL_CONIC_SPHERE_SPLIT, CENTRAL_CONIC_SPHERE_SPLIT_VERSION, CLOSEST_ROUND_CURVES_SPLIT,
)
from UI.model.snapshot import load_snapshot, save_snapshot
from test_round_face_modifications import _brep, _frozen
from test_zz_split_face_projected_edges import index_of, target_ref


def fixture(*, closed=True, sector=360., lower=-55., upper=55., tilt=25., offset=0., start=0., end=180.):
    sphere = cad.Solid.make_sphere(5., angle1=lower, angle2=upper, angle3=sector)
    stock = _frozen(sphere)
    alpha = math.radians(tilt)
    plane = Feature.create('Source plane through sphere center', 'datum_plane', {
        'origin': [0., 0., offset], 'normal': [0., -math.sin(alpha), math.cos(alpha)], 'x_dir': [1., 0., 0.],
    })
    entity = {'type': 'ellipse', 'center': 'c', 'radius_x': 8., 'radius_y': 3., 'is_closed': closed}
    if not closed:
        entity.update(start_angle=start, end_angle=end)
    tool = Feature.create('Elliptic tool', 'planar_sketch',
                          {'points': {'c': [1.1, 0.]}, 'entities': [entity]}, plane.id)
    return FeatureGraph([stock, plane, tool]), stock, tool


def recipe(graph, stock, tool):
    return {'faces': [target_ref(graph, stock, index_of(graph.latest_solid, cad.GeomType.SPHERE))],
            'tools': [{'kind': 'sketch', 'feature_id': tool.id}], 'split_projection': 'closest',
            EXACT_SPLIT_PROJECTION: True, CENTRAL_CONIC_SPHERE_SPLIT: True}


def apply_split(graph, stock, row):
    return split_face(graph.latest_solid, row['faces'], row['tools'], source_id=stock.id,
                      names=graph.body_names[stock.id], results=graph.results, **group_options(row))


class CentralConicSphereSplitTest(unittest.TestCase):
    def assert_patch_split(self, source, result, seams, length, tilt):
        self.assertTrue(result.is_valid)
        self.assertEqual(len(result.solids()), len(source.solids()))
        self.assertEqual(len(result.faces()), len(source.faces())+1)
        self.assertAlmostEqual(result.volume, source.volume, places=6)
        self.assertAlmostEqual(sum(edge.length for edge in seams), length, places=6)
        self.assertTrue(all(edge.geom_type == cad.GeomType.CIRCLE for edge in seams))
        normal = cad.Vector(0., -math.sin(math.radians(tilt)), math.cos(math.radians(tilt)))
        for edge in seams:
            self.assertAlmostEqual(edge.radius, 5.)
            for t in (0., .3, .7, 1.):
                point = edge.position_at(t)
                self.assertAlmostEqual(point.length, 5.)
                self.assertAlmostEqual(point.dot(normal), 0.)
        surface, = [face for face in source.faces() if face.geom_type == cad.GeomType.SPHERE]
        patches = [face for face in result.faces() if face.geom_type == cad.GeomType.SPHERE]
        self.assertEqual(len(patches), 2)
        self.assertAlmostEqual(sum(face.area for face in patches), surface.area, places=5)
        return patches

    def test_closed_eccentric_ellipse_creates_one_exact_great_circle_on_a_spherical_band(self):
        graph, stock, tool = fixture()
        source = graph.latest_solid
        before = _brep(source)
        result, seams = apply_split(graph, stock, recipe(graph, stock, tool))
        pieces = self.assert_patch_split(source, result, seams, 10.*math.pi, 25.)
        self.assertAlmostEqual(pieces[0].area, pieces[1].area, places=5)
        self.assertEqual(_brep(source), before)

    def test_open_elliptic_arc_joins_both_meridians_in_an_exact_half_ring(self):
        graph, stock, tool = fixture(closed=False, sector=180.)
        source = graph.latest_solid
        result, seams = apply_split(graph, stock, recipe(graph, stock, tool))
        self.assert_patch_split(source, result, seams, 5.*math.pi, 25.)
        seam, = seams
        self.assertFalse(seam.is_closed)
        self.assertEqual(sorted(round(seam.position_at(t).X, 7) for t in (0., 1.)), [-5., 5.])

    def test_refuses_clamped_or_noncentral_curves_and_conflicting_modes(self):
        cases = (({'upper': 12.}, 'crosses'), ({'offset': 1.}, 'sphere center'),
                 ({'closed': False, 'sector': 180., 'start': 20., 'end': 140.}, 'divide|internal'))
        for settings, reason in cases:
            with self.subTest(settings=settings):
                graph, stock, tool = fixture(**settings)
                source = graph.latest_solid
                before = _brep(source)
                row = recipe(graph, stock, tool)
                with self.assertRaisesRegex(ValueError, reason):
                    apply_split(graph, stock, row)
                with self.assertRaisesRegex(ValueError, 'without other projection options'):
                    apply_split(graph, stock, {**row, CLOSEST_ROUND_CURVES_SPLIT: True})
                self.assertEqual(_brep(source), before)

    def test_exact_recipe_reopens_and_rejects_an_older_archive(self):
        graph, stock, tool = fixture()
        row = recipe(graph, stock, tool)
        step = Feature.create('Central sphere cut', 'split_face', row, stock.id)
        built = graph.inserting(len(graph.features), [step])
        self.assertEqual(built.body_names[step.id], graph.body_names[stock.id])
        self.assertIn(step.id, built.with_suppression([tool.id], True).blocked)
        invalid = Feature.create('Conflicting sphere cut', 'split_face', {
            **row, CENTRAL_CONIC_SPHERE_SPLIT: False,
        }, stock.id)
        with self.assertRaisesRegex(RebuildError, 'Invalid stored'):
            graph.inserting(len(graph.features), [invalid])
        with TemporaryDirectory() as work:
            file = Path(work, 'Central conic sphere cut.fcad')
            save_snapshot(file, built.latest_solid, [], [], feature_graph=built)
            loaded = load_snapshot(file, include_feature_graph=True)[-1]
            self.assertEqual(loaded.to_data(), built.to_data())
            with ZipFile(file) as old:
                files = {name: old.read(name) for name in old.namelist()}
            manifest = json.loads(files['manifest.json'])
            self.assertEqual(manifest['version'], CENTRAL_CONIC_SPHERE_SPLIT_VERSION)
            files['manifest.json'] = json.dumps({**manifest, 'version': CENTRAL_CONIC_SPHERE_SPLIT_VERSION-1})
            with ZipFile(file, 'w') as archive:
                for name, value in files.items():
                    archive.writestr(name, value)
            with self.assertRaisesRegex(ValueError, 'central conic sphere Split Face archive'):
                load_snapshot(file, include_feature_graph=True)

    def test_group_settings_keep_each_spherical_tool_and_owner_independent(self):
        first = cad.Solid.make_sphere(5., angle1=-55., angle2=55.)
        second = cad.Solid.make_sphere(4., cad.Plane((20., 0., 0.)), angle1=-55., angle2=55.)
        stock = _frozen(first, second)
        features = [stock]
        for x in (0., 20.):
            plane = Feature.create('Central plane', 'datum_plane', {'origin': [x, 0., 0.]})
            source = Feature.create('Central ellipse', 'planar_sketch', {'points': {'o': [0., 0.]},
                                    'entities': [{'type': 'ellipse', 'center': 'o', 'radius_x': 7., 'radius_y': 4.}]},
                                    plane.id)
            features.extend((plane, source))
        graph = FeatureGraph(features)
        faces = [i for i, face in enumerate(graph.latest_solid.faces()) if face.geom_type == cad.GeomType.SPHERE]
        rows = [{'faces': [target_ref(graph, stock, i)], 'tools': [{'kind': 'sketch', 'feature_id': tool.id}],
                 'split_projection': 'closest', EXACT_SPLIT_PROJECTION: True, CENTRAL_CONIC_SPHERE_SPLIT: True}
                for i, tool in zip(faces, features[2::2], strict=True)]
        result, curves = review_split_face_groups(graph.latest_solid, stock.id, graph.body_names[stock.id],
                                                  rows, graph.results)
        self.assertEqual(len(result.faces()), len(graph.latest_solid.faces())+2)
        self.assertAlmostEqual(result.volume, graph.latest_solid.volume, places=6)
        self.assertEqual(sorted({round(curve.radius, 7) for curve in curves}), [4., 5.])
        step = Feature.create('Two spherical face cuts', 'split_face', {SPLIT_FACE_GROUPS: rows}, stock.id)
        built = graph.inserting(len(graph.features), [step])
        self.assertEqual(built.body_names[step.id], graph.body_names[stock.id])


class CentralConicSphereSplitViewportTest(unittest.TestCase):
    def test_native_round_cut_choice_previews_reopens_and_commits_one_step(self):
        import test_fusion_fillet_flow as flow_fixture
        from test_sketch_scene_constraints import dispose_viewport_test_widget

        fixture_test = flow_fixture.FusionModifyFlowTest()
        fixture_test.setUpClass()
        fixture_test.setUp()
        self.addCleanup(fixture_test.doCleanups)
        owner, manager = fixture_test.owner, fixture_test.owner.action_manager
        graph, stock, tool = fixture()
        manager.install_parametric_graph(graph, reset_history=True)
        shape = manager.current_part
        index = index_of(shape, cad.GeomType.SPHERE)
        owner.command_actions['split_face'].trigger()
        dialog = owner.active_operation_dialog
        self.addCleanup(dispose_viewport_test_widget, dialog)
        dialog.face_indices = {index}
        dialog.selected_tools = [{'kind': 'sketch', 'feature_id': tool.id}]
        dialog.tool_kind.setCurrentIndex(dialog.tool_kind.findData('sketch'))
        dialog.projection.setCurrentIndex(dialog.projection.findData('closest'))
        dialog.exact_projected.setChecked(True)
        dialog.round_spline_mode.setCurrentIndex(dialog.round_spline_mode.findData('central_conic'))
        dialog.pick_mode = None
        dialog.update_preview()
        self.assertTrue(dialog.form.isRowVisible(dialog.round_spline_mode))
        self.assertTrue(dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).isEnabled(), dialog.message.text())
        self.assertIs(manager.current_part, shape)
        self.assertTrue(dialog.feature_parameters(dialog.names)[CENTRAL_CONIC_SPHERE_SPLIT])
        dialog.accept()
        result = manager.parametric_graph.features[-1]
        self.assertTrue(result.parameters[CENTRAL_CONIC_SPHERE_SPLIT])
        owner.edit_split_face(result.id)
        reopened = owner.active_operation_dialog
        self.addCleanup(dispose_viewport_test_widget, reopened)
        self.assertEqual(reopened.round_spline_mode.currentData(), 'central_conic')
        self.assertTrue(reopened.buttons.button(QtWidgets.QDialogButtonBox.Ok).isEnabled(), reopened.message.text())
        reopened.reject()
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), graph.to_data())
