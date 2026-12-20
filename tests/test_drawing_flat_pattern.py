"""A linked drawing of a saved development, without changing its folded source."""
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch
from xml.etree import ElementTree as ET

from PySide6 import QtCore, QtWidgets

from UI.main.drawing_flat_pattern import (FlatDrawingDialog, new_flat_pattern_drawing,
                                           update_flat_pattern_drawing)
from UI.main.drawing_sheet_dialog import DrawingSheetDialog, open_drawing_sheet, sheet_svg
from UI.model.drawing_flat_pattern import (FLAT_DRAWING_KIND, FlatDrawingSource, flat_drawing_arguments,
                                           flat_drawing_svg, read_flat_drawing_source, rebuild_flat_drawing)
from UI.model.drawing_svg import NS
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.sheet_flat_pattern import SHEET_FLAT_PATTERN_KIND, FlatPattern, flat_pattern_parameters
from UI.model.snapshot import load_snapshot, save_snapshot
from test_sheet_base_flange import archive_version
from test_sheet_bend_relief import StraightBendReliefDockTests as _Fixture
from test_sheet_flat_pattern import bent


def source_design():
    graph, edge = bent('x-max')
    flat = Feature.create('Blank A', SHEET_FLAT_PATTERN_KIND, flat_pattern_parameters(.4, True, True), edge.id)
    return graph.inserting(len(graph.features), [flat]), flat


def save_design(path, graph):
    save_snapshot(path, graph.latest_solid, [], [], feature_graph=graph)


