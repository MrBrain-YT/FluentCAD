"""Finite nearest-conic paths split only at verified interior spherical seams."""
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

import build123d as cad
from PySide6 import QtGui, QtWidgets

from UI.main.shell_language import ShellLanguage

from UI.model.feature_graph import Feature
from UI.model.sketch_conic_sphere_band import closest_conic_on_sphere_band
from UI.model.sketch_conic_sphere_sector import closest_conic_on_sphere_sector
from UI.model.split_face import splitting_sketch
from UI.model.split_face_round_curves import CENTRAL_CONIC_SPHERE_SPLIT
from UI.model.split_face_spherical_conic_trim import (
    TRIMMED_CONIC_SPHERE_SPLIT, TRIMMED_CONIC_SPHERE_SPLIT_VERSION, trimmed_spherical_conic_cutters,
)
from UI.model.snapshot import load_snapshot, save_snapshot
from test_round_face_modifications import _brep
from test_split_face_central_conic_sphere import apply_split, fixture, recipe
from test_sketch_conic_sphere_sector import face_of, source_arc, sphere_sector


def trim_recipe(graph, stock, tool):
    row = recipe(graph, stock, tool)
    del row[CENTRAL_CONIC_SPHERE_SPLIT]
    row[TRIMMED_CONIC_SPHERE_SPLIT] = True
    return row


