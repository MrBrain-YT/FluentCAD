"""Reviewed native surface tools cannot hide a missing or duplicate section."""
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

import build123d as cad
from PySide6 import QtWidgets

from UI.model.feature_graph import Feature, FeatureGraph, RebuildError
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.split_face import split_face
from UI.model.split_face_complete_surface import COMPLETE_SURFACE_SPLIT, COMPLETE_SURFACE_SPLIT_VERSION
from UI.model.split_face_groups import SPLIT_FACE_GROUPS, group_options
from UI.model.surface_body import SurfaceBody
from test_round_face_modifications import _brep, _frozen
from test_zz_split_face_projected_edges import target_ref
from test_zz_split_face_tool_review import adjustment, plane, select_face, target_body, top_regions


def _top(shape):
    return select_face(shape, (0., 0., 1.))


def _surface(name):
    return {'kind': 'surface', 'feature_id': name}


def _sheet_at_x(x, *, width=24., height=4.):
    return SurfaceBody(cad.Face.make_rect(
        width, height, cad.Plane(origin=(x, 0., 12.), x_dir=(0., 1., 0.), z_dir=(1., 0., 0.))))


def _datum_graph():
    stock = _frozen(target_body())
    x_plane = Feature.create('Datum across X', 'datum_plane', {'normal': [1., 0., 0.], 'x_dir': [0., 1., 0.]})
    y_plane = Feature.create('Datum across Y', 'datum_plane', {'normal': [0., 1., 0.], 'x_dir': [1., 0., 0.]})
    return FeatureGraph([stock, x_plane, y_plane]), stock, x_plane, y_plane


def _pin(graph, stock, i, *datum):
    return {'faces': [target_ref(graph, stock, i)],
            'tools': [{'kind': 'plane', 'feature_id': feature.id} for feature in datum],
            COMPLETE_SURFACE_SPLIT: True}


class CompleteSurfaceModelTest(unittest.TestCase):
    def test_two_crossing_real_sections_are_covered_through_their_shared_new_vertex(self):
        shape = cad.Part([target_body()])
        first = _sheet_at_x(0.)
        second = SurfaceBody(cad.Face.make_rect(
            26., 4., cad.Plane(origin=(0., 0., 12.), x_dir=(1., 0., 0.), z_dir=(0., 1., 0.))))
        result, seams = split_face(shape, _top(shape), [_surface('x'), _surface('y')],
                                   results={'x': first, 'y': second}, complete_surface_sections=True)
        self.assertTrue(result.is_valid)
        self.assertEqual(len(result.solids()), 1)
        self.assertEqual(len(top_regions(result)), 4)
        self.assertEqual(len(seams), 4)
        self.assertAlmostEqual(sum(edge.length for edge in seams), 36.)
        self.assertAlmostEqual(result.volume, shape.volume, places=7)
        crossing = [point for edge in seams for point in (edge.position_at(0.), edge.position_at(1.))
                    if (point-cad.Vector(0., 0., 12.)).length < 1.e-7]
        self.assertEqual(len(crossing), 4)

    def test_tangent_coincident_or_dangling_tool_cannot_hide_behind_a_successful_tool(self):
        shape = cad.Part([target_body()])
        original = _brep(shape)
        sphere = cad.Solid.make_sphere(2., cad.Plane((3., 1., 14.)))
        tangent = SurfaceBody(next(face for face in sphere.faces() if face.geom_type == cad.GeomType.SPHERE))
        primary = _sheet_at_x(0.)
        options = {'primary': primary, 'tangent': tangent, 'dangling': _sheet_at_x(4., width=2.),
                   'duplicate': _sheet_at_x(0., width=30.), 'perimeter': _sheet_at_x(10.)}
        for name, message in (('tangent', 'non-tangent'), ('dangling', 'complete surface section'),
                              ('duplicate', 'overlap'), ('perimeter', 'original boundary')):
            with self.subTest(name=name):
                tools = [_surface('primary'), _surface(name)]
                with self.assertRaisesRegex(ValueError, message):
                    split_face(shape, _top(shape), tools, results=options, complete_surface_sections=True)
                self.assertEqual(_brep(shape), original)
        legacy_cut, legacy_seams = split_face(shape, _top(shape), [_surface('primary'), _surface('duplicate')],
                                              results=options)
        self.assertEqual(len(top_regions(legacy_cut)), 2)
        self.assertAlmostEqual(sum(edge.length for edge in legacy_seams), 16.)
        with self.assertRaisesRegex(ValueError, 'closed solid'):
            split_face(shape, _top(shape), [_surface('primary'), _surface('tangent')], results=options)


    def test_native_cylindrical_sheet_produces_a_complete_circular_cut(self):
        stock = cad.Part([target_body()])
        cutter = cad.Solid.make_cylinder(2.5, 6., cad.Plane((4., 1., 9.)))
        wall, = [face for face in cutter.faces() if face.geom_type == cad.GeomType.CYLINDER]
        divided, seams = split_face(stock, _top(stock), [_surface('tube')],
                                    results={'tube': SurfaceBody(wall)}, complete_surface_sections=True)
        self.assertEqual(len(top_regions(divided)), 2)
        self.assertAlmostEqual(divided.volume, stock.volume, places=7)
        self.assertAlmostEqual(sum(edge.length for edge in seams), 5.*math.pi, places=6)
        self.assertTrue(all(edge.geom_type == cad.GeomType.CIRCLE for edge in seams))
        self.assertAlmostEqual(min(face.area for face in top_regions(divided)), 6.25*math.pi, places=6)

    def test_all_native_groups_reopen_and_legacy_archive_cannot_silently_drop_proof(self):
        graph, stock, x_plane, y_plane = _datum_graph()
        source = graph.latest_solid
        top = _top(source)['index']
        bottom = select_face(source, (0., 0., -1.))['index']
        rows = [_pin(graph, stock, top, x_plane, y_plane), _pin(graph, stock, bottom, x_plane)]
        op = Feature.create('Each surface must make a native cut', 'split_face',
                            {SPLIT_FACE_GROUPS: rows}, stock.id)
        built = graph.inserting(len(graph.features), [op])
        self.assertEqual(built.body_names[op.id], graph.body_names[stock.id])
        self.assertEqual(len(built.latest_solid.faces()), len(source.faces())+4)
        self.assertAlmostEqual(built.latest_solid.volume, source.volume, places=7)
        suppressed = built.with_suppression([x_plane.id], True)
        self.assertIn(op.id, suppressed.blocked)
        self.assertIs(suppressed.latest_solid, suppressed.results[stock.id])
        invalid = Feature.create('False strict flag', 'split_face',
                                 {**rows[0], COMPLETE_SURFACE_SPLIT: False}, stock.id)
        with self.assertRaisesRegex(RebuildError, 'Invalid stored'):
            graph.inserting(len(graph.features), [invalid])
        with TemporaryDirectory() as work:
            snapshot = Path(work, 'All finite surface cuts.fcad')
            save_snapshot(snapshot, built.latest_solid, [], [], feature_graph=built)
            self.assertEqual(load_snapshot(snapshot, include_feature_graph=True)[-1].to_data(), built.to_data())
            with ZipFile(snapshot) as old:
                saved = {name: old.read(name) for name in old.namelist()}
            manifest = json.loads(saved['manifest.json'])
            self.assertEqual(manifest['version'], COMPLETE_SURFACE_SPLIT_VERSION)
            saved['manifest.json'] = json.dumps({**manifest, 'version': COMPLETE_SURFACE_SPLIT_VERSION-1})
            with ZipFile(snapshot, 'w') as archive:
                for name, value in saved.items():
                    archive.writestr(name, value)
            with self.assertRaisesRegex(ValueError, 'complete surface Split Face archive'):
                load_snapshot(snapshot, include_feature_graph=True)


