"""Straight bend-end reliefs share exact folded, developed and DXF geometry."""
from dataclasses import replace
import math
from pathlib import Path
import tempfile
import unittest

import build123d as cad
import ezdxf
from PySide6 import QtCore, QtWidgets
from OCP.BRepAdaptor import BRepAdaptor_Surface

from UI.model.sheet_bend_relief import RELIEF_DEPTH, RELIEF_WIDTH
from UI.model.sheet_edge_flange import EDGE_FLANGE_KIND, edge_flange_parameters
from UI.model.sheet_flat_pattern import SHEET_FLAT_PATTERN_KIND, export_flat_pattern_dxf, flat_pattern_input
from UI.model.sheet_unfold import (
    REFOLD_KIND, UNFOLD_HOLE_KIND, UNFOLD_KIND, sheet_source_frame,
)
from UI.model.feature_graph import Feature
from UI.model.snapshot import load_snapshot, save_snapshot
from test_capture_image import CaptureImageTest as _Fixture
from test_sheet_base_flange import archive_version
from test_sheet_edge_flange import flat
from test_sheet_unfold import append


def legacy_label(source, version):
    import json
    import zipfile

    dest = source.with_name('legacy-' + source.name)
    with zipfile.ZipFile(source) as incoming, zipfile.ZipFile(dest, 'w') as archive:
        for name in incoming.namelist():
            data = incoming.read(name)
            if name == 'manifest.json':
                manifest = json.loads(data)
                manifest['version'] = version
                data = json.dumps(manifest)
            archive.writestr(name, data)
    return dest