class TrimmedSphericalConicSplitTest(unittest.TestCase):
    def assert_cut(self, before, after, seams, length):
        self.assertTrue(after.is_valid)
        self.assertEqual(len(after.solids()), len(before.solids()))
        self.assertEqual(len(after.faces()), len(before.faces())+1)
        self.assertAlmostEqual(after.volume, before.volume, places=6)
        self.assertAlmostEqual(sum(s.length for s in seams), length, places=6)
        self.assertTrue(all(s.geom_type == cad.GeomType.CIRCLE for s in seams))
        self.assertTrue(all(abs(s.radius-5.) <= 2.e-8 for s in seams))

    def test_exact_sector_partition_projects_beyond_both_meridians_but_cuts_only_inside(self):
        arc = source_arc()
        face = face_of(sphere_sector())
        path = closest_conic_on_sphere_sector(arc, face)
        retained, = trimmed_spherical_conic_cutters(arc, face)
        self.assertEqual(path.roles, ('start-middle', 'inside-middle', 'end-middle'))
        self.assertAlmostEqual(retained.length, path.edges[1].length)
        reverse, = trimmed_spherical_conic_cutters(arc.reversed(), face)
        for t in (0., .3, .7, 1.):
            self.assertLess((reverse.position_at(t)-retained.position_at(1.-t)).length, 2.e-7)
        pose = cad.Pos(4., -13., 7.) * cad.Rot(23., 11., -41.)
        transformed, = trimmed_spherical_conic_cutters(arc.moved(pose), face.moved(pose))
        self.assertLess((transformed.position_at(.32)-retained.moved(pose).position_at(.32)).length, 2.e-7)
        graph, stock, tool = fixture(closed=False, sector=84., lower=-90., upper=90., start=-38., end=147.)
        source = graph.latest_solid
        imprint = _brep(source)
        row = trim_recipe(graph, stock, tool)
        result, seams = apply_split(graph, stock, row)
        _, (tool_edge,) = splitting_sketch(graph.results[tool.id])
        actual, = trimmed_spherical_conic_cutters(tool_edge, face_of(source))
        self.assert_cut(source, result, seams, actual.length)
        self.assertEqual(_brep(source), imprint)

    def test_cut_from_a_meridian_to_the_actual_latitude_rim_does_not_duplicate_either(self):
        arc = source_arc(-38., 96., 55.)
        face = face_of(sphere_sector(125., -40., 15.))
        path = closest_conic_on_sphere_band(arc, face)
        retained, = trimmed_spherical_conic_cutters(arc, face)
        self.assertEqual(path.roles, ('start-middle', 'inside-middle', 'inside-top'))
        self.assertAlmostEqual(retained.length, path.edges[1].length)
        self.assertAlmostEqual(retained.position_at(0.).Y, 0.)
        self.assertAlmostEqual(retained.position_at(1.).Z, 5.*math.sin(math.radians(15.)))
        graph, stock, tool = fixture(closed=False, sector=125., lower=-40., upper=15.,
                                     tilt=55., start=-38., end=96.)
        row = trim_recipe(graph, stock, tool)
        result, seams = apply_split(graph, stock, row)
        _, (tool_edge,) = splitting_sketch(graph.results[tool.id])
        expected, = trimmed_spherical_conic_cutters(tool_edge, face_of(graph.latest_solid))
        self.assert_cut(graph.latest_solid, result, seams, expected.length)
        cut, = seams
        first, last = sorted((cut.position_at(0.), cut.position_at(1.)), key=lambda point: point.Y)
        self.assertAlmostEqual(first.Y, 0.)
        self.assertAlmostEqual(last.Z, 5.*math.sin(math.radians(15.)))

    def test_rejects_dangling_interior_endpoint_no_actual_cut_and_partial_longitude(self):
        band = face_of(sphere_sector(360., -22., 25.))
        with self.assertRaisesRegex(ValueError, 'start and finish'):
            trimmed_spherical_conic_cutters(source_arc(0., 80., 55.), band)
        with self.assertRaisesRegex(ValueError, 'internal cut'):
            trimmed_spherical_conic_cutters(source_arc(25., 70., 68.), face_of(sphere_sector(360., -10., 10.)))
        with self.assertRaisesRegex(ValueError, 'complete spherical latitude band'):
            trimmed_spherical_conic_cutters(source_arc(0., 360., 55.), face_of(sphere_sector(240., -22., 25.)))

    def test_complete_band_needs_two_real_crosscuts_not_its_periodic_seam(self):
        target = face_of(sphere_sector(360., -22., 25.))
        with self.assertRaisesRegex(ValueError, 'single cut'):
            trimmed_spherical_conic_cutters(source_arc(-110., 80., 55.), target)
        graph, stock, tool = fixture(closed=False, lower=-18., upper=9., tilt=55., start=75., end=404.)
        source = graph.latest_solid
        target = face_of(source)
        _, (arc,) = splitting_sketch(graph.results[tool.id])
        first, second = trimmed_spherical_conic_cutters(arc, target)
        for part in (first, second):
            stations = sorted(round(part.position_at(t).Z, 7) for t in (0., 1.))
            self.assertEqual(stations, [round(5.*math.sin(math.radians(v)), 7) for v in (-18., 9.)])
        result, seams = apply_split(graph, stock, trim_recipe(graph, stock, tool))
        self.assertAlmostEqual(result.volume, source.volume, places=6)
        self.assertAlmostEqual(sum(part.length for part in seams), first.length+second.length, places=6)
        self.assertEqual(len(result.solids()), 1)
        self.assertGreaterEqual(sum(face.geom_type == cad.GeomType.SPHERE for face in result.faces()), 2)

    def test_closed_ellipse_rejoins_an_interior_source_seam_without_leaving_a_dangling_cut(self):
        arc = source_arc(0., 360., 55.)
        face = face_of(sphere_sector(360., -22., 25.))
        projected = closest_conic_on_sphere_band(arc, face)
        self.assertEqual(projected.roles,
                         ('inside-middle', 'inside-top', 'inside-middle', 'inside-bottom', 'inside-middle'))
        first, wrapped = trimmed_spherical_conic_cutters(arc, face)
        self.assertAlmostEqual(first.length, projected.edges[2].length, places=7)
        self.assertAlmostEqual(wrapped.length, projected.edges[0].length+projected.edges[4].length, places=7)
        self.assertLess((wrapped.position_at(0.)-projected.edges[4].position_at(0.)).length, 2.e-7)
        self.assertLess((wrapped.position_at(1.)-projected.edges[0].position_at(1.)).length, 2.e-7)
        seam_point = projected.edges[0].position_at(0.)
        self.assertLess(wrapped.distance_to(cad.Vertex(*seam_point)), 2.e-7)
        self.assertGreater((wrapped.position_at(0.)-seam_point).length, .5)
        backward = trimmed_spherical_conic_cutters(arc.reversed(), face)
        for forward in (first, wrapped):
            other = min(backward, key=lambda edge: edge.distance_to(cad.Vertex(*forward.position_at(.5))))
            self.assertLess((forward.position_at(.3)-other.position_at(.7)).length, 2.e-7)
        pose = cad.Pos(-8., 4., 7.) * cad.Rot(23., -19., 41.)
        transformed = trimmed_spherical_conic_cutters(arc.moved(pose), face.moved(pose))
        for first_pos, transformed_pos in zip((first, wrapped), transformed, strict=True):
            self.assertLess((first_pos.moved(pose).position_at(.33)-transformed_pos.position_at(.33)).length, 2.e-7)

    def test_closed_source_with_seam_on_a_clamped_rim_keeps_both_crosscuts(self):
        face = face_of(sphere_sector(360., -22., 25.))
        arc = source_arc(65., 425., 55.)
        projected = closest_conic_on_sphere_band(arc, face)
        self.assertEqual(projected.roles[0], 'inside-top')
        self.assertEqual(projected.roles[-1], 'inside-top')
        cuts = trimmed_spherical_conic_cutters(arc, face)
        self.assertEqual(len(cuts), 2)
        same_geometry = trimmed_spherical_conic_cutters(source_arc(0., 360., 55.), face)
        for cut in cuts:
            counterpart = min(same_geometry, key=lambda edge: edge.distance_to(cad.Vertex(*cut.position_at(.5))))
            self.assertAlmostEqual(cut.length, counterpart.length, places=7)
            for t in (0., .3, .7, 1.):
                self.assertLess((cut.position_at(t)-counterpart.position_at(t)).length, 2.e-7)
        for cut in cuts:
            z = sorted((cut.position_at(0.).Z, cut.position_at(1.).Z))
            for actual, angle in zip(z, (-22., 25.), strict=True):
                self.assertAlmostEqual(actual, 5.*math.sin(math.radians(angle)), places=7)
        clamped = source_arc(0., 360., 15.)
        face_above = face_of(sphere_sector(360., 32., 65.))
        with self.assertRaisesRegex(ValueError, 'internal cut'):
            trimmed_spherical_conic_cutters(clamped, face_above)

    def test_brep_cut_of_closed_source_survives_archive_and_conserves_area(self):
        graph, stock, tool = fixture(closed=True, lower=-22., upper=25., tilt=55.)
        row = trim_recipe(graph, stock, tool)
        source = graph.latest_solid
        _, (arc,) = splitting_sketch(graph.results[tool.id])
        parts = trimmed_spherical_conic_cutters(arc, face_of(source))
        after, seams = apply_split(graph, stock, row)
        self.assertEqual(len(parts), 2)
        self.assertAlmostEqual(sum(c.length for c in seams), sum(c.length for c in parts), places=6)
        self.assertAlmostEqual(after.volume, source.volume, places=6)
        actual_faces = [face for face in after.faces() if face.geom_type == cad.GeomType.SPHERE]
        self.assertGreaterEqual(len(actual_faces), 2)
        self.assertAlmostEqual(sum(f.area for f in actual_faces), face_of(source).area, places=5)
        step = Feature.create('Closed clipped cut', 'split_face', row, stock.id)
        built = graph.inserting(len(graph.features), [step])
        with TemporaryDirectory() as work:
            snapshot = Path(work, 'Closed conic clipped to sphere band.fcad')
            save_snapshot(snapshot, built.latest_solid, [], [], feature_graph=built)
            loaded = load_snapshot(snapshot, include_feature_graph=True)[-1]
            self.assertEqual(loaded.to_data(), built.to_data())
            self.assertEqual(loaded.body_names[step.id], graph.body_names[stock.id])
            self.assertAlmostEqual(loaded.latest_solid.volume, after.volume, places=7)

    def test_explicit_mode_archives_without_replacing_the_unclamped_recipe(self):
        graph, stock, tool = fixture(closed=False, sector=84., lower=-90., upper=90., start=-38., end=147.)
        row = trim_recipe(graph, stock, tool)
        with self.assertRaisesRegex(ValueError, 'crosses'):
            apply_split(graph, stock, recipe(graph, stock, tool))
        with self.assertRaisesRegex(ValueError, 'without other projection options'):
            apply_split(graph, stock, {**row, CENTRAL_CONIC_SPHERE_SPLIT: True})
        picked = Feature.create('Trimmed spherical conic cut', 'split_face', row, stock.id)
        built = graph.inserting(len(graph.features), [picked])
        self.assertEqual(built.body_names[picked.id], graph.body_names[stock.id])
        with TemporaryDirectory() as work:
            file = Path(work, 'Clipped exact spherical cut.fcad')
            save_snapshot(file, built.latest_solid, [], [], feature_graph=built)
            self.assertEqual(load_snapshot(file, include_feature_graph=True)[-1].to_data(), built.to_data())
            with ZipFile(file) as old:
                entries = {name: old.read(name) for name in old.namelist()}
            manifest = json.loads(entries['manifest.json'])
            self.assertEqual(manifest['version'], TRIMMED_CONIC_SPHERE_SPLIT_VERSION)
            entries['manifest.json'] = json.dumps({**manifest, 'version': TRIMMED_CONIC_SPHERE_SPLIT_VERSION-1})
            with ZipFile(file, 'w') as archive:
                for name, value in entries.items():
                    archive.writestr(name, value)
            with self.assertRaisesRegex(ValueError, 'trimmed conic sphere Split Face archive'):
                load_snapshot(file, include_feature_graph=True)


