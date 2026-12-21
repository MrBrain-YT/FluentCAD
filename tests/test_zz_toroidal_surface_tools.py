"""Certified toroidal surface operations, replay, persistence and UI review."""

from dataclasses import replace
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch
from zipfile import ZipFile

import build123d as cad
import numpy as np
from OCP.BRepAdaptor import BRepAdaptor_Surface
from PySide6 import QtCore, QtWidgets

from UI.main.offset_surface_dialog import ToroidalOffsetDialog, ToroidalThickenDialog
from UI.main.toroidal_patch_dialog import ToroidalPatchDialog
from UI.model.body_visibility import solid_body_reference
from UI.model.extract_solid_face import solid_face_extraction_reference
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.legacy_conversion import encode_body
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.split_body_surface import split_body_with_surface
from UI.model.surface_body import EXTRACT_SOLID_FACE_KIND, SurfaceBody
from UI.model.surface_offset_review import build_offset_review, offset_sources
from UI.model.surface_thicken_review import build_thicken_review, thicken_sources
from UI.model.toroidal_surface_tools import (
    TOROIDAL_SPLIT_TOOL, TORUS_EXTEND_KIND, TORUS_OFFSET_KIND, TORUS_SECTOR_KIND, TORUS_THICKEN_KIND,
    extend_toroidal_split_tool, toroidal_extend, toroidal_extend_many, toroidal_extension_bands,
    toroidal_offset, toroidal_sector, toroidal_solid_reference, toroidal_thicken, toroidal_trim,
)
from test_planar_patch_surface import _brep


def torus(major=12., minor=4., start=0., end=360., sweep=360., *, moved=False):
    plane = (cad.Plane((5., -9., 3.), z_dir=(1., 2., 3.), x_dir=(2., -1., 0.))
             if moved else cad.Plane.XY)
    result = cad.Solid.make_torus(major, minor, plane, start_angle=start, end_angle=end, major_angle=sweep)
    return result


def side(solid):
    return next(face for face in solid.faces() if face.geom_type == cad.GeomType.TORUS)


def side_index(solid):
    return next(i for i, face in enumerate(solid.faces()) if face.geom_type == cad.GeomType.TORUS)


def tube_radii(solid):
    return sorted(BRepAdaptor_Surface(face.wrapped).Torus().MinorRadius()
                  for face in solid.faces() if face.geom_type == cad.GeomType.TORUS)


def check_radii(case, solid, expected):
    np.testing.assert_allclose(tube_radii(solid), expected, rtol=1.e-8, atol=1.e-7)


def traced_torus(*, include_stock=False, partial=False):
    source = torus(start=-45., end=75., sweep=130.) if partial else torus()
    if include_stock:
        source = cad.Part([source, cad.Box(48., 45., 30.).solid(),
                           cad.Box(2., 2., 2.).solid().moved(cad.Pos(33., 0., 0.))])
    stock = Feature.create('Stock', 'frozen_body', {'brep': encode_body(source)})
    graph = FeatureGraph([stock], {'offset_mm': '1 mm', 'wall_mm': '2 mm', 'opening_angle': '120 deg'})
    idx = side_index(graph.latest_solid)
    ext = Feature.create('Toroidal face', EXTRACT_SOLID_FACE_KIND,
                         {'face': solid_face_extraction_reference(graph, idx)}, stock.id)
    return graph.inserting(1, [ext]), stock, ext, idx


def offset_step(source, distance=1., ref=None):
    args = {'distance': distance}
    if ref is not None:
        args['face'] = ref
    return Feature.create('Toroidal offset', TORUS_OFFSET_KIND, args, source)


def wall_step(graph, source, distance=1., *, symmetric=False, face=None, target=None):
    params = {'base_id': graph.latest_solid_id, 'thickness': distance, 'symmetric': symmetric}
    if face is not None:
        params['face'] = face
    if target is not None:
        params.update(operation='cut', target_body=target)
    return Feature.create('Toroidal wall', TORUS_THICKEN_KIND, params, source)