class StraightBendReliefTests(unittest.TestCase):
    def test_exact_native_notches_and_all_developed_bend_guides(self):
        for side in ('x-min', 'x-max', 'y-min', 'y-max'):
            for direction in ('positive', 'negative'):
                with self.subTest(side=side, direction=direction), tempfile.TemporaryDirectory() as loc:
                    stock, base = flat(rotated=True, stock_location=(-60., -60., -60.))
                    step = Feature.create('Notched flange', EDGE_FLANGE_KIND, edge_flange_parameters(
                        side, direction, 'inside', 'straight', 'bend',
                        bend_relief_width='2.5 mm', bend_relief_depth='3 mm'), base.id)
                    folded = stock.inserting(len(stock.features), [step])
                    solid = folded.latest_solid.solids()[-1]
                    source_size = (40., 20.) if side.startswith('x') else (20., 40.)
                    length, width = source_size
                    expected = 2. * (length * width - 2. * 2.5 * 3.
                                     + (width - 5.) * (12. + 4. * math.pi / 2.))
                    self.assertAlmostEqual(solid.volume, expected)
                    self.assertTrue(solid.is_valid)
                    self.assertEqual(folded.body_names[step.id], stock.body_names[base.id])
                    self.assertTrue(folded.latest_solid.solids()[0].is_same(stock.latest_solid.solids()[0]))
                    band_length = {round(BRepAdaptor_Surface(face.wrapped).LastVParameter()
                                         - BRepAdaptor_Surface(face.wrapped).FirstVParameter(), 7)
                                   for face in solid.faces() if face.geom_type == cad.GeomType.CYLINDER}
                    self.assertEqual(band_length, {width - 5.})

                    spec = flat_pattern_input(folded, step.id)
                    blank = spec.develop(.5)
                    self.assertEqual(blank.relief, (2.5, 3.))
                    self.assertAlmostEqual(blank.bend_span[0], 2.5)
                    self.assertAlmostEqual(blank.bend_span[1], width - 2.5)
                    self.assertEqual(len(blank.outline), 8)
                    for got, want in zip(blank.outline[1:3], ((length - 3., 0.), (length - 3., 2.5)), strict=True):
                        self.assertAlmostEqual(got[0], want[0])
                        self.assertAlmostEqual(got[1], want[1])
                    self.assertAlmostEqual(blank.area * spec.thickness, solid.volume)

                    opened, _ = append(folded, UNFOLD_KIND, {'k': .5})
                    self.assertAlmostEqual(opened.latest_solid.solids()[-1].volume, solid.volume)
                    with self.assertRaisesRegex(ValueError, 'clear of the bend-end relief'):
                        append(opened, UNFOLD_HOLE_KIND, {'x': length - 1.5, 'y': 1.25, 'diameter': 1.})
                    restored, refold = append(opened, REFOLD_KIND, {})
                    for actual, expected_shape in zip(restored.latest_solid.solids(),
                                                      folded.latest_solid.solids(), strict=True):
                        self.assertTrue(actual.is_same(expected_shape))
                    pattern = Feature.create('Saved notched blank', SHEET_FLAT_PATTERN_KIND,
                                            {'k': .5, 'centerline': True, 'extents': True}, refold.id)
                    saved = restored.inserting(len(restored.features), [pattern])
                    self.assertEqual(saved.results[pattern.id], blank)
                    path = Path(loc) / 'notches.dxf'
                    export_flat_pattern_dxf(saved.results[pattern.id], path, centerline=True, extents=True)
                    document = ezdxf.readfile(path)
                    contour, = document.modelspace().query('LWPOLYLINE')
                    self.assertTrue(contour.closed)
                    self.assertEqual(tuple(tuple(point) for point in contour.get_points('xy')), blank.outline)
                    guides = tuple(document.modelspace().query('LINE'))
                    self.assertEqual(len(guides), 3)
                    for line in guides:
                        self.assertEqual(line.dxf.start.y, 2.5)
                        self.assertAlmostEqual(line.dxf.end.y, width - 2.5)

                    project = Path(loc) / 'relief.fcad'
                    save_snapshot(project, saved.latest_solid, [], [], feature_graph=saved)
                    self.assertEqual(archive_version(project), 146)
                    _, _, _, loaded = load_snapshot(project, include_feature_graph=True)
                    self.assertEqual(loaded.results[pattern.id], blank)

    def test_rejects_unsized_unsupported_and_overdeep_relief(self):
        with self.assertRaisesRegex(ValueError, 'Bend relief'):
            edge_flange_parameters('x-min', 'positive', 3., 12., 90., bend_relief_width=3.)
        with self.assertRaisesRegex(ValueError, 'Bend relief'):
            edge_flange_parameters('x-min', 'positive', 3., 12., 90., opposite=True,
                                   bend_relief_width=3., bend_relief_depth=4.)
        stock, source = flat()
        step = Feature.create('Notch', EDGE_FLANGE_KIND, edge_flange_parameters(
            'x-min', 'positive', 3., 12., 90., bend_relief_width=3., bend_relief_depth=4.), source.id)
        for settings, reason in (({RELIEF_WIDTH: 12.}, 'one sheet thickness'),
                                 ({RELIEF_DEPTH: 39.}, 'one sheet thickness'),
                                 ({'angle': 91.}, 'Bend relief')):
            with self.subTest(settings=settings), self.assertRaisesRegex(ValueError, reason):
                stock.inserting(len(stock.features), [replace(step, parameters={**step.parameters, **settings})])


    def test_existing_base_holes_survive_safe_reliefs_fold_unfold_dxf_and_reopen(self):
        for shape in (None, 'rounded'):
            with self.subTest(shape=shape), tempfile.TemporaryDirectory() as folder:
                graph, base = flat(rotated=True, circles=True)
                args = edge_flange_parameters('x-min', 'positive', 3., 12., 90., base_cutouts=True,
                                              bend_relief_width=2.5, bend_relief_depth=3.,
                                              bend_relief_mode=shape)
                flange = Feature.create('Relieved flange with holes', EDGE_FLANGE_KIND, args, base.id)
                folded = graph.inserting(len(graph.features), [flange])
                pattern = flat_pattern_input(folded, flange.id).develop(.5)
                self.assertEqual({r for _, _, r in pattern.holes}, {1.5, 2.5})
                volume = folded.latest_solid.solids()[-1].volume
                self.assertAlmostEqual(pattern.area * 2., volume)
                flat_graph, _ = append(folded, UNFOLD_KIND, {'k': .5})
                self.assertAlmostEqual(flat_graph.latest_solid.solids()[-1].volume, volume)
                restored, _ = append(flat_graph, REFOLD_KIND, {})
                self.assertTrue(restored.latest_solid.solids()[-1].is_same(folded.latest_solid.solids()[-1]))
                dxf = Path(folder) / 'relief-and-holes.dxf'
                export_flat_pattern_dxf(pattern, dxf, centerline=True, extents=True)
                drawing = ezdxf.readfile(dxf)
                self.assertEqual({circle.dxf.radius for circle in drawing.modelspace().query('CIRCLE')}, {1.5, 2.5})

                project = Path(folder) / 'relief-and-holes.fcad'
                save_snapshot(project, restored.latest_solid, [], [], feature_graph=restored)
                self.assertEqual(archive_version(project), 147)
                loaded = load_snapshot(project, include_feature_graph=True)[-1]
                self.assertEqual(flat_pattern_input(loaded, loaded.latest_solid_id).develop(.5), pattern)
                legacy = load_snapshot(legacy_label(project, 112), include_feature_graph=True)[-1]
                self.assertEqual(legacy.to_data(), loaded.to_data())

                touching = replace(flange, parameters={**args, RELIEF_DEPTH: 10., RELIEF_WIDTH: 7.})
                before = graph.to_data()
                with self.assertRaisesRegex(ValueError, 'base cutout is too close'):
                    graph.inserting(len(graph.features), [touching])
                self.assertEqual(graph.to_data(), before)

    def test_rotated_rectangular_existing_cutout_develops_on_actual_base_leg(self):
        stock, base = flat(rotated=True, rectangle=True)
        edge = Feature.create('Sheet with one rectangular hole', EDGE_FLANGE_KIND,
                              edge_flange_parameters('y-max', 'positive', 3., 10., 90., base_cutouts=True), base.id)
        graph = stock.inserting(len(stock.features), [edge])
        spec = flat_pattern_input(graph, edge.id)
        folded = graph.latest_solid
        opened, _ = append(graph, UNFOLD_KIND, {'k': .5, 'stationary': 'flange'})
        restored, refold = append(opened, REFOLD_KIND, {})
        developed = flat_pattern_input(restored, refold.id).develop(.5)
        self.assertEqual(len(developed.rectangles), 1)
        self.assertAlmostEqual(developed.area * spec.thickness, folded.volume)
        self.assertAlmostEqual(opened.latest_solid.volume, folded.volume)
        self.assertTrue(restored.latest_solid.is_same(folded))
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'rectangle.dxf'
            export_flat_pattern_dxf(developed, path)
            contour, = ezdxf.readfile(path).modelspace().query('LWPOLYLINE[layer=="CUT_INNER"]')
            self.assertTrue(contour.closed)

    def test_unfold_punches_remain_exact_on_both_straight_legs_after_refold(self):
        graph, base = flat(rotated=True)
        step = Feature.create('Rounded relief', EDGE_FLANGE_KIND, edge_flange_parameters(
            'x-min', 'positive', 3., 12., 90., bend_relief_width=2.5, bend_relief_depth=3.,
            bend_relief_mode='rounded'), base.id)
        folded = graph.inserting(len(graph.features), [step])
        pattern = flat_pattern_input(folded, step.id).develop(.5)
        opened, _ = append(folded, UNFOLD_KIND, {'k': .5})
        with self.assertRaisesRegex(ValueError, 'clear of the bend-end relief'):
            append(opened, UNFOLD_HOLE_KIND, {'x': pattern.bend_end + 4., 'y': 2., 'diameter': 1.})
        with self.assertRaisesRegex(ValueError, 'clear of the bend-end relief'):
            append(opened, UNFOLD_HOLE_KIND, {'x': pattern.bend_start - 4., 'y': 1.25, 'diameter': 1.})

        circular = {'x': 10., 'y': 5., 'diameter': 2.}
        rectangular = {'x': pattern.bend_end + 5., 'y': 9., 'width_x': 2., 'width_y': 1.5, 'angle': 25.}
        drilled, _ = append(opened, UNFOLD_HOLE_KIND, circular)
        punched, _ = append(drilled, UNFOLD_HOLE_KIND, rectangular)
        closed, refold = append(punched, REFOLD_KIND, {})
        removed = 2. * (math.pi + 3.)
        self.assertAlmostEqual(folded.latest_solid.volume - closed.latest_solid.volume, removed)
        self.assertAlmostEqual(punched.latest_solid.volume, closed.latest_solid.volume)
        developed = flat_pattern_input(closed, refold.id).develop(.5)
        self.assertEqual(developed.holes, ((10., 5., 1.),))
        self.assertEqual(len(developed.rectangles), 1)
        self.assertAlmostEqual(developed.rectangles[0][-1], 25.)
        self.assertAlmostEqual(2. * developed.area, closed.latest_solid.volume)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'relief-punches.fcad'
            save_snapshot(path, closed.latest_solid, [], [], feature_graph=closed)
            self.assertEqual(archive_version(path), 146)
            reopened = load_snapshot(path, include_feature_graph=True)[-1]
            legacy = load_snapshot(legacy_label(path, 113), include_feature_graph=True)[-1]
            self.assertEqual(legacy.to_data(), reopened.to_data())
        self.assertEqual(flat_pattern_input(reopened, refold.id).develop(.5), developed)

    def test_actual_narrowed_return_can_remain_stationary_during_unfold_and_refold(self):
        for mode in (None, 'rounded'):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as folder:
                graph, base = flat(rotated=True, circles=True)
                flange = Feature.create('Relieved return', EDGE_FLANGE_KIND, edge_flange_parameters(
                    'x-min', 'negative', 3., 12., 72., base_cutouts=True,
                    bend_relief_width=2.5, bend_relief_depth=3., bend_relief_mode=mode), base.id)
                folded = graph.inserting(len(graph.features), [flange])
                frame = sheet_source_frame(base, flange, folded.results, folded.values_for, .5, stationary='flange')
                lo, hi = frame.pattern.bend_span
                self.assertEqual((lo, hi), (2.5, 17.5))
                x, y = frame.pattern.bend_end + 5., (lo + hi) / 2.
                physical, normal = frame.drill(x, y, 'return')
                self.assertLess((physical - frame.flat_point(x, y)).length, 1.e-7)
                self.assertLess((normal - frame.normal).length, 1.e-7)
                opened, _ = append(folded, UNFOLD_KIND, {'k': .5, 'stationary': 'flange'})
                blank = opened.latest_solid.solids()[-1]
                self.assertLess(blank.distance_to(cad.Vertex(*physical)), 1.e-7)
                self.assertAlmostEqual(blank.volume, folded.latest_solid.solids()[-1].volume)
                punched, _ = append(opened, UNFOLD_HOLE_KIND, {'x': x, 'y': y, 'diameter': 2.})
                closed, refold = append(punched, REFOLD_KIND, {})
                self.assertAlmostEqual(folded.latest_solid.volume - closed.latest_solid.volume, 2. * math.pi)
                pattern = flat_pattern_input(closed, refold.id).develop(.5)
                self.assertIn((x, y, 1.), pattern.holes)
                path = Path(folder) / 'stationary-relief.fcad'
                save_snapshot(path, closed.latest_solid, [], [], feature_graph=closed)
                self.assertEqual(archive_version(path), 147)
                reopened = load_snapshot(path, include_feature_graph=True)[-1]
                self.assertEqual(flat_pattern_input(reopened, refold.id).develop(.5), pattern)

    def test_round_relief_uses_two_exact_quarter_arcs_through_fold_unfold_and_dxf(self):
        for side in ('x-min', 'y-max'):
            with self.subTest(side=side), tempfile.TemporaryDirectory() as loc:
                stock, base = flat(rotated=True)
                args = edge_flange_parameters(side, 'negative', 3., 12., 90., bend_relief_width=2.5,
                                             bend_relief_depth=3., bend_relief_mode='rounded')
                step = Feature.create('Rounded bend relief', EDGE_FLANGE_KIND, args, base.id)
                graph = stock.inserting(len(stock.features), [step])
                rounded = graph.latest_solid.solids()[-1]
                plain_args = dict(args)
                plain_args.pop('bend_relief_mode')
                straight = graph.replacing(replace(step, parameters=plain_args)).latest_solid.solids()[-1]
                thickness = 2.
                self.assertAlmostEqual(straight.volume - rounded.volume, math.pi * 2.5 ** 2 * thickness / 2.)
                spec = flat_pattern_input(graph, step.id)
                blank = spec.develop(.5)
                self.assertEqual(tuple(i for i, _ in blank.outline_arcs), (1, 5))
                self.assertAlmostEqual(blank.area * spec.thickness, rounded.volume)
                unfolded, _ = append(graph, UNFOLD_KIND, {'k': .5})
                self.assertAlmostEqual(unfolded.latest_solid.solids()[-1].volume, rounded.volume)
                restored, _ = append(unfolded, REFOLD_KIND, {})
                self.assertTrue(restored.latest_solid.solids()[-1].is_same(rounded))
                dxf = Path(loc) / 'round.dxf'
                export_flat_pattern_dxf(blank, dxf)
                contour, = ezdxf.readfile(dxf).modelspace().query('LWPOLYLINE')
                self.assertEqual(len([v for _, _, v in contour.get_points('xyb') if abs(v) > 1.e-10]), 2)
                for _, _, v in contour.get_points('xyb'):
                    if v:
                        self.assertAlmostEqual(v, -math.tan(math.pi / 8.))
                path = Path(loc) / 'round.fcad'
                save_snapshot(path, graph.latest_solid, [], [], feature_graph=graph)
                self.assertEqual(archive_version(path), 146)
                *_, reopened = load_snapshot(path, include_feature_graph=True)
                self.assertEqual(flat_pattern_input(reopened, step.id).develop(.5).outline_arcs, blank.outline_arcs)


class StraightBendReliefDockTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    _hosted_owner = _Fixture._hosted_owner

    def test_ribbon_cancel_and_apply_native_relief(self):
        from UI.main.sheet_edge_flange_dialog import EdgeFlangeDialog

        owner = self._hosted_owner()
        owner.command_actions = {}
        manager = owner.action_manager
        graph, _ = flat(rotated=True)
        manager.install_parametric_graph(graph, reset_history=True)
        owner.plotter.show(auto_close=False)
        ribbon = owner.create_sheet_metal_tab()
        self.addCleanup(ribbon.close)
        action = owner.command_actions['sheet_edge_flange']
        errors = []

        def drive(approved):
            dialog = owner.panel_inputs.active_dialog
            try:
                self.assertIsInstance(dialog, EdgeFlangeDialog)
                self.assertFalse(dialog.isWindow())
                self.assertGreater(owner.operation_panel.y(), owner.navigation_cube.geometry().bottom())
                self.assertFalse(dialog.bend_relief.isChecked())
                dialog.bend_relief.setChecked(True)
                self.assertFalse(dialog.fields[RELIEF_WIDTH].isHidden())
                dialog.fields[RELIEF_WIDTH].setText('2.5')
                dialog.fields[RELIEF_DEPTH].setText('3')
                self.assertTrue(dialog.update_preview(), dialog.message.text())
                self.assertIn('sheet-edge-flange-preview', owner.plotter.actors)
                button = QtWidgets.QDialogButtonBox.Ok if approved else QtWidgets.QDialogButtonBox.Cancel
                owner.operation_panel.hosted_buttons[2].button(button).click()
            except BaseException as exc:
                errors.append(exc)
                if dialog is not None:
                    dialog.reject()

        for approved in (False, True):
            QtCore.QTimer.singleShot(0, lambda approved=approved: drive(approved))
            action.trigger()
            if errors:
                raise errors[0]
            self.assertNotIn('sheet-edge-flange-preview', owner.plotter.actors)
            if not approved:
                self.assertIs(manager.parametric_graph, graph)
                self.assertFalse(manager.graph_undo)
        changed = manager.parametric_graph
        self.assertEqual(flat_pattern_input(changed, changed.latest_solid_id).relief, (2.5, 3.))
        self.assertEqual(len(manager.graph_undo), 1)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), graph.to_data())


