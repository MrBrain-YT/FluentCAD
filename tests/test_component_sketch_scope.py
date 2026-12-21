"""Planar sketches preserve authored occurrence ownership through editing and save."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

import numpy as np
import pyvista as pv
from PySide6 import QtWidgets

from UI.main.model_browser import ModelBrowser
from UI.model.ActionManager import ActionManager
from UI.model.component_sketch_scope import (
    check_component_sketch_commit, read_sketch_scope, sketch_scope_for,
)
from UI.model.feature_graph import Feature, RebuildError, feature_dependencies
from UI.model.snapshot import load_snapshot, save_snapshot
from test_component_contact import assembly


def create_owned_sketch(graph, occurrence):
    plane = Feature.create('Origin plane', 'datum_plane', {})
    sketch = Feature.create('Component circle', 'planar_sketch', {
        **sketch_scope_for(graph, occurrence), 'points': {'o': [0, 0]},
        'entities': [{'type': 'circle', 'center': 'o', 'radius': 4.}],
    }, plane.id)
    return graph.inserting(len(graph.features), [plane, sketch]), sketch


class ComponentSketchModelTest(unittest.TestCase):
    def test_dependency_suppression_and_archive_version_follow_exact_owner(self):
        graph, parts = assembly()
        occurrence = graph.results[parts[0].id].occurrence.identity
        candidate, sketch = create_owned_sketch(graph, occurrence)
        self.assertIn(parts[0].id, feature_dependencies(sketch))
        self.assertEqual(read_sketch_scope(sketch.parameters), (parts[0].id, occurrence))
        self.assertTrue(check_component_sketch_commit(graph, candidate, sketch.id, occurrence))
        moved = Feature.create('Unrelated feature', 'datum_plane', {'origin': [7, 0, 0]})
        batch = candidate.inserting(len(candidate.features), [moved])
        self.assertFalse(check_component_sketch_commit(graph, batch, sketch.id, occurrence))
        broken = candidate.with_suppression([parts[0].id], True)
        self.assertNotIn(sketch.id, broken.results)
        self.assertIn(sketch.id, broken.blocked)
        with TemporaryDirectory() as folder:
            target = Path(folder) / 'Owned sketch.fcad'
            save_snapshot(target, candidate.latest_solid, [], [], feature_graph=candidate)
            with ZipFile(target) as src:
                manifest = json.loads(src.read('manifest.json'))
                self.assertEqual(manifest['version'], 312)
                manifest['version'] = 311
                with ZipFile(Path(folder) / 'downgraded.fcad', 'w') as archive:
                    for name in src.namelist():
                        archive.writestr(name, json.dumps(manifest) if name == 'manifest.json' else src.read(name))
            recovered = load_snapshot(target, include_feature_graph=True)[-1]
            self.assertEqual(recovered.to_data(), candidate.to_data())
            with self.assertRaisesRegex(ValueError, 'component sketch ownership archive version'):
                load_snapshot(Path(folder) / 'downgraded.fcad', include_feature_graph=True)

    def test_scoped_sketch_cannot_transfer_to_an_unrelated_occurrence_by_editing_the_id(self):
        graph, parts = assembly()
        occurrence = graph.results[parts[0].id].occurrence.identity
        candidate, sketch = create_owned_sketch(graph, occurrence)
        with self.assertRaisesRegex(RebuildError, 'original editable component'):
            candidate.edit(sketch.id, parameters={**sketch.parameters,
                'component_scope': {'component': parts[1].id, 'occurrence': occurrence}})


class ComponentSketchViewportTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_new_sketch_from_component_context_groups_and_undoes(self):
        graph, parts = assembly()
        occ = graph.results[parts[0].id].occurrence.identity
        part = graph.latest_solid
        view = pv.Plotter(off_screen=True)
        self.addCleanup(view.close)
        manager = ActionManager(view)
        manager.install_parametric_graph(graph, reset_history=True)
        browser = ModelBrowser()
        self.addCleanup(browser.close)
        manager.timeline_callback = lambda: browser.refresh(manager)
        browser.refresh(manager)
        manager.active_component_occurrence = occ
        manager.activate_sketch_mode(for_component=True)
        self.assertTrue(manager.selecting_sketch_plane)
        manager._start_sketch(np.array([0., 0., 1.]), np.array([0., 0., 4.]))
        draft, identity = manager.new_sketch_candidate(allow_empty=True)
        current = draft.feature_step(identity)
        draft.edit(identity, parameters={**current.parameters, 'points': {'o': [0, 0]},
                                         'entities': [{'type': 'circle', 'center': 'o', 'radius': 2.}]})
        self.assertEqual(read_sketch_scope(draft.feature_step(identity).parameters), (parts[0].id, occ))
        manager.promote_current_sketch(allow_empty=True, draft=(draft, identity))
        manager.finish_history_sketch()
        self.assertIs(manager.current_part, part)
        self.assertEqual(manager.active_component_occurrence, occ)
        self.assertEqual(len(manager.graph_undo), 1)
        item = browser.object_rows['sketch', identity]
        self.assertEqual(item.parent().text(0), 'Sketches')
        self.assertIs(item.parent().parent(), browser.object_rows['component', occ])
        self.assertEqual(browser.groups['Sketches'].childCount(), 0)
        manager.active_component_occurrence = manager.parametric_graph.results[parts[1].id].occurrence.identity
        with self.assertRaisesRegex(ValueError, 'owning component'):
            manager.start_history_sketch(identity)
        manager.active_component_occurrence = None
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), graph.to_data())
        self.assertNotIn(('sketch', identity), browser.object_rows)


if __name__ == '__main__':
    unittest.main()