class ToroidalNativeGeometryTest(unittest.TestCase):
    def test_signed_offset_replays_exact_points_and_does_not_move_major_circle(self):
        face = side(torus(start=-33., end=101., sweep=233., moved=True))
        original = _brep(face)
        for sense, patch in ((1., face), (-1., -face)):
            trim = toroidal_trim(patch)
            for distance in (0., 1.25, -2.0):
                with self.subTest(sense=sense, distance=distance):
                    result = toroidal_offset(patch, distance)
                    actual = toroidal_trim(result)
                    self.assertFalse(result.is_same(patch))
                    self.assertAlmostEqual(actual.major, 12.)
                    self.assertAlmostEqual(actual.minor, 4. + sense * distance)
                    self.assertLess((actual.center - trim.center).length, 1.e-8)
                    self.assertAlmostEqual(actual.u_span, trim.u_span)
                    self.assertAlmostEqual(actual.v_span, trim.v_span)
                    self.assertAlmostEqual(actual.sense, sense)
                    u0, u1, v0, v1 = trim.bounds
                    for u, v in ((u0, v0), (u1, v0), (u1, v1), (u0, v1), ((u0+u1)*.5, (v0+v1)*.5)):
                        expected = trim.point(u, v) + trim.normal(u, v) * sense * distance
                        self.assertLess(result.distance_to(cad.Vertex(*expected)), 1.e-6)
            self.assertEqual(_brep(face), original)

    def test_wall_volume_signed_symmetric_and_reversed_across_all_periodicity_cases(self):
        cases = ((0., 360., 360.), (-30., 61., 360.), (0., 360., 135.), (-30., 61., 135.))
        for start, end, sweep in cases:
            face = side(torus(start=start, end=end, sweep=sweep, moved=True))
            for sign, source in ((1., face), (-1., -face)):
                for distance, symmetric in ((1., False), (-1., False), (2., True)):
                    with self.subTest(part=(start, end, sweep), sign=sign, distance=distance, symmetric=symmetric):
                        wall = toroidal_thicken(SurfaceBody(source), distance, symmetric=symmetric)
                        radii = [3., 5.] if symmetric else sorted((4., 4. + sign * distance))
                        r0, r1 = radii
                        u_span, v0, v1 = map(math.radians, (sweep, start, end))
                        volume = u_span * (12. * (r1*r1-r0*r0)/2 * (v1 - v0)
                                           + (r1**3-r0**3)/3 * (math.sin(v1)-math.sin(v0)))
                        check_radii(self, wall, radii)
                        self.assertAlmostEqual(wall.volume, volume, places=5)
                        self.assertEqual(len(wall.shells()), 2 if (sweep == 360. and end-start == 360.) else 1)
                        self.assertTrue(all(shell.wrapped.Closed() for shell in wall.shells()))
                        self.assertTrue(wall.is_valid)

    def test_full_shell_has_void_through_tube_and_retains_both_major_minor_surfaces(self):
        s = toroidal_thicken(SurfaceBody(side(torus())), 2.)
        self.assertTrue(s.is_inside((17., 0., 0.)))
        self.assertFalse(s.is_inside((12., 0., 0.)))
        self.assertFalse(s.is_inside((0., 0., 0.)))
        self.assertEqual(len(s.faces()), 2)
        self.assertTrue(all(abs(BRepAdaptor_Surface(face.wrapped).Torus().MajorRadius() - 12.) < 1.e-7
                            for face in s.faces()))
        self.assertAlmostEqual(s.volume, 2 * math.pi ** 2 * 12. * (36. - 16.), places=5)

    def test_irregular_hole_and_pinch_or_collapse_are_refused_before_model_change(self):
        block = cad.Solid.make_box(2.5, 3., 35., cad.Plane((11.5, -1.5, -16.)))
        cut = (torus() - block).solid()
        face = side(cut)
        with self.assertRaisesRegex(ValueError, 'native parallels'):
            toroidal_trim(face)
        face = side(torus())
        baseline = _brep(face)
        for invalid in (-4., 8., 8.1, float('nan'), float('inf'), True):
            with self.subTest(value=invalid), self.assertRaises(ValueError):
                toroidal_offset(face, invalid)
        for invalid in (-8., 0., -2.):
            with self.subTest(value=invalid), self.assertRaises(ValueError):
                toroidal_thicken(SurfaceBody(face), invalid, symmetric=True)
        self.assertEqual(_brep(face), baseline)

    def test_dual_boundary_extension_uses_original_metric_and_decomposes_added_area(self):
        surface = SurfaceBody(side(torus(start=-40., end=60., sweep=140.)))
        trim = toroidal_trim(surface.face)
        growth = {'u_start': 1.3, 'u_end': 2.75, 'v_start': .5, 'v_end': 1.7}
        result = toroidal_extend_many(surface, growth)
        grown = toroidal_trim(result.face)
        self.assertAlmostEqual(grown.u_span - trim.u_span, 4.05 / (12. + 4. * math.cos(math.radians(10.))))
        self.assertAlmostEqual(grown.v_span - trim.v_span, 2.2 / 4.)
        self.assertEqual(grown.major, trim.major)
        self.assertEqual(grown.minor, trim.minor)
        bands = toroidal_extension_bands(surface, growth)
        self.assertEqual(len(bands), 4)
        self.assertAlmostEqual(sum(face.area for face in bands) + surface.face.area, result.face.area, places=5)
        self.assertFalse(result.face.is_same(surface.face))

    def test_extension_follows_native_parallel_labels_without_renumbering_other_sides(self):
        surface = SurfaceBody(side(torus(start=-40., end=60., sweep=140.)))
        before = toroidal_trim(surface.face)
        result = toroidal_extend(surface, 'v_end', 2.5)
        after = toroidal_trim(result.face)
        old = before.edge('v_start')
        untouched = after.edge('v_start')
        self.assertAlmostEqual(old.length, untouched.length)
        vertices = [cad.Vertex(*old.position_at(t)) for t in (.12, .44, .79)]
        self.assertTrue(all(untouched.distance_to(v) < 1.e-7 for v in vertices))
        self.assertAlmostEqual(after.v_span, before.v_span + .625)
        self.assertAlmostEqual(after.u_span, before.u_span)

    def test_extension_can_close_exact_remaining_gap_but_not_overlap_periodic_range(self):
        partial = SurfaceBody(side(torus(start=0., end=270., sweep=360.)))
        trim = toroidal_trim(partial.face)
        gap = trim.minor * math.pi / 2.
        grown = toroidal_extend(partial, 'v_end', gap)
        closed = toroidal_trim(grown.face)
        self.assertTrue(closed.full_v)
        self.assertTrue(closed.full_u)
        self.assertFalse(closed.edge_sides)
        self.assertAlmostEqual(grown.face.area, 4 * math.pi ** 2 * 12 * 4)
        with self.assertRaisesRegex(ValueError, 'overlap'):
            toroidal_extend(partial, 'v_end', gap + 1.e-5)
        with self.assertRaisesRegex(ValueError, 'open edge'):
            toroidal_extend(grown, 'u_end', 2.)

    def test_sector_crosses_both_existing_seams_and_remains_valid_through_follow_up(self):
        full = SurfaceBody(side(torus()))
        sector = toroidal_sector(full, u_start=332., u_sweep=115., v_start=298., v_sweep=121.)
        trim = toroidal_trim(sector.face)
        self.assertFalse(trim.full_u or trim.full_v)
        self.assertAlmostEqual(trim.u_span, math.radians(115.))
        self.assertAlmostEqual(trim.v_span, math.radians(121.))
        expected = 4. * math.radians(115.) * (12. * math.radians(121.) + 4 * (
            math.sin(math.radians(419.)) - math.sin(math.radians(298.))))
        self.assertAlmostEqual(sector.face.area, expected)
        self.assertTrue(toroidal_thicken(sector, 1.5, symmetric=True).is_valid)
        small = toroidal_sector(sector, u_start=12., u_sweep=32., v_start=10., v_sweep=59.)
        self.assertLess(small.face.area, sector.face.area)
        with self.assertRaisesRegex(ValueError, 'original open'):
            toroidal_sector(sector, u_start=91., u_sweep=32., v_start=10., v_sweep=59.)
        with self.assertRaisesRegex(ValueError, 'original open'):
            toroidal_sector(sector, u_start=12., u_sweep=32., v_start=100., v_sweep=59.)

    def test_split_extension_of_finite_patch_preserves_material_volume_and_one_neighbor(self):
        stock = cad.Box(42.,45.,22.).solid()
        neighbor = cad.Box(3., 2., 1.).solid().moved(cad.Pos(40., 0., 0.))
        solids = cad.Part([stock, neighbor])
        source = SurfaceBody(side(torus()))
        cut = toroidal_sector(source, u_start=30., u_sweep=90., v_start=220., v_sweep=112.)
        with self.assertRaisesRegex(ValueError, 'finite surface'):
            split_body_with_surface(solids, 0, cut.face, toroidal_tool=True)
        result = split_body_with_surface(solids, 0, cut.face, extend=True, toroidal_tool=True)
        one, two, same = result.solids()
        self.assertTrue(same.is_same(neighbor))
        self.assertAlmostEqual(one.volume + two.volume, stock.volume)
        self.assertAlmostEqual(min(one.volume, two.volume), 2 * math.pi ** 2 * 12. * 4.**2)
        extended = extend_toroidal_split_tool(cut.face)
        self.assertTrue(toroidal_trim(extended).full_u and toroidal_trim(extended).full_v)
        self.assertFalse(toroidal_trim(cut.face).full_u)