class TrimmedSphericalConicViewportTest(unittest.TestCase):
    def test_dialog_can_apply_and_reopen_open_clipped_conic_choice(self):
        self._round_trip_dialog(closed=False)

    def test_dialog_can_apply_and_reopen_closed_clipped_conic_choice(self):
        self._round_trip_dialog(closed=True)

    def _round_trip_dialog(self, *, closed):
        import test_fusion_fillet_flow as flow_fixture
        from test_sketch_scene_constraints import dispose_viewport_test_widget
        from test_zz_split_face_projected_edges import index_of

        fixture_test = flow_fixture.FusionModifyFlowTest()
        fixture_test.setUpClass()
        fixture_test.setUp()
        self.addCleanup(fixture_test.doCleanups)
        owner, manager = fixture_test.owner, fixture_test.owner.action_manager
        owner.shell_language = ShellLanguage(owner)
        owner.shell_language.locale = 'Russian'
        palette = owner.window.palette()
        palette.setColor(QtGui.QPalette.Window, QtGui.QColor('#22262d'))
        palette.setColor(QtGui.QPalette.WindowText, QtGui.QColor('#e8edf2'))
        owner.window.setPalette(palette)
        settings = ({'lower': -22., 'upper': 25., 'tilt': 55.} if closed else
                    {'sector': 84., 'lower': -90., 'upper': 90., 'start': -38., 'end': 147.})
        graph, _, tool = fixture(closed=closed, **settings)
        manager.install_parametric_graph(graph, reset_history=True)
        source = manager.current_part
        owner.command_actions['split_face'].trigger()
        dialog = owner.active_operation_dialog
        self.addCleanup(dispose_viewport_test_widget, dialog)
        dialog.pick_mode = None
        dialog.update_preview()
        self.assertIn('Выберите одну или несколько граней', dialog.message.text())
        self.assertIn('Кривые должны целиком лежать', dialog.exact_projected.toolTip())
        self.assertEqual(dialog.projection.itemText(dialog.projection.findData('sketch_normal')), 'По нормали к эскизу')
        dialog.face_indices = {index_of(source, cad.GeomType.SPHERE)}
        dialog.update_preview()
        self.assertIn('разделяющий объект в 3D-виде', dialog.message.text())
        dialog.selected_tools = [{'kind': 'sketch', 'feature_id': tool.id}]
        dialog.tool_kind.setCurrentIndex(dialog.tool_kind.findData('sketch'))
        dialog.projection.setCurrentIndex(dialog.projection.findData('closest'))
        dialog.exact_projected.setChecked(True)
        dialog.round_spline_mode.setCurrentIndex(dialog.round_spline_mode.findData('trimmed_conic'))
        dialog.pick_mode = None
        dialog.update_preview()
        self.assertTrue(dialog.form.isRowVisible(dialog.round_spline_mode))
        self.assertTrue(dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).isEnabled(), dialog.message.text())
        self.assertIs(manager.current_part, source)
        self.assertIn('Проверьте внутренние дуги', dialog.message.text())
        self.assertIn('не считаются разрезами', dialog.exact_projected.toolTip())
        region = dialog.patch_summary.topLevelItem(0)
        self.assertGreaterEqual(region.childCount(), 2)
        actors = []
        for i in range(2):
            self.assertIn('Область', region.child(i).text(0))
            dialog.patch_summary.setCurrentItem(region.child(i))
            self.assertIsNotNone(dialog.patch_actor)
            actors.append(dialog.patch_actor)
        self.assertIsNot(actors[0], actors[1])
        self.assertEqual(manager.parametric_graph.to_data(), graph.to_data())
        self.assertTrue(dialog.feature_parameters(dialog.names)[TRIMMED_CONIC_SPHERE_SPLIT])
        dialog.accept()
        result = manager.parametric_graph.features[-1]
        self.assertTrue(result.parameters[TRIMMED_CONIC_SPHERE_SPLIT])
        owner.edit_split_face(result.id)
        reopened = owner.active_operation_dialog
        self.addCleanup(dispose_viewport_test_widget, reopened)
        self.assertEqual(reopened.round_spline_mode.currentData(), 'trimmed_conic')
        self.assertTrue(reopened.buttons.button(QtWidgets.QDialogButtonBox.Ok).isEnabled(), reopened.message.text())
        reopened.reject()
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), graph.to_data())
