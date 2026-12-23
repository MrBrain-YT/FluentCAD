"""Full/arc revolution, meridian traces and ordered open ruled shells."""

from dataclasses import replace
import json
import math
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from zipfile import ZipFile

import build123d as cad
import pyvista as pv
from PySide6 import QtCore, QtWidgets

from UI.main.extrude_dialog import RevolveDialog
from UI.main.ruled_surface_loft_dialog import RuledSurfaceLoftDialog, open_ruled_surface_loft
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.ruled_surface_loft import RULED_LOFT_KIND, prepare_ruled_loft
from UI.model.sketch_projection_curves import projectable_sketch_curves
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.surface_body import SewnSurfaceBody, SurfaceBody
from test_arc_sweep_surface import model as legacy_arc_model, sweep
from test_planar_patch_surface import _brep
from test_sweep_surface import model as legacy_straight_model, sweep as surface_sweep
from test_revolve_surface import model as legacy_revolve_model, revolve


def axis_y():
    return Feature.create('Y datum', 'datum_axis', {'method': 'two_points', 'references': [
        {'kind': 'coordinates', 'point': [0., 0., 0.]}, {'kind': 'coordinates', 'point': [0., 1., 0.]},
    ]})


def _profiles(*, curved=False, count=4):
    features = []
    sections = []
    for i in range(count):
        plane = Feature.create(f'Plane {i}', 'datum_plane', {'origin': [0., 0., 4. * i], 'normal': [0., 0., 1.]})
        if curved:
            r = 4. + i
            points = {'a': [r, 0.], 'b': [0., r], 'm': [r / math.sqrt(2.), r / math.sqrt(2.)]}
            entities = [{'type': 'arc', 'points': ['a', 'b', 'm'] if i % 2 == 0 else ['b', 'a', 'm']}]
        else:
            points = {'a': [0., i * .4], 'b': [4. + i, i * .4 + (.2 if i == 2 else 0.)]}
            entities = [{'type': 'line', 'points': ['a', 'b'] if i % 2 == 0 else ['b', 'a']}]
        sketch = Feature.create(f'Section {i}', 'planar_sketch', {'points': points, 'entities': entities}, plane.id)
        features.extend((plane, sketch))
        sections.append(sketch)
    graph = FeatureGraph(features)
    picks = tuple((sketch.id, projectable_sketch_curves(graph.results[sketch.id])[0][0]) for sketch in sections)
    return graph, sections, picks


def _write_and_reopen(graph, wanted):
    with tempfile.TemporaryDirectory() as loc:
        filename = Path(loc) / 'extended.fcad'
        save_snapshot(filename, graph.latest_solid, [], [], feature_graph=graph)
        with ZipFile(filename) as archive:
            version = json.loads(archive.read('manifest.json'))['version']
        if version != wanted:
            raise AssertionError(f'expected archive {wanted}, got {version}')
        return load_snapshot(filename, include_feature_graph=True)[-1]


class RevolutionAndMeridianTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    def test_explicit_full_solid_and_partial_dialog_values_remain_independent(self):
        plotter = SimpleNamespace(actors={}, remove_actor=Mock(), render=Mock())
        manager = SimpleNamespace(plotter=plotter, build_revolution=Mock(side_effect=ValueError('numerical fixture')))
        dialog = RevolveDialog(manager, 0)
        def close_revolve():
            dialog.reject()
            dialog.deleteLater()
            QtCore.QCoreApplication.sendPostedEvents(dialog, QtCore.QEvent.DeferredDelete)

        self.addCleanup(close_revolve)
        dialog.angle.setValue(72.)
        dialog.direction.setCurrentIndex(dialog.direction.findData('full'))
        dialog.flush_preview()
        self.assertEqual(dialog.angle.value(), 72.)
        self.assertFalse(dialog.angle.isEnabled())
        self.assertEqual(dialog.effective_angle(), 360.)
        manager.build_revolution.assert_called_with(0, 'horizontal', 360., 'new_body', full_revolution=True)
        dialog.direction.setCurrentIndex(dialog.direction.findData('one'))
        dialog.flush_preview()
        self.assertEqual(dialog.effective_angle(), 72.)
        self.assertTrue(dialog.angle.isEnabled())
        manager.build_revolution.assert_called_with(0, 'horizontal', 72., 'new_body')
        plane = Feature.create('Plane', 'datum_plane', {})
        sketch = Feature.create('Closed', 'planar_sketch', {'entities': [
            {'type': 'line', 'points': [[2,-1], [4,-1], [4,1], [2,1], [2,-1]]}]}, plane.id)
        solid = Feature.create('Full', 'revolve', {'angle': 360., 'sketch_axis': 'vertical', 'full_revolution': True}, sketch.id)
        graph = FeatureGraph([plane, sketch, solid])
        self.assertAlmostEqual(graph.latest_solid.volume, 24. * math.pi)
        self.assertEqual(_write_and_reopen(graph, 221).feature_step(solid.id), solid)
        with self.assertRaisesRegex(ValueError, 'Full Revolve'):
            graph.replacing(replace(solid, parameters=solid.parameters | {'second_angle': 30.}))

    def test_arc_about_parallel_axis_gives_exact_torus_or_sphere_and_full_line_still_allowed(self):
        graph, plane, axis, sketch = legacy_revolve_model()
        full = revolve(graph, axis, sketch, 360.)
        full = replace(full, parameters=full.parameters | {'revolution_mode': 'full'})
        built = graph.inserting(len(graph.features), [full])
        self.assertAlmostEqual(built.results[full.id].face.area, 24. * math.pi)
        self.assertEqual(_write_and_reopen(built, 221).results[full.id].face.geom_type, cad.GeomType.CYLINDER)

        # Quarter meridian circle, centre offset from Y by 6 mm.
        arc = Feature.create('Arc', 'planar_sketch', {
            'points': {'a': [8.,0.], 'b': [6.,2.], 'm': [6.+math.sqrt(2),math.sqrt(2)]},
            'entities': [{'type':'arc','points':['a','b','m']}],
        }, plane.id)
        source = FeatureGraph([plane, axis, arc])
        step = revolve(source, axis, arc, 90.)
        step = replace(step, parameters=step.parameters | {'revolution_mode': 'arc'})
        swept = source.inserting(3, [step])
        face = swept.results[step.id].face
        self.assertEqual(face.geom_type, cad.GeomType.TORUS)
        expected = math.pi / 2. * (6. * math.pi + 4.)
        self.assertAlmostEqual(face.area, expected)
        self.assertIsNone(swept.latest_solid)
        self.assertEqual(_write_and_reopen(swept, 221).results[step.id].face.geom_type, cad.GeomType.TORUS)
        old_arc = source.results[arc.id].projectable_curves[0][1]
        old_bytes = _brep(old_arc)
        with self.assertRaisesRegex(ValueError, 'without touching'):
            swept.replacing(replace(axis, parameters={
                'method': 'two_points', 'references': [{'kind':'coordinates','point':[7.,0.,0.]},
                                                      {'kind':'coordinates','point':[7.,1.,0.]}],
            }))
        self.assertEqual(_brep(old_arc), old_bytes)

    def test_meridian_line_sweep_keeps_start_and_end_trims_for_reversed_arc(self):
        graph, section, guides = legacy_arc_model()
        sloped = replace(section, parameters=section.parameters | {
            'points': {'s': ['radius', 0.], 't': ['radius + 2', 'axial_span']},
        })
        graph = graph.replacing(sloped)
        for guide in guides:
            feature = sweep(graph, sloped, guide)
            feature = replace(feature, parameters=feature.parameters | {'meridian_section': True})
            staged = graph.inserting(len(graph.features), [feature])
            surface = staged.results[feature.id].face
            self.assertEqual(surface.geom_type, cad.GeomType.CONE)
            self.assertAlmostEqual(surface.area, .5 * math.pi * 5. * math.sqrt(13.))
            self.assertIsNone(staged.latest_solid)
            self.assertEqual(_write_and_reopen(staged, 224).feature_step(feature.id), feature)