class LinkedFlatDrawingModelTest(unittest.TestCase):
    def test_roundtrip_pinned_paper_even_after_source_disappears_or_changes(self):
        graph, pattern = source_design()
        with TemporaryDirectory() as loc:
            source = Path(loc, 'source.fcad')
            target = Path(loc, 'flat-drawing.fcad')
            save_design(source, graph)
            original = source.read_bytes()
            ref = read_flat_drawing_source(source)
            args = flat_drawing_arguments(ref, pattern.id, '1:2')
            step = Feature.create('Flat View', FLAT_DRAWING_KIND, args)
            blank = FeatureGraph()
            drawing = blank.inserting(0, (step,))
            view = drawing.results[step.id]
            self.assertIsNone(drawing.latest_solid)
            self.assertEqual(len(view.guides), 1)
            g = graph.results[pattern.id]
            self.assertAlmostEqual(view.bounds[1] - view.bounds[0], g.length)
            self.assertEqual(view.paper_factor, .5)
            self.assertEqual(source.read_bytes(), original)
            image = sheet_svg(drawing, step.id)
            self.assertNotIn(str(source).encode(), image)
            svg = ET.fromstring(image)
            self.assertEqual((svg.get('width'), svg.get('height')), ('297mm', '210mm'))
            self.assertEqual(len(svg.findall(".//s:g[@id='flat-bend-centers']/s:g/s:path", NS)), 1)
            self.assertEqual(len(svg.findall(".//s:g[@id='flat-bend-extents']/s:path", NS)), 2)
            save_snapshot(target, None, [], [], feature_graph=drawing,
                          graph_history={'undo': [blank.to_data()], 'redo': []})
            self.assertEqual(archive_version(target), 216)
            with self.assertRaisesRegex(ValueError, 'not another drawing'):
                read_flat_drawing_source(target)

            graph.set_parameters({**graph.parameters, 'straight': 28.})
            save_design(source, graph)
            edited = read_flat_drawing_source(source)
            new_args = flat_drawing_arguments(edited, pattern.id, '1:2')
            self.assertNotEqual(args['revision'], new_args['revision'])
            new_graph = drawing.replacing(replace(step, parameters=new_args))
            self.assertNotEqual(sheet_svg(new_graph, step.id), image)
            source.unlink()
            _, _, _, loaded, history = load_snapshot(target, include_feature_graph=True, include_graph_history=True)
            self.assertEqual(history['undo'], [blank.to_data()])
            self.assertEqual(loaded.to_data(), drawing.to_data())
            self.assertEqual(sheet_svg(loaded, step.id), image)

    def test_portable_package_retains_the_exact_saved_development_source(self):
        from UI.model.portable_project import export_package, review_export, review_import, unpack_package, validate_pin

        graph, pattern = source_design()
        with TemporaryDirectory() as loc:
            parent = Path(loc).resolve()
            source = parent / 'source plate.fcad'
            drawing_file = parent / 'drawing.fcad'
            save_design(source, graph)
            original = source.read_bytes()
            reference = read_flat_drawing_source(source)
            step = Feature.create('Flat view', FLAT_DRAWING_KIND,
                                  flat_drawing_arguments(reference, pattern.id, '1:2'))
            drawing = FeatureGraph([step])
            save_design(drawing_file, drawing)
            review = review_export(drawing_file)
            pin, = review.pins
            self.assertEqual((pin.name, pin.digest), (source.name, reference.revision))
            package = export_package(review, {pin: (source, validate_pin(source, pin))}, parent / 'Drawing.fcadpack')
            source.unlink()
            restored = unpack_package(review_import(package), parent)
            self.assertEqual((restored.parent / 'Sources' / pin.digest / pin.name).read_bytes(), original)
            _, _, _, loaded = load_snapshot(restored, include_feature_graph=True)
            self.assertEqual(sheet_svg(loaded, step.id), sheet_svg(drawing, step.id))
            self.assertFalse(source.exists())

    def test_round_relief_obround_circular_and_rectangular_holes_have_exact_vector_layers(self):
        _, step = source_design()
        pattern = FlatPattern(40., 24., 7., 13., 'negative', (1.5, 2.), True,
                              ((12., 7., 2.),), ((22., 14., 6., 3., 25.),), ((10., 17., 8., 3., 10.),))
        data = FlatDrawingSource('plate.fcad', '1' * 64, 'irrelevant', {step.id: (step, pattern)})
        args = flat_drawing_arguments(data, step.id, '1:1')
        view = rebuild_flat_drawing(args)
        tree = ET.fromstring(flat_drawing_svg(view))
        rim = tree.find(".//s:g[@id='flat-outline']/s:path", NS)
        self.assertEqual(rim.get('d').count(' A '), 2)
        self.assertIn('A 1.5 1.5', rim.get('d'))
        hole = tree.find(".//s:g[@id='flat-cutouts']/s:circle", NS)
        self.assertEqual(hole.get('r'), '2')
        rect, slot = tree.findall(".//s:g[@id='flat-cutouts']/s:path", NS)
        self.assertTrue(rect.get('d').endswith(' Z'))
        self.assertNotIn(' A ', rect.get('d'))
        self.assertEqual(slot.get('d').count(' A '), 2)
        self.assertEqual([int(el.get('data-direction') == 'negative')
                          for el in tree.findall(".//s:g[@id='flat-bend-centers']/s:g", NS)], [1])
        no_guides = ET.fromstring(flat_drawing_svg(rebuild_flat_drawing({**args, 'centerline': False, 'extents': False})))
        self.assertFalse(no_guides.findall(".//s:g[@id='flat-bend-extents']/s:path", NS))
        self.assertEqual(no_guides.find(".//s:g[@id='flat-outline']/s:path", NS).get('d'), rim.get('d'))

    def test_bad_geometry_revision_name_or_scale_fails_closed(self):
        graph, step = source_design()
        ref = FlatDrawingSource('plate.fcad', 'a' * 64, 'unused', {step.id: (step, graph.results[step.id])})
        args = flat_drawing_arguments(ref, step.id, '1:1')
        outline = args['geometry']['outline']
        for field, corrupt in (
                ('outline', [[0, 0], [1, 0], [float('nan'), 2]]),
                ('outline', [outline[0], *outline]),
                ('arcs', [[122, [1, 2]]]),
                ('guides', [['positive', [[2, 2], [2, 2]], [[3, 3], [3, 4]], [[4, 4], [4, 5]]]]),
                ('slots', [[3, 4, 2, 6, 0]])):
            with self.subTest(field=field), self.assertRaises(ValueError):
                rebuild_flat_drawing({**args, 'geometry': {**args['geometry'], field: corrupt}})
        for field, value in (('revision', 'bad'), ('basename', '../source.fcad'), ('extents', 1), ('scale', '7:3')):
            with self.subTest(field=field), self.assertRaises(ValueError):
                rebuild_flat_drawing({**args, field: value})
        with self.assertRaisesRegex(ValueError, 'does not fit'):
            rebuild_flat_drawing({**args, 'scale': '5:1'})


