"""Explicit analytical edge extensions are reviewed, pinned and undoable."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

import build123d as cad
from PySide6 import QtCore, QtWidgets

from UI.model.extended_line_point import EXTENDED_LINE_POINT_ARCHIVE, POINT_EXTENDED_LINES, review_extended_lines
from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.geometry_references import make_reference
from UI.model.joint_edge_intersection import finite_edge_intersection
from UI.model.snapshot import load_snapshot, save_snapshot


def line(a, b):
    return cad.Edge.make_line(cad.Vector(a), cad.Vector(b))


def spokes():
    return (line((-2., 0., 0.), (-1., 0., 0.)), line((3., 2., 0.), (3., 3., 0.)))


def two_solids():
    rail = Feature.create('Finite horizontal edge', 'primitive', {
        'type': 'box', 'dimensions': [1., 1., 1.], 'position': [-1.5, .5, -.5],
    })
    guide = Feature.create('Finite upright edge', 'primitive', {
        'type': 'box', 'dimensions': [1., 1., 1.], 'position': ['anchor + 0.5', 2.5, -.5],
    }, rail.id)
    graph = FeatureGraph([rail, guide], {'anchor': 3.})
    edges = list(graph.latest_solid.edges())
    one = next(i for i, edge in enumerate(edges) if (edge.center() - cad.Vector(-1.5, 0., 0.)).length < 1.e-8)
    two = next(i for i, edge in enumerate(edges) if (edge.center() - cad.Vector(3., 2.5, 0.)).length < 1.e-8)
    return graph, guide.id, (one, two)


class ExtendedStraightGeometryTest(unittest.TestCase):
    def test_both_extensions_are_explicit_and_follow_reversed_edges_and_rotated_frame(self):
        first, second = spokes()
        with self.assertRaisesRegex(ValueError, 'Only the extensions'):
            finite_edge_intersection(first, second)
        review = review_extended_lines(first, second)
        self.assertAlmostEqual(review.edges[0].travel, 4.)
        self.assertAlmostEqual(review.edges[1].travel, -2.)
        for flags in ([False, True], [True, False], [False, False]):
            with self.subTest(flags=flags), self.assertRaisesRegex(ValueError, 'every edge'):
                review.authorize(flags)
        self.assertEqual(tuple(review.authorize([True, True])), (3., 0., 0.))
        reverse = review_extended_lines(second.reversed(), first.reversed())
        self.assertEqual(tuple(reverse.authorize((True, True))), (3., 0., 0.))
        self.assertAlmostEqual(abs(reverse.edges[0].travel), 2.)
        self.assertAlmostEqual(abs(reverse.edges[1].travel), 4.)
        pose = cad.Pos(7., 13., -9.) * cad.Rot(23., -48., 66.)
        moved = review_extended_lines(first.moved(pose), second.moved(pose))
        target = cad.Vertex(3., 0., 0.).moved(pose).center()
        self.assertLess((moved.authorize([True, True]) - target).length, 1.e-8)

    def test_exact_finite_edge_and_extension_keep_independent_meanings(self):
        first = line((-2., 0., 0.), (4., 0., 0.))
        second = spokes()[1]
        review = review_extended_lines(first, second)
        self.assertEqual(review.edges[0].travel, 0.)
        self.assertEqual(tuple(review.authorize([False, True])), (3., 0., 0.))
        perpendicular = line((3., -2., 0.), (3., 2., 0.))
        self.assertEqual(tuple(finite_edge_intersection(first, perpendicular)), (3., 0., 0.))
        with self.assertRaisesRegex(ValueError, 'already meet'):
            review_extended_lines(first, perpendicular).authorize([True, True])
        with self.assertRaisesRegex(ValueError, 'independently'):
            review.authorize([1, 0])

    def test_skew_near_parallel_circular_and_out_of_bound_edges_are_not_extended(self):
        first = spokes()[0]
        for edge, message in (
            (line((3., 2., .002), (3., 3., .002)), 'skew'),
            (line((0., 1., 0.), (9., 1.00001, 0.)), 'angle'),
            (line((2.e6, 2., 0.), (2.e6, 3., 0.)), 'supported range'),
            (cad.Edge.make_circle(3.), 'straight model edges'),
        ):
            with self.subTest(edge=edge), self.assertRaisesRegex(ValueError, message):
                review_extended_lines(first, edge)
        with self.assertRaisesRegex(ValueError, 'distinct'):
            review_extended_lines(first, first)


class ExtendedStraightHistoryTest(unittest.TestCase):
    def test_same_native_edge_id_recomputes_archive_and_flags_cannot_be_forged(self):
        graph, source, indices = two_solids()
        refs = [make_reference(source, graph.latest_solid, 'edge', index,
                               graph.body_names[source], body_frame=True) for index in indices]
        self.assertNotEqual(refs[0]['body_id'], refs[1]['body_id'])
        forged = Feature.create('Unpinned', 'datum_point', {
            'method': POINT_EXTENDED_LINES, 'references': refs, 'extend_edges': [True, True],
        })
        with self.assertRaisesRegex(ValueError, 'pinned finite'):
            graph.inserting(len(graph.features), [forged])
        refs = [{**ref, 'track_survivors': False} for ref in refs]
        record = Feature.create('Selected extensions', 'datum_point', {
            'method': POINT_EXTENDED_LINES, 'references': refs, 'extend_edges': [True, True],
        })
        graph = graph.inserting(len(graph.features), [record])
        self.assertEqual(feature_dependencies(record), {source})
        self.assertEqual(tuple(graph.results[record.id]), (3., 0., 0.))
        with TemporaryDirectory() as work:
            snapshot = Path(work, 'Straight edge extensions.fcad')
            save_snapshot(snapshot, graph.latest_solid, [], [], feature_graph=graph)
            reopened = load_snapshot(snapshot, include_feature_graph=True)[-1]
            self.assertEqual(reopened.to_data(), graph.to_data())
            reopened.set_parameters({'anchor': 5.})
            self.assertEqual(tuple(reopened.results[record.id]), (5., 0., 0.))
            with ZipFile(snapshot) as old:
                saved = {name: old.read(name) for name in old.namelist()}
            manifest = json.loads(saved['manifest.json'])
            self.assertEqual(manifest['version'], EXTENDED_LINE_POINT_ARCHIVE)
            manifest['version'] -= 1
            saved['manifest.json'] = json.dumps(manifest)
            with ZipFile(snapshot, 'w') as archive:
                for name, value in saved.items():
                    archive.writestr(name, value)
            with self.assertRaisesRegex(ValueError, 'extended straight-edge point archive'):
                load_snapshot(snapshot)

    def test_preselected_native_edges_drive_russian_panel_cancel_commit_and_single_undo(self):
        import pyvista as pv
        from UI.main.content import LayoutManager
        from UI.main.extended_line_point_dialog import ExtendedLinePointDialog
        from UI.main.panel_inputs import PanelInputs
        from UI.main.shell_language import ShellLanguage
        from UI.model.ActionManager import ActionManager

        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, _, indices = two_solids()
        plotter = pv.Plotter(off_screen=True, window_size=(600, 450))
        self.addCleanup(plotter.close)
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(owner.window.close)
        owner.operation_panel = QtWidgets.QWidget(owner.window)
        dock = QtWidgets.QVBoxLayout(owner.operation_panel)
        owner.operation_title = QtWidgets.QToolButton(owner.operation_panel)
        owner.operation_title.setCheckable(True)
        dock.addWidget(owner.operation_title)
        owner.operation_scroll = QtWidgets.QScrollArea(owner.operation_panel)
        owner.operation_content = QtWidgets.QWidget()
        QtWidgets.QVBoxLayout(owner.operation_content)
        owner.operation_scroll.setWidget(owner.operation_content)
        dock.addWidget(owner.operation_scroll)
        owner.window.setCentralWidget(owner.operation_panel)
        owner.operation_panel.hide()
        owner.window.show()
        owner.sync_cube_navigation = lambda: None
        owner.panel_inputs = PanelInputs(owner)
        owner.shell_language = ShellLanguage(owner)
        owner.shell_language.locale = 'Russian'
        owner.action_manager = manager = ActionManager(plotter)
        manager.timeline_callback = lambda: None
        owner.report_status = lambda text: None
        manager.install_parametric_graph(graph, reset_history=True)
        manager.selected_edge_indices = set(indices)
        before = manager.parametric_graph.to_data()

        def run(dialog, *, confirm):
            self.assertIsInstance(dialog, ExtendedLinePointDialog)
            self.assertTrue(dialog.property('anchorUnderCube'))
            self.assertIs(dialog.parentWidget(), owner.operation_content)
            self.assertEqual(dialog.windowTitle(), 'Пересечение продолжений рёбер')
            self.assertEqual(manager.selected_edge_indices, set(indices))
            self.assertTrue(manager.interaction_locked)
            self.assertFalse(dialog.ok.isEnabled())
            self.assertEqual(len(dialog.actors), 2)
            self.assertEqual({row.text() for row in dialog.rows},
                             {'Нужное продолжение: 4 mm', 'Нужное продолжение: 2 mm'})
            dialog.enabled_edges[0].click()
            self.assertFalse(dialog.ok.isEnabled())
            dialog.enabled_edges[1].click()
            self.assertTrue(dialog.ok.isEnabled(), dialog.message.text())
            self.assertEqual(len(dialog.actors), 5)
            self.assertEqual(manager.parametric_graph.to_data(), before)
            self.assertFalse(manager.graph_undo)
            if confirm:
                dialog.ok.click()
            else:
                dialog.reject()
            self.assertFalse(dialog.actors)
            return dialog.result()

        def open_and_drive(confirm):
            errors = []

            def drive():
                dialog = owner.panel_inputs.active_dialog
                try:
                    run(dialog, confirm=confirm)
                except BaseException as exc:
                    errors.append(exc)
                    if dialog is not None:
                        dialog.reject()

            QtCore.QTimer.singleShot(0, drive)
            applied = owner.open_extended_line_point()
            if errors:
                raise errors[0]
            self.assertTrue(owner.operation_panel.isHidden())
            return applied

        self.assertFalse(open_and_drive(False))
        self.assertEqual(manager.selected_edge_indices, set(indices))
        self.assertEqual(manager.parametric_graph.to_data(), before)
        self.assertFalse(manager.interaction_locked)
        self.assertTrue(open_and_drive(True))
        feature = manager.parametric_graph.features[-1]
        self.assertEqual(feature.parameters['method'], POINT_EXTENDED_LINES)
        self.assertEqual(tuple(manager.parametric_graph.results[feature.id]), (3., 0., 0.))
        self.assertEqual(len(manager.graph_undo), 1)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), before)
        self.assertTrue(manager.redo_solid())
        self.assertEqual(tuple(manager.parametric_graph.results[feature.id]), (3., 0., 0.))


if __name__ == '__main__':
    unittest.main()