class SurfacePathFractionTest(unittest.TestCase):
    def test_straight_oblique_fraction_is_linked_and_persists(self):
        root, profile, guide, _alternate = legacy_straight_model()
        root.set_parameters({'rise': '4', 'extent': '.5'})
        base = surface_sweep(root, profile, guide)
        step = replace(base, parameters=base.parameters | {'path_fraction': 'extent'})
        staged = root.inserting(5, [step])
        self.assertAlmostEqual(staged.results[step.id].face.area, 8.)
        self.assertAlmostEqual(staged.results[step.id].face.bounding_box().max.Z, 2.)
        reopened = _write_and_reopen(staged, 226)
        reopened.set_parameters({'rise': '4', 'extent': '.25'})
        self.assertAlmostEqual(reopened.results[step.id].face.area, 4.)
        for invalid in (False, 0., 1.01):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                reopened.replacing(replace(step, parameters=step.parameters | {'path_fraction': invalid}))

    def test_arc_fraction_keeps_section_at_original_start_in_either_path_direction(self):
        graph, section, guides = legacy_arc_model()
        for guide in guides:
            base = sweep(graph, section, guide)
            full = graph.inserting(len(graph.features), [base]).results[base.id].face
            step = replace(base, parameters=base.parameters | {'path_fraction': .25})
            built = graph.inserting(len(graph.features), [step])
            face = built.results[step.id].face
            self.assertEqual(face.geom_type, cad.GeomType.CYLINDER)
            self.assertAlmostEqual(face.area, full.area * .25)
            self.assertEqual(_write_and_reopen(built, 226).feature_step(step.id), step)