class ToroidalGraphTest(unittest.TestCase):
    def test_pinned_refs_roundtrip_with_expressions_and_preserve_body_lineage(self):
        base, stock, skin, i = traced_torus()
        identity, ref = toroidal_solid_reference(base, i)
        self.assertEqual(identity, stock.id)
        self.assertEqual(ref['version'], 3)
        self.assertTrue(ref['body_frame'])
        sector = Feature.create('Extract sector', TORUS_SECTOR_KIND,
                                {'face': ref, 'u_start': 300., 'u_sweep': 'opening_angle', 'v_start': 25., 'v_sweep': 160.}, identity)
        offset = offset_step(sector.id, 'offset_mm')
        extend = Feature.create('Extension', TORUS_EXTEND_KIND, {'extensions': {'u_start': '.5 mm', 'v_end': '1 mm'}}, offset.id)
        source = base.inserting(len(base.features), [sector, offset, extend])
        step = wall_step(source, extend.id, 'wall_mm', symmetric=True)
        finished = source.inserting(len(source.features), [step])
        self.assertIs(finished.results[skin.id], base.results[skin.id])
        self.assertTrue(finished.latest_solid.solids()[0].is_same(base.latest_solid.solids()[0]))
        self.assertEqual(finished.body_names[step.id], (*base.body_names[stock.id], f'body:{step.id}'))
        check_radii(self, finished.latest_solid.solids()[-1], [4., 6.])
        replay = FeatureGraph.from_data(finished.to_data())
        self.assertEqual(replay.to_data(), finished.to_data())
        check_radii(self, replay.latest_solid.solids()[-1], [4., 6.])
        self.assertIn(step.id, replay.with_suppression([sector.id], True).blocked)
        finished.set_parameters({'offset_mm': '2 mm', 'wall_mm': '2 mm', 'opening_angle': '115 deg'})
        # set_parameters mutates this graph, not the separately replayed graph.
        check_radii(self, finished.latest_solid.solids()[-1], [5., 7.])
        check_radii(self, replay.latest_solid.solids()[-1], [4., 6.])

    def test_bad_reference_cannot_fallback_to_other_toroidal_face(self):
        graph, _, _, i = traced_torus(include_stock=True)
        source, ref = toroidal_solid_reference(graph, i)
        feature = wall_step(graph, source, face=ref)
        good = graph.inserting(len(graph.features), [feature])
        check_radii(self, good.latest_solid.solids()[-1], [4., 5.])
        for changes in ({'body_frame': False}, {'kind': 'edge'}, {'body_id': 'invalid-body'}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                graph.inserting(len(graph.features), [replace(feature, parameters={**feature.parameters,
                                                                                  'face': {**ref, **changes}})])

    def test_toroidal_cut_only_updates_explicit_stock_and_keeps_other_body_objects(self):
        graph, stock, skin, _ = traced_torus(include_stock=True, partial=True)
        bodies = graph.latest_solid.solids()
        index = next(i for i, body in enumerate(bodies) if body.volume > 20000.)
        target = graph.body_names[stock.id][index]
        expected = toroidal_thicken(graph.results[skin.id], 2., symmetric=True).volume
        step = wall_step(graph, skin.id, 2., symmetric=True, target=target)
        cut = graph.inserting(len(graph.features), [step])
        for i, (before, after) in enumerate(zip(bodies, cut.latest_solid.solids(), strict=True)):
            if i == index:
                self.assertAlmostEqual(before.volume - after.volume, expected, places=5)
            else:
                self.assertTrue(before.is_same(after))
        self.assertIs(cut.results[skin.id], graph.results[skin.id])
        self.assertEqual(cut.body_names[step.id], graph.body_names[stock.id])
        wrong = next(graph.body_names[stock.id][i] for i, b in enumerate(bodies) if b.volume < 10.)
        with self.assertRaisesRegex(ValueError, 'does not remove'):
            graph.inserting(len(graph.features), [wall_step(graph, skin.id, 2., target=wrong)])

    def test_closed_shell_cut_that_would_trap_a_second_body_is_rejected(self):
        graph, stock, skin, _ = traced_torus(include_stock=True)
        target = next(graph.body_names[stock.id][i] for i, body in enumerate(graph.latest_solid.solids())
                      if body.volume > 20000.)
        cut = wall_step(graph, skin.id, 2., symmetric=True, target=target)
        with self.assertRaisesRegex(ValueError, 'would split'):
            graph.inserting(len(graph.features), [cut])
        self.assertIn(skin.id, graph.results)
        self.assertEqual(len(graph.latest_solid.solids()), 3)

    def test_mixed_review_creates_independent_offset_surfaces_and_wall_steps(self):
        graph, stock, skin, _ = traced_torus(include_stock=True)
        i = next(i for i, face in enumerate(graph.latest_solid.faces()) if face.geom_type == cad.GeomType.PLANE)
        planar = Feature.create('Planar stock face', EXTRACT_SOLID_FACE_KIND,
                                {'face': solid_face_extraction_reference(graph, i)}, stock.id)
        graph = graph.inserting(len(graph.features), [planar])
        offset = offset_sources(graph, surface_ids=(skin.id, planar.id))
        self.assertEqual([plan.geometry for plan in offset], ['Toroidal', 'Planar'])
        reviewed = build_offset_review(graph, offset, [0., 1.], ['Toroidal copy', 'Planar offset'])
        self.assertEqual(reviewed.features[0].kind, TORUS_OFFSET_KIND)
        self.assertIs(reviewed.graph.latest_solid, graph.latest_solid)
        self.assertFalse(reviewed.outputs[0][1].face.is_same(graph.results[skin.id].face))
        plans = thicken_sources(reviewed.graph, [step.id for step in reviewed.features])
        walls = build_thicken_review(reviewed.graph, plans, [1., 1.5], ['Toroidal wall', 'Planar wall'], True)
        self.assertEqual(walls.features[0].kind, TORUS_THICKEN_KIND)
        self.assertEqual(len(walls.outputs), 2)
        for original, final in zip(graph.latest_solid.solids(), walls.graph.latest_solid.solids()):
            self.assertTrue(original.is_same(final))

    def test_closed_split_feature_syntax_checks_extension_and_does_not_touch_source_tool(self):
        graph, stock, skin, _ = traced_torus(include_stock=True)
        g = graph.inserting(len(graph.features), [Feature.create(
            'Tool sector', TORUS_SECTOR_KIND,
            {'u_start': 15., 'u_sweep': 100., 'v_start': 15., 'v_sweep': 95.}, skin.id)])
        tool = g.features[-1]
        bodies = g.latest_solid.solids()
        index = next(i for i, body in enumerate(bodies) if body.volume > 20000.)
        step = Feature.create('Split with torus', 'split_body', {
            'target': solid_body_reference(bodies, g.body_names[stock.id], index),
            'surface_tool': {'kind': 'surface', 'feature_id': tool.id}, 'extend_tool': True, TOROIDAL_SPLIT_TOOL: True,
        }, stock.id)
        candidate = g.inserting(len(g.features), [step])
        self.assertEqual(len(candidate.latest_solid.solids()), len(bodies) + 1)
        self.assertIs(candidate.results[tool.id], g.results[tool.id])
        self.assertAlmostEqual(candidate.latest_solid.volume, g.latest_solid.volume)
        for invalid in ({'extend_tool': False}, {TOROIDAL_SPLIT_TOOL: False}):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                g.inserting(len(g.features), [replace(step, parameters={**step.parameters, **invalid})])

    def test_archive_265_covers_current_undo_redo_and_cannot_be_forged(self):
        graph, _, skin, _ = traced_torus()
        thickened = graph.inserting(len(graph.features), [wall_step(graph, skin.id)])
        with TemporaryDirectory() as directory:
            for stash in ('current', 'undo', 'redo'):
                active = thickened if stash == 'current' else graph
                history = {key: [thickened.to_data()] if key == stash else [] for key in ('undo', 'redo')}
                path = Path(directory) / f'{stash}.fcad'
                bad = Path(directory) / f'{stash}-bad.fcad'
                save_snapshot(path, active.latest_solid, [], [], feature_graph=active, graph_history=history)
                data = load_snapshot(path, include_feature_graph=True, include_graph_history=True)
                self.assertEqual(data[-2].to_data(), active.to_data())
                self.assertEqual(data[-1], history)
                with ZipFile(path) as archive, ZipFile(bad, 'w') as rewritten:
                    for name in archive.namelist():
                        value = archive.read(name)
                        if name == 'manifest.json':
                            manifest = json.loads(value)
                            self.assertEqual(manifest['version'], 265)
                            manifest['version'] = 264
                            value = json.dumps(manifest).encode()
                        rewritten.writestr(name, value)
                with self.assertRaisesRegex(ValueError, 'toroidal surface feature'):
                    load_snapshot(bad)


class ToroidalViewportTest(unittest.TestCase):
    def setUp(self):
        from test_zz_round_surface_walls import RoundSurfaceViewportTest
        RoundSurfaceViewportTest.setUpClass()
        fixture = self.fixture = RoundSurfaceViewportTest()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.owner, self.manager, self.plotter = fixture.owner, fixture.manager, fixture.plotter
        self.browser, self.scene = fixture.browser, fixture.scene

    def install(self, graph):
        self.fixture.install(graph)

    def test_browser_menu_distinguishes_closed_ring_from_open_toroidal_sector(self):
        for partial in (False, True):
            graph, _stock, _skin, _i = traced_torus(partial=partial)
            self.install(graph)
            menu = self.browser._object_menu(self.browser.groups['Surface Bodies'].child(0))
            try:
                titles = [action.text() for action in menu.actions()]
                for label in ('Offset Toroidal Surface…', 'Extract Toroidal Sector…', 'Thicken…'):
                    self.assertIn(label, titles)
                self.assertEqual('Extend Toroidal Edges…' in titles, partial)
            finally:
                menu.deleteLater()
                QtCore.QCoreApplication.sendPostedEvents(menu, QtCore.QEvent.DeferredDelete)

    def test_extract_sector_from_visible_solid_rejects_stale_preview_then_commits_with_one_undo(self):
        graph, stock, skin, i = traced_torus()
        self.install(graph)
        self.manager.selected_face_id = i
        source_actor = self.scene.actors[skin.id]

        def reject_after_preview(dialog):
            self.assertTrue(dialog.property('anchorUnderCube'))
            self.assertTrue(dialog.fields['u_start'].apply_input('320°'))
            self.assertTrue(dialog.fields['u_sweep'].apply_input('opening_angle'))
            self.assertEqual(dialog.fields['u_sweep'].value(), 120.)
            dialog.fields['v_sweep'].setValue(150.)
            self.assertTrue(dialog.update_preview(), dialog.message.text())
            self.assertFalse(self.plotter.actors['toroidal-patch-preview'].GetPickable())
            self.assertFalse(self.plotter.actors['toroidal-patch-preview'].GetUseBounds())
            self.assertIs(self.scene.actors[skin.id], source_actor)
            self.assertIs(self.manager.parametric_graph, graph)
            dialog.fields['v_sweep'].setValue(70.)
            self.assertIsNone(dialog.candidate)
            self.assertNotIn('toroidal-patch-preview', self.plotter.actors)
            return QtWidgets.QDialog.Rejected

        with patch.object(ToroidalPatchDialog, 'exec', reject_after_preview):
            self.assertFalse(self.owner.open_toroidal_sector())
        self.assertFalse(self.manager.graph_undo)
        self.assertIs(self.manager.parametric_graph, graph)

        def accept(dialog):
            self.assertTrue(dialog.fields['u_sweep'].apply_input('opening_angle'))
            dialog.fields['v_sweep'].setValue(135.)
            dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).click()
            self.assertIsNotNone(dialog.candidate, dialog.message.text())
            return dialog.result()

        with patch.object(ToroidalPatchDialog, 'exec', accept):
            self.assertTrue(self.owner.open_toroidal_sector())
        step = self.manager.parametric_graph.features[-1]
        self.assertEqual(step.kind, TORUS_SECTOR_KIND)
        self.assertEqual(step.input_id, stock.id)
        self.assertEqual(step.parameters['u_sweep'], 'opening_angle')
        self.assertIs(step.parameters['face']['body_frame'], True)
        self.assertEqual(len(self.manager.graph_undo), 1)
        self.assertIn(step.id, self.scene.actors)
        self.assertNotIn('toroidal-patch-preview', self.plotter.actors)
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.parametric_graph.to_data(), graph.to_data())

    def test_multi_edge_extension_preview_contains_only_bands_and_timeline_edits_same_id(self):
        graph, _, skin, _ = traced_torus(partial=True)
        self.install(graph)
        holder = Mock()
        holder.current = object()
        self.owner.documents = holder

        def run(dialog, *, accept, edit=False):
            if not edit:
                self.assertFalse(dialog.update_preview())
            self.assertTrue(dialog.property('anchorUnderCube'))
            self.assertTrue(dialog.fields['u_end'].apply_input('offset_mm'))
            dialog.enabled_edges['u_end'].setChecked(True)
            dialog.enabled_edges['v_end'].setChecked(True)
            dialog.fields['v_end'].setValue(2.)
            self.assertTrue(dialog.update_preview(), dialog.message.text())
            self.assertIn('toroidal-open-edge-u_end', self.plotter.actors)
            self.assertIn('toroidal-open-edge-v_end', self.plotter.actors)
            self.assertIn('toroidal-patch-preview', self.plotter.actors)
            self.assertIn('area:', dialog.message.text())
            self.assertFalse(self.plotter.actors['toroidal-open-edge-u_end'].GetPickable())
            if not accept:
                holder.current = object()
            dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).click()
            return dialog.result()

        with patch.object(ToroidalPatchDialog, 'exec', lambda dialog: run(dialog, accept=False)):
            self.assertFalse(self.owner.open_toroidal_extension(surface_id=skin.id))
        self.assertIs(self.manager.parametric_graph, graph)
        self.assertFalse(any(name.startswith('toroidal-') for name in self.plotter.actors))

        with patch.object(ToroidalPatchDialog, 'exec', lambda dialog: run(dialog, accept=True)):
            self.assertTrue(self.owner.open_toroidal_extension(surface_id=skin.id))
        original = self.manager.parametric_graph.features[-1]
        self.assertEqual(original.kind, TORUS_EXTEND_KIND)
        self.assertEqual(original.parameters['extensions'], {'u_end': 'offset_mm', 'v_end': 2.})
        self.assertEqual(len(self.manager.graph_undo), 1)

        def edit(dialog):
            self.assertTrue(dialog.enabled_edges['u_end'].isChecked())
            dialog.enabled_edges['u_end'].setChecked(False)
            dialog.fields['v_end'].setValue(2.5)
            dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).click()
            return dialog.result()

        with patch.object(ToroidalPatchDialog, 'exec', edit):
            self.assertTrue(self.owner.timeline_feature_editor(original, self.manager.parametric_graph)())
        changed = self.manager.parametric_graph.features[-1]
        self.assertEqual(changed.id, original.id)
        self.assertEqual(changed.parameters['extensions'], {'v_end': 2.5})

    def test_offset_and_thicken_from_context_keep_source_and_exact_new_mode(self):
        graph, stock, skin, _ = traced_torus(partial=True)
        self.install(graph)

        def offset(dialog):
            self.assertTrue(dialog.property('anchorUnderCube'))
            dialog.distance.setText('1.5')
            dialog.preview_button.click()
            self.assertIsNotNone(dialog.candidate, dialog.message.text())
            self.assertFalse(self.plotter.actors['toroidal-offset-preview'].GetPickable())
            dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).click()
            return dialog.result()

        with patch.object(ToroidalOffsetDialog, 'exec', offset):
            self.fixture.menu_action('Offset Toroidal Surface…')
        offset_graph = self.manager.parametric_graph
        shifted = offset_graph.features[-1]
        self.assertEqual(shifted.kind, TORUS_OFFSET_KIND)
        self.assertAlmostEqual(toroidal_trim(offset_graph.results[shifted.id].face).minor, 5.5)
        self.assertIs(offset_graph.results[skin.id], graph.results[skin.id])

        def wall(dialog):
            self.assertTrue(dialog.property('anchorUnderCube'))
            dialog.direction.setCurrentIndex(dialog.direction.findData(True))
            dialog.distance.setText('2')
            dialog.preview_button.click()
            self.assertIsNotNone(dialog.candidate, dialog.message.text())
            self.assertFalse(self.plotter.actors['round-thicken-preview'].GetPickable())
            self.assertFalse(self.plotter.actors['round-thicken-preview'].GetUseBounds())
            dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).click()
            return dialog.result()

        with patch.object(ToroidalThickenDialog, 'exec', wall):
            self.assertTrue(self.owner.open_thicken_surface(surface_id=shifted.id))
        result = self.manager.parametric_graph
        self.assertEqual(result.features[-1].kind, TORUS_THICKEN_KIND)
        self.assertEqual(result.body_names[result.features[-1].id][0], graph.body_names[stock.id][0])
        check_radii(self, result.latest_solid.solids()[-1], [4.5, 6.5])
        self.assertNotIn('round-thicken-preview', self.plotter.actors)

    def test_toroidal_cut_preview_restores_stock_mapper_after_cancel(self):
        graph, stock, skin, _ = traced_torus(include_stock=True, partial=True)
        self.install(graph)
        target = next(graph.body_names[stock.id][i] for i, body in enumerate(graph.latest_solid.solids())
                      if body.volume > 20000.)
        mapper = self.plotter.actors['main_part'].GetMapper()
        original = mapper.GetInput()

        def cut(dialog):
            dialog.operation.setCurrentIndex(dialog.operation.findData('cut'))
            dialog.target.setCurrentIndex(dialog.target.findData(target))
            dialog.direction.setCurrentIndex(dialog.direction.findData(True))
            dialog.distance.setText('2')
            dialog.preview_button.click()
            self.assertIsNotNone(dialog.candidate, dialog.message.text())
            self.assertIsNot(mapper.GetInput(), original)
            return QtWidgets.QDialog.Rejected

        with patch.object(ToroidalThickenDialog, 'exec', cut):
            self.assertFalse(self.owner.open_thicken_surface(surface_id=skin.id))
        self.assertIs(mapper.GetInput(), original)
        self.assertIs(self.manager.parametric_graph, graph)
        self.assertFalse(self.manager.graph_undo)

    def test_split_body_shows_torus_as_extendable_and_saves_exact_mode_only_on_accept(self):
        from UI.main.split_body_dialog import SplitBodyDialog

        graph, stock, skin, _ = traced_torus(include_stock=True, partial=True)
        self.install(graph)
        target = next(i for i, body in enumerate(graph.latest_solid.solids()) if body.volume > 20000.)
        dialog = SplitBodyDialog(self.manager, self.owner.window)
        try:
            dialog.target = target
            dialog.pick_mode = None
            index = next(i for i in range(dialog.plane.count()) if dialog.plane.itemData(i) ==
                         {'kind': 'surface', 'feature_id': skin.id})
            dialog.plane.setCurrentIndex(index)
            self.assertTrue(dialog.extend.isEnabled())
            self.assertIsNone(dialog.result_shape)
            dialog.extend.setChecked(True)
            self.assertIsNotNone(dialog.result_shape, dialog.message.text())
            self.assertAlmostEqual(dialog.result_shape.volume, graph.latest_solid.volume)
            self.assertTrue(toroidal_trim(dialog.preview_surface).full_v)
            args = dialog.feature_parameters(graph.body_names[stock.id])
            self.assertIs(args[TOROIDAL_SPLIT_TOOL], True)
            self.assertIs(args['extend_tool'], True)
            self.assertIs(self.manager.parametric_graph, graph)
        finally:
            dialog.reject()
            dialog.deleteLater()
            QtCore.QCoreApplication.sendPostedEvents(dialog, QtCore.QEvent.DeferredDelete)