class CompleteSurfaceViewportTest(unittest.TestCase):
    def test_russian_panel_reviews_both_sections_and_undoes_one_operation(self):
        from UI.main.shell_language import ShellLanguage
        import test_fusion_fillet_flow as flow_fixture
        from test_sketch_scene_constraints import dispose_viewport_test_widget

        fixture = flow_fixture.FusionModifyFlowTest()
        fixture.setUpClass()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        owner, manager = fixture.owner, fixture.owner.action_manager
        owner.shell_language = ShellLanguage(owner)
        owner.shell_language.locale = 'Russian'
        graph, stock, x_plane, y_plane = _datum_graph()
        manager.install_parametric_graph(graph, reset_history=True)
        source = manager.current_part
        owner.command_actions['split_face'].trigger()
        dialog = owner.active_operation_dialog
        self.addCleanup(dispose_viewport_test_widget, dialog)
        dialog.face_indices = {_top(source)['index']}
        dialog.tool_kind.setCurrentIndex(dialog.tool_kind.findData('plane'))
        dialog.selected_tools = [{'kind': 'plane', 'feature_id': item.id} for item in (x_plane, y_plane)]
        dialog.complete_sections.setChecked(True)
        dialog.pick_mode = None
        dialog.update_preview()
        self.assertTrue(dialog.form.isRowVisible(dialog.complete_sections))
        self.assertIn('разрез от каждой поверхности', dialog.complete_sections.text())
        self.assertTrue(dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).isEnabled(), dialog.message.text())
        self.assertIn('разрезы от всех поверхностей', dialog.message.text())
        self.assertTrue(dialog.feature_parameters(dialog.names)[COMPLETE_SURFACE_SPLIT])
        parent = dialog.patch_summary.topLevelItem(0)
        self.assertEqual(parent.childCount(), 4)
        self.assertIs(manager.current_part, source)
        dialog.accept()
        step = manager.parametric_graph.features[-1]
        owner.edit_split_face(step.id)
        reopened = owner.active_operation_dialog
        self.addCleanup(dispose_viewport_test_widget, reopened)
        self.assertTrue(reopened.complete_sections.isChecked())
        self.assertTrue(reopened.buttons.button(QtWidgets.QDialogButtonBox.Ok).isEnabled(), reopened.message.text())
        reopened.reject()
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), graph.to_data())
