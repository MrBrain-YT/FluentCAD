"""One exact projected rim can serve as a live circular Pipe rail."""
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad

import test_sketch_redefine_cylinder_spline_rims as receiver_fixture
from test_sketch_spline_sector_side_rim import changed_source
from UI.model.feature_graph import Feature
from UI.model.sketch_pipe import (
    CYLINDER_SPLINE_RIM_PIPE, CYLINDER_SPLINE_RIM_PIPE_ARCHIVE, cylinder_spline_rim_pipe_candidates, pipe_input_edges,
)
from UI.model.sketch_redefine_plane import redefine_sketch_plane
from UI.model.snapshot import load_snapshot, save_snapshot


def layout(*, reverse=False, both=False):
    changes = {'first': 331., **({'last': 72.} if both else {})}
    graph, stock, source, receiver, datum, raised, _, record, geometry = receiver_fixture.layout(
        receiver_fixture.sector_fixture.fixture, **changes)
    name, arc = geometry.edges[0]
    params = {'path': [[receiver.id, 'derived:' + name]], CYLINDER_SPLINE_RIM_PIPE: record['direction_mode'],
              'base_id': stock.id, 'size': .4, 'reverse': reverse}
    return graph, stock, source, receiver, datum, raised, name, arc, params


class CylinderSplineRimPipeTest(TestCase):
    def test_world_tube_original_stock_and_directed_arc_survive_redefine(self):
        for reverse in (False, True):
            with self.subTest(reverse=reverse):
                bare, stock, _, receiver, datum, raised, name, arc, params = layout(reverse=reverse, both=True)
                pipe = Feature.create('Live sector rim tube', 'pipe', params, receiver.id)
                graph = bare.inserting(len(bare.features), [pipe])
                baseline = graph.to_data()
                edge, = pipe_input_edges(params, graph.results, graph.body_names)
                self.assertEqual(edge.geom_type, cad.GeomType.CIRCLE)
                self.assertLess((edge.position_at(0) - arc.position_at(int(reverse))).length, 1.e-7)
                old_stock, old_tube = graph.results[pipe.id].solids()
                self.assertAlmostEqual(old_tube.volume, math.pi * .2**2 * arc.length, places=7)
                for target in (datum, raised):
                    plan = redefine_sketch_plane(graph, receiver.id, target.id, allow_reorient=True)
                    self.assertEqual(plan.fixed_live_curves, (name,))
                    self.assertEqual(plan.fixed_pipes, (pipe.name,))
                    self.assertEqual(plan.graph.feature_step(pipe.id), pipe)
                    new_stock, new_tube = plan.graph.results[pipe.id].solids()
                    self.assertTrue(new_stock.is_same(plan.graph.results[stock.id].solids()[0]))
                    self.assertAlmostEqual(new_stock.volume, old_stock.volume, places=8)
                    self.assertAlmostEqual(new_tube.volume, old_tube.volume, places=8)
                    self.assertLess((new_tube.center() - old_tube.center()).length, 1.e-7)
                    self.assertEqual(graph.body_names[pipe.id], plan.graph.body_names[pipe.id])
                self.assertEqual(graph.to_data(), baseline)

    def test_valid_edit_is_live_and_wrong_recipe_or_diameter_is_refused(self):
        bare, _, source, receiver, datum, _, name, _, params = layout()
        pipe = Feature.create('Cylinder rim tube', 'pipe', params, receiver.id)
        graph = bare.inserting(len(bare.features), [pipe])
        changed = redefine_sketch_plane(graph, receiver.id, datum.id, allow_reorient=True).graph
        old_tube = changed.results[pipe.id].solids()[-1]
        changed_source(changed, source, last=53.)
        self.assertGreater(changed.results[pipe.id].solids()[-1].volume, old_tube.volume)
        baseline = changed.to_data()
        with self.assertRaisesRegex(ValueError, 'Restore the original live cylindrical rim recipe'):
            changed_source(changed, source, first=351.)
        self.assertEqual(changed.to_data(), baseline)
        for override, reason in (({'size': 10.}, 'smaller than twice'), ({'section': 'square'}, 'Circular and New Body'),
                                 ({'operation': 'cut'}, 'Circular and New Body')):
            with self.subTest(override=override), self.assertRaisesRegex(ValueError, reason):
                changed.edit(pipe.id, parameters={**params, **override})
        self.assertIn((receiver.id, 'derived:' + name),
                      cylinder_spline_rim_pipe_candidates(receiver.id, changed.results[receiver.id]))

    def test_cached_geometry_cannot_supply_a_pipe_and_marker_is_archive_gated(self):
        bare, _, source, receiver, _, _, _, _, params = layout()
        changed_source(bare, source, first=351.)
        self.assertTrue(bare.results[receiver.id].linked_edges)
        self.assertFalse(cylinder_spline_rim_pipe_candidates(receiver.id, bare.results[receiver.id]))
        with self.assertRaisesRegex(ValueError, 'Restore the original live cylindrical rim recipe'):
            pipe_input_edges(params, bare.results, bare.body_names)
        changed_source(bare, source, first=331.)
        pipe = Feature.create('Cylinder rim tube', 'pipe', params, receiver.id)
        graph = bare.inserting(len(bare.features), [pipe])
        with TemporaryDirectory() as work:
            snapshot = Path(work, 'Exact cylindrical rim Pipe.fcad')
            save_snapshot(snapshot, graph.latest_solid, [], [], feature_graph=graph)
            opened = load_snapshot(snapshot, include_feature_graph=True)[-1]
            self.assertEqual(opened.feature_step(pipe.id), pipe)
            self.assertAlmostEqual(opened.results[pipe.id].volume, graph.results[pipe.id].volume, places=7)
            with ZipFile(snapshot) as archive:
                files = {path: archive.read(path) for path in archive.namelist()}
            manifest = json.loads(files['manifest.json'])
            self.assertEqual(manifest['version'], CYLINDER_SPLINE_RIM_PIPE_ARCHIVE)
            manifest['version'] -= 1
            files['manifest.json'] = json.dumps(manifest)
            downgraded = Path(work, 'Downgraded cylinder rim Pipe.fcad')
            with ZipFile(downgraded, 'w') as archive:
                for path, data in files.items():
                    archive.writestr(path, data)
            with self.assertRaisesRegex(ValueError, 'Unsupported surface projection archive data'):
                load_snapshot(downgraded, include_feature_graph=True)

    def test_native_russian_path_selection_preview_apply_and_one_undo(self):
        from PySide6 import QtWidgets
        import test_sketch_scene_constraints as viewport_fixture
        from UI.main.pipe_dialog import PipeDialog
        from UI.main.shell_language import ShellLanguage

        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, _, _, receiver, _, _, _, _, params = layout(both=True)
        manager, _ = viewport_fixture.SketchSceneConstraintsTest.viewport(self, receiver, graph)
        manager.sketch_editing = False
        manager.history_edit_id = None
        owner = type('Host', (), {'window': QtWidgets.QWidget()})()
        self.addCleanup(owner.window.deleteLater)
        language = ShellLanguage(owner)
        language.locale = 'Russian'
        baseline = graph.to_data()
        for commit in (False, True):
            panel = PipeDialog(manager, owner.window, translate=language.text)
            self.addCleanup(viewport_fixture.dispose_viewport_test_widget, panel)
            panel.path_mode.setCurrentIndex(panel.path_mode.findData('sketch'))
            panel.sketch.setCurrentIndex(panel.sketch.findData(receiver.id))
            path_index = panel.section_path.findData(params['path'])
            self.assertGreater(path_index, 0)
            panel.section_path.setCurrentIndex(path_index)
            self.assertIn('Открытая дуга кромки цилиндра', panel.section_path.currentText())
            panel.size.setValue(10.)
            panel.refresh()
            self.assertFalse(panel.ok.isEnabled())
            self.assertIn('меньше удвоенного радиуса', panel.message.text())
            panel.size.setValue(.4)
            panel.reverse.setChecked(True)
            panel.refresh()
            self.assertTrue(panel.ok.isEnabled(), panel.message.text())
            self.assertFalse(panel.expand_tangent.isEnabled())
            self.assertEqual(panel.feature.parameters[CYLINDER_SPLINE_RIM_PIPE], params[CYLINDER_SPLINE_RIM_PIPE])
            self.assertEqual(manager.parametric_graph.to_data(), baseline)
            if commit:
                accepted = panel.feature.id
                panel.ok.click()
                self.assertEqual(panel.result(), QtWidgets.QDialog.Accepted)
                manager.install_parametric_graph(panel.candidate)
            else:
                panel.reject()
        self.assertIn(accepted, manager.parametric_graph.results)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), baseline)