class ToroidalMixedSplitTest(unittest.TestCase):
    def setUp(self):
        graph, self.stock, skin, _ = traced_torus(include_stock=True, partial=True)
        self.sector = Feature.create('Torus tool patch', TORUS_SECTOR_KIND, {
            'u_start': 4., 'u_sweep': 86., 'v_start': 11., 'v_sweep': 92.,
        }, skin.id)
        self.graph = graph.inserting(len(graph.features), [self.sector])
        self.target = next(i for i, body in enumerate(graph.latest_solid.solids()) if body.volume > 20000.)
        self.names = self.graph.body_names[self.stock.id]
        self.torus_row = {'tool': {'kind': 'surface', 'feature_id': self.sector.id}, 'extend': True, 'offset': 0.}
        self.plane_row = {'tool': {'kind': 'plane', 'origin': [0., 0., 0.], 'normal': [0., 0., 1.]},
                          'extend': True, 'offset': 0.}

    def partition(self, rows):
        from UI.model.split_body_mixed import prepare_mixed_partition
        return prepare_mixed_partition(self.graph.latest_solid, self.stock.id, self.names, self.target,
                                       rows, self.graph.results, lambda value, _dimension: float(value))

    def test_mixed_plane_and_torus_stable_keys_support_exact_partial_retention(self):
        from UI.model.split_body_mixed import MIXED_BODY_SPLIT, pack_mixed_split

        rows = (self.torus_row, self.plane_row)
        partition = self.partition(rows)
        self.assertEqual(partition.signatures, ('nn', 'np', 'pn', 'pp'))
        self.assertEqual([tool.kind for tool in partition.tools], ['torus', 'plane'])
        np.testing.assert_allclose([body.volume for key, body in partition.cells if key.startswith('n')],
                                   2 * [math.pi ** 2 * 12. * 4. ** 2])
        keep = ['nn', 'np']
        args = pack_mixed_split(partition, rows, self.names, keep)
        step = Feature.create('Torus and plane split', 'split_body', args, self.stock.id)
        result = self.graph.inserting(len(self.graph.features), [step])
        self.assertEqual(result.body_names[step.id],
                         (*self.names[:self.target], *(f'body:{step.id}:cell:{key}' for key in keep),
                          *self.names[self.target + 1:]))
        replay = FeatureGraph.from_data(result.to_data())
        self.assertEqual(replay.to_data(), result.to_data())
        other_data = {**args[MIXED_BODY_SPLIT], 'marks': [{'kind': 'sphere', 'direction': None},
                                                         args[MIXED_BODY_SPLIT]['marks'][1]]}
        with self.assertRaisesRegex(ValueError, 'changed|side'):
            self.graph.inserting(len(self.graph.features), [replace(step, parameters={**args, MIXED_BODY_SPLIT: other_data})])

    def test_duplicate_torus_and_unsupported_finite_or_offset_are_rejected_before_edit(self):
        with self.assertRaisesRegex(ValueError, 'same analytic support'):
            self.partition((self.torus_row, self.torus_row))
        with self.assertRaisesRegex(ValueError, 'Only planar'):
            self.partition(({**self.torus_row, 'offset': 1.}, self.plane_row))
        with self.assertRaisesRegex(ValueError, 'crosses|interior boundary'):
            self.partition(({**self.torus_row, 'extend': False}, self.plane_row))


class ToroidalPatchFieldTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_sector_formula_units_are_typed_and_cancel_does_not_review(self):
        from UI.model.feature_graph import resolve_parameters

        trim = toroidal_trim(side(torus()))
        prepared = []
        preview = []
        dialog = ToroidalPatchDialog(lambda args, results: (prepared.append((args, results)) or object(), (), ''),
                                     'in', 'Ring', trim, preview.append, lambda _: None, sector=True,
                                     variables=resolve_parameters({'sweep': '1.5 rad'}, quantities=True))
        self.addCleanup(dialog.deleteLater)
        self.assertTrue(dialog.fields['u_sweep'].apply_input('sweep'))
        self.assertTrue(dialog.fields['v_start'].apply_input('45 deg'))
        self.assertFalse(dialog.fields['v_sweep'].apply_input('2 mm'))
        dialog.reject()
        self.assertFalse(prepared)
        self.assertFalse(preview)
        self.assertTrue(dialog.update_preview())
        saved, actual = prepared[-1]
        self.assertEqual(saved['u_sweep'], 'sweep')
        self.assertAlmostEqual(actual['u_sweep'], math.degrees(1.5), delta=1.e-6)

    def test_extension_bad_unit_clears_previous_candidate_and_no_silent_number_coercion(self):
        trim = toroidal_trim(side(torus(sweep=180.)))
        after = []
        dialog = ToroidalPatchDialog(lambda args, _results: (args, (), ''), 'in', 'Band', trim,
                                     after.append, lambda _: None, initial={'u_end': 25.4})
        self.addCleanup(dialog.deleteLater)
        self.assertTrue(dialog.update_preview())
        self.assertAlmostEqual(dialog.candidate['extensions']['u_end'], 25.4)
        field = dialog.fields['u_end']
        field.lineEdit().setText('−1 in')
        field.lineEdit().textEdited.emit('−1 in')
        self.assertFalse(dialog.update_preview())
        self.assertIsNone(dialog.candidate)
        self.assertIsNone(after[-1])