class LinkedFlatDrawingDockTest(unittest.TestCase):
    _hosted_owner = _Fixture._hosted_owner

    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_review_create_update_stale_cancel_and_read_only_sheet(self):
        owner = self._hosted_owner()
        owner.documents = Mock(can_switch=Mock(return_value=True), add=Mock(return_value=True))
        manager = owner.action_manager
        graph, pattern = source_design()
        errors = []
        manager.install_parametric_graph(graph, reset_history=True)
        changed = FeatureGraph.from_data(graph.to_data())
        changed.set_parameters({**graph.parameters, 'straight': 26.})
        later = FeatureGraph.from_data(changed.to_data())
        later.set_parameters({**graph.parameters, 'straight': 31.})

        with TemporaryDirectory() as loc:
            source = Path(loc, 'sheet.fcad')
            target = Path(loc, 'drawing.fcad')
            save_design(source, graph)
            original = source.read_bytes()
            owner.documents.current.path = str(source)

            def review(mode, editing=False):
                panel = owner.panel_inputs.active_dialog
                try:
                    self.assertIsInstance(panel, FlatDrawingDialog)
                    self.assertFalse(panel.isWindow())
                    self.assertGreater(owner.operation_panel.y(), owner.navigation_cube.geometry().bottom())
                    self.assertEqual(panel.pattern.currentData(), pattern.id)
                    self.assertEqual(panel.pattern.isEnabled(), not editing)
                    self.assertFalse(panel.ok.isEnabled())
                    panel.preview_button.click()
                    self.assertTrue(panel.ok.isEnabled(), panel.message.text())
                    first = bytes(flat_drawing_svg(rebuild_flat_drawing(panel.reviewed)))
                    panel.centers.setChecked(not panel.centers.isChecked())
                    self.assertIsNone(panel.reviewed)
                    self.assertFalse(panel.ok.isEnabled())
                    panel.preview_button.click()
                    self.assertTrue(panel.ok.isEnabled(), panel.message.text())
                    self.assertNotEqual(first, flat_drawing_svg(rebuild_flat_drawing(panel.reviewed)))
                    if mode == 'stale':
                        save_design(source, later)
                    button = QtWidgets.QDialogButtonBox.Cancel if mode == 'cancel' else QtWidgets.QDialogButtonBox.Ok
                    owner.operation_panel.hosted_buttons[2].button(button).click()
                except BaseException as exc:
                    errors.append(exc)
                    if panel is not None:
                        panel.reject()

            QtCore.QTimer.singleShot(0, lambda: review('cancel'))
            self.assertFalse(new_flat_pattern_drawing(owner))
            QtCore.QTimer.singleShot(0, lambda: review('create'))
            self.assertTrue(new_flat_pattern_drawing(owner), errors)
            self.assertFalse(errors)
            self.assertIs(manager.parametric_graph, graph)
            self.assertEqual(source.read_bytes(), original)
            doc = owner.documents.add.call_args.args[0]
            self.assertIsNone(doc.path)
            self.assertIsNone(doc.state['current'])
            linked = doc.state['graph']
            pinned, = linked.features
            self.assertEqual(pinned.parameters['pattern_id'], pattern.id)
            manager.install_parametric_graph(linked, reset_history=True, allow_empty=True)
            owner.documents.current.path = str(target)
            save_design(source, changed)
            selected = source.read_bytes()

            for choice in ('cancel', 'stale', 'update'):
                with patch.object(QtWidgets.QFileDialog, 'getOpenFileName', return_value=(str(source), '')):
                    QtCore.QTimer.singleShot(0, lambda choice=choice: review(choice, editing=True))
                    changed_ok = update_flat_pattern_drawing(owner)
                self.assertFalse(errors)
                self.assertEqual(changed_ok, choice == 'update')
                if choice != 'update':
                    self.assertIs(manager.parametric_graph, linked)
                    self.assertEqual(len(manager.graph_undo), 0)
                    if choice == 'stale':
                        source.write_bytes(selected)

            after = manager.parametric_graph
            flat = after.results[pinned.id]
            self.assertAlmostEqual(flat.bounds[1] - flat.bounds[0], changed.results[pattern.id].length)
            self.assertEqual(len(manager.graph_undo), 1)
            self.assertIsNone(manager.current_part)
            self.assertEqual(source.read_bytes(), selected)

            def inspect():
                panel = owner.panel_inputs.active_dialog
                try:
                    self.assertIsInstance(panel, DrawingSheetDialog)
                    self.assertFalse(panel.isWindow())
                    self.assertTrue(panel.paper.renderer().isValid(), panel.message.text())
                    panel.zoom.setCurrentIndex(panel.zoom.findData(200))
                    self.assertFalse(panel.scroll.widgetResizable())
                except BaseException as exc:
                    errors.append(exc)
                finally:
                    if panel is not None:
                        panel.reject()

            QtCore.QTimer.singleShot(0, inspect)
            self.assertTrue(open_drawing_sheet(owner))
            self.assertFalse(errors)
            self.assertIs(manager.parametric_graph, after)
            self.assertEqual(len(manager.graph_undo), 1)


del _Fixture