class RuledLoftModelTest(unittest.TestCase):
    def test_open_shell_retains_the_original_sections_and_all_seams(self):
        for curved in (False, True):
            with self.subTest(curved=curved):
                root, sections, picks = _profiles(curved=curved)
                raw = [_brep(root.results[sketch.id].projectable_curves[0][1]) for sketch in sections]
                args = prepare_ruled_loft(picks, root.results)
                self.assertEqual([item['reverse'] for item in args['ruled_sections']], [False, True, False, True])
                step = Feature.create('Open loft', RULED_LOFT_KIND, args, sections[0].id)
                built = root.inserting(len(root.features), [step])
                body = built.results[step.id]
                self.assertIsInstance(body, SewnSurfaceBody)
                self.assertIsNone(built.latest_solid)
                self.assertTrue(body.shell.is_valid)
                self.assertEqual(len(body.shell.faces()), 3)
                self.assertEqual(len(body.free_edges), 8)
                self.assertEqual(feature_dependencies(step), {sketch.id for sketch in sections})
                self.assertEqual(raw, [_brep(root.results[sketch.id].projectable_curves[0][1]) for sketch in sections])
                if curved:
                    self.assertTrue(all(face.geom_type == cad.GeomType.CONE for face in body.shell.faces()))
                    self.assertAlmostEqual(body.shell.area, math.pi / 2. * (4.5 + 5.5 + 6.5) * math.sqrt(17.))
                saved = _write_and_reopen(built, 223)
                self.assertEqual(saved.feature_step(step.id), step)
                self.assertIn(step.id, built.with_suppression([sections[1].id], True).blocked)

    def test_loft_span_bookmarks_track_authored_pairs_and_refuse_changed_correspondence(self):
        from UI.model.ModelConverter import b123d_to_pro_mesh
        from UI.model.native_surface_selection import SurfaceDisplaySource
        from UI.model.shell_face_region import OpenShellTopology
        from UI.model.shell_region_bookmark import (LOFT_SHELL_REGION_ARCHIVE, SHELL_REGION_SET_ARCHIVE_VERSION,
                                                     SHELL_REGION_SET_KIND, ShellRegionBookmark)
        from UI.model.surface_body_pattern import SURFACE_PATTERN_KIND

        for curved in (False, True):
            with self.subTest(curved=curved):
                root, sections, picks = _profiles(curved=curved)
                step = Feature.create('Open loft', RULED_LOFT_KIND,
                                      prepare_ruled_loft(picks, root.results), sections[0].id)
                copy = Feature.create('Translated loft', SURFACE_PATTERN_KIND, {
                    'offset': [20., 2., 3.], 'shell_copy': True,
                }, step.id)
                graph = root.inserting(len(root.features), [step, copy])

                def topology(graph, feature):
                    body = graph.results[feature.id]
                    return OpenShellTopology(SurfaceDisplaySource(feature.id, body, None, b123d_to_pro_mesh(body.shell)))

                source = topology(graph, step)
                self.assertFalse(source.can_unstitch)
                body = graph.results[step.id]
                first, middle, last = body.region_face_ids
                self.assertEqual(source.loft_spans, {first: 1, middle: 2, last: 3})
                low, center, high = map(source.face_sources.index, (first, middle, last))
                interior = source.region_from_faces(center, {low, high})
                self.assertEqual(interior.source_face_ids, (middle,))
                self.assertEqual(interior.edges, source.seams)
                prefix = source.region_from_faces(low, {high})
                self.assertEqual(set(prefix.source_face_ids), {first, middle})
                self.assertEqual(len(prefix.edges), 1)
                with self.assertRaisesRegex(ValueError, 'do not touch'):
                    source.region_from_faces(low, {center, high})

                copied = topology(graph, copy)
                chosen = copied.region_from_faces(copied.face_sources.index(middle),
                                                 {copied.face_sources.index(first), copied.face_sources.index(last)})
                bookmark = copied.bookmark(chosen)
                self.assertAlmostEqual(copied.faces[chosen.seed].bounding_box().min.Z, 7., delta=2.e-6)
                with self.assertRaisesRegex(ValueError, 'span references'):
                    ShellRegionBookmark.from_payload({**bookmark.to_payload(), 'faces': [middle, 'old-one']})
                with tempfile.TemporaryDirectory() as loc:
                    path = Path(loc, 'loft-span-region.fcad')
                    downgrade = Path(loc, 'legacy-region.fcad')
                    sets = {'Middle span': [[SHELL_REGION_SET_KIND, bookmark.to_payload()]]}
                    save_snapshot(path, None, [], [], feature_graph=graph, view={'sets': sets})
                    with ZipFile(path) as archive:
                        manifest = json.loads(archive.read('manifest.json'))
                        self.assertEqual(manifest['version'], LOFT_SHELL_REGION_ARCHIVE)
                        manifest['version'] = SHELL_REGION_SET_ARCHIVE_VERSION
                        with ZipFile(downgrade, 'w') as legacy:
                            for name in archive.namelist():
                                legacy.writestr(name, json.dumps(manifest) if name == 'manifest.json' else archive.read(name))
                    with self.assertRaisesRegex(ValueError, 'ruled loft shell selection archive'):
                        load_snapshot(downgrade)
                    _, _, _, loaded, view = load_snapshot(path, include_feature_graph=True, include_view=True)
                recalled = ShellRegionBookmark.from_payload(view['sets']['Middle span'][0][1])
                self.assertEqual(recalled, bookmark)
                original = topology(loaded, copy)
                self.assertEqual(original.restore(recalled).source_face_ids, (middle,))

                lower_plane = loaded.feature_step(sections[1].input_id)
                moved = loaded.replacing(replace(lower_plane, parameters=lower_plane.parameters | {'origin': [0., 0., 3.]}))
                updated = topology(moved, copy)
                result = updated.restore(recalled)
                self.assertEqual(result.source_face_ids, (middle,))
                self.assertAlmostEqual(updated.faces[result.seed].bounding_box().min.Z, 6., delta=2.e-6)
                replaced = loaded.replacing(replace(step, parameters=
                    prepare_ruled_loft((picks[0], picks[2], picks[3]), loaded.results)))
                with self.assertRaisesRegex(ValueError, 'same source faces'):
                    topology(replaced, copy).restore(recalled)

    def test_nonmonotonic_and_ambiguous_boundaries_are_rejected(self):
        root, _sections, picks = _profiles(curved=True)
        with self.assertRaisesRegex(ValueError, 'increasing or decreasing'):
            prepare_ruled_loft((picks[0], picks[2], picks[1]), root.results)
        with self.assertRaisesRegex(ValueError, 'distinct sketches'):
            prepare_ruled_loft((picks[0], picks[0]), root.results)
        # Reversed order of the entire loft is valid and keeps the selected order.
        args = prepare_ruled_loft(picks[::-1], root.results)
        self.assertEqual(args['ruled_sections'][0]['source'], picks[-1][0])
        step = Feature.create('Open loft', RULED_LOFT_KIND, args, picks[-1][0])
        built = root.inserting(len(root.features), [step])
        first = args['ruled_sections'][1]
        forged = dict(args, ruled_sections=[args['ruled_sections'][0], {**first, 'reverse': not first['reverse']},
                                           *args['ruled_sections'][2:]])
        with self.assertRaisesRegex(ValueError, 'reviewed loft correspondence'):
            built.replacing(replace(step, parameters=forged))


class RuledLoftReviewTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_reorder_same_sections_cancel_commit_and_restore(self):
        graph, _sections, picks = _profiles(curved=True, count=3)
        plotter = pv.Plotter(off_screen=True)
        self.addCleanup(plotter.close)
        manager = ActionManager(plotter)
        manager.install_parametric_graph(graph, allow_empty=True, record=False)
        window = QtWidgets.QMainWindow()
        def close_review_window():
            window.close()
            window.deleteLater()
            QtCore.QCoreApplication.sendPostedEvents(window, QtCore.QEvent.DeferredDelete)

        self.addCleanup(close_review_window)
        owner = SimpleNamespace(window=window, action_manager=manager, _direct_model_allowed=lambda: True,
                                documents=SimpleNamespace(current=object()), report_status=Mock())
        plotter.show(auto_close=False)
        def select(dialog):
            for key in picks:
                dialog.choices.setCurrentIndex(dialog.choices.findText(dialog.catalog[key]))
                self.assertTrue(dialog.add_current(), dialog.message.text())
            self.assertTrue(dialog.refresh_preview(), dialog.message.text())
            preview = plotter.actors['ruled-surface-loft-preview']
            self.assertFalse(preview.GetPickable())
            self.assertFalse(preview.GetUseBounds())
            self.assertIs(manager.parametric_graph, graph)

        draft = RuledSurfaceLoftDialog(owner, graph, None, str)
        self.addCleanup(draft.clear)
        select(draft)
        self.assertTrue(draft.move(-1))
        self.assertIsNone(draft.candidate)
        self.assertTrue(draft.move(1))
        self.assertIsNotNone(draft.candidate)
        previous = draft.candidate
        draft.show_preview.click()
        self.assertIs(draft.candidate, previous)
        self.assertNotIn('ruled-surface-loft-preview', plotter.actors)
        self.assertTrue(draft.buttons.button(QtWidgets.QDialogButtonBox.Ok).isEnabled())
        draft.clear_sections.click()
        self.assertEqual(draft.picks(), ())
        self.assertFalse(draft.clear_sections.isEnabled())
        self.assertIsNone(draft.candidate)
        draft.show_preview.click()
        select(draft)
        draft.clear()
        with patch('UI.main.ruled_surface_loft_dialog.run_viewport_tool', return_value=QtWidgets.QDialog.Rejected):
            self.assertFalse(open_ruled_surface_loft(owner))
        self.assertFalse(manager.graph_undo)

        def accept(_owner, dialog):
            select(dialog)
            dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).click()
            return dialog.result()

        with patch('UI.main.ruled_surface_loft_dialog.run_viewport_tool', accept):
            self.assertTrue(open_ruled_surface_loft(owner))
        self.assertEqual(len(manager.graph_undo), 1)
        self.assertIsNone(manager.current_part)
        self.assertNotIn('ruled-surface-loft-preview', plotter.actors)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), graph.to_data())
        self.assertTrue(manager.redo_solid())
        self.assertEqual(manager.parametric_graph.features[-1].kind, RULED_LOFT_KIND)