del _Fixture


class LegacyBendReliefArchiveTest(unittest.TestCase):
    def test_explicit_native_straight_and_rounded_legacy_snapshots(self):
        import json
        import zipfile
        from UI.model.sheet_bend_relief import RELIEF_MODE

        for mode, legacy in (({}, 99), ({RELIEF_MODE: 'rounded'}, 106)):
            with self.subTest(version=legacy), tempfile.TemporaryDirectory() as loc:
                stock, base = flat()
                step = Feature.create('Notched flange', EDGE_FLANGE_KIND, edge_flange_parameters(
                    'x-max', 'positive', 3., 12., 90., bend_relief_width=2., bend_relief_depth=3., **mode), base.id)
                graph = stock.inserting(len(stock.features), [step])
                saved, old = Path(loc) / 'new.fcad', Path(loc) / 'old.fcad'
                save_snapshot(saved, graph.latest_solid, [], [], feature_graph=graph)
                with zipfile.ZipFile(saved) as archive:
                    payload = {name: archive.read(name) for name in archive.namelist()}
                manifest = json.loads(payload['manifest.json'])
                self.assertEqual(manifest['version'], 146)

                def write(version):
                    with zipfile.ZipFile(old, 'w') as archive:
                        for name, data in payload.items():
                            archive.writestr(name, json.dumps({**manifest, 'version': version})
                                             if name == 'manifest.json' else data)
                write(legacy)
                restored = load_snapshot(old, include_feature_graph=True)[-1]
                self.assertEqual(restored.to_data(), graph.to_data())
                self.assertAlmostEqual(restored.latest_solid.volume, graph.latest_solid.volume)
                write(106 if legacy == 99 else 99)
                with self.assertRaisesRegex(ValueError, 'legacy bend-end relief data version'):
                    load_snapshot(old, include_feature_graph=True)