class ToroidalSubdivisionTest(unittest.TestCase):
    def test_torus_subdivision_covers_disjoint_ranges_and_preserves_sum_area(self):
        from UI.model.toroidal_subdivision import subdivide_toroidal_surface

        for partial in (False, True):
            graph, stock, skin, _ = traced_torus(partial=partial)
            divided = subdivide_toroidal_surface(graph, skin.id, 3, 2)
            self.assertEqual(len(divided.sectors), 6)
            self.assertIs(divided.graph.latest_solid, graph.latest_solid)
            self.assertEqual(divided.graph.body_names[stock.id], graph.body_names[stock.id])
            self.assertIs(divided.graph.results[skin.id], graph.results[skin.id])
            parent = toroidal_trim(graph.results[skin.id].face)
            self.assertAlmostEqual(sum(x.face.area for x in divided.sectors), graph.results[skin.id].face.area)
            for step, patch in zip(divided.features, divided.sectors, strict=True):
                self.assertEqual(step.kind, TORUS_SECTOR_KIND)
                self.assertEqual(step.input_id, skin.id)
                trim = toroidal_trim(patch.face)
                self.assertAlmostEqual(trim.u_span, parent.u_span / 3.)
                self.assertAlmostEqual(trim.v_span, parent.v_span / 2.)
            changed = divided.graph.with_suppression([skin.id], True)
            self.assertTrue(all(step.id in changed.blocked for step in divided.features))

    def test_subdivision_limits_number_and_never_returns_partial_state(self):
        from UI.model.toroidal_subdivision import subdivide_toroidal_surface

        graph, _, skin, _ = traced_torus()
        for wrong in ((1, 1), (0, 5), (8, 3), (1, 9), (True, 3), (2., 3)):
            with self.subTest(wrong=wrong), self.assertRaises(ValueError):
                subdivide_toroidal_surface(graph, skin.id, *wrong)
        self.assertEqual(len(graph.features), 2)

    def test_subdivision_browser_review_one_undo_distinct_sectors_and_no_preview_residue(self):
        from UI.main.toroidal_subdivision_dialog import ToroidalSubdivisionDialog
        from test_zz_round_surface_walls import RoundSurfaceViewportTest

        RoundSurfaceViewportTest.setUpClass()
        fixture = RoundSurfaceViewportTest()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        graph, _, skin, _ = traced_torus()
        fixture.install(graph)

        def review(dialog):
            self.assertTrue(dialog.property('anchorUnderCube'))
            dialog.ring.setValue(8)
            dialog.tube.setValue(8)
            self.assertFalse(dialog.update_preview())
            dialog.ring.setValue(3)
            dialog.tube.setValue(2)
            self.assertTrue(dialog.update_preview(), dialog.status.text())
            actors = [actor for name, actor in fixture.plotter.actors.items() if name.startswith('toroidal-sector-tile')]
            self.assertEqual(len(actors), 6)
            self.assertTrue(all(not actor.GetPickable() and not actor.GetUseBounds()
                                and actor.GetProperty().GetOpacity() == 1. for actor in actors))
            self.assertIs(fixture.manager.parametric_graph, graph)
            dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).click()
            return dialog.result()

        with patch.object(ToroidalSubdivisionDialog, 'exec', review):
            self.assertTrue(fixture.owner.open_toroidal_subdivision(surface_id=skin.id))
        self.assertEqual(len(fixture.manager.graph_undo), 1)
        self.assertEqual(len(fixture.manager.parametric_graph.features), len(graph.features) + 6)
        self.assertFalse(any(name.startswith('toroidal-sector-tile') for name in fixture.plotter.actors))
        self.assertTrue(fixture.manager.undo_solid())
        self.assertEqual(fixture.manager.parametric_graph.to_data(), graph.to_data())
