"""Checked downstream in-place reflection across a stable world or datum plane."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import build123d as cad
from PySide6 import QtWidgets

from UI.main.sketch_redefine_plane_dialog import SketchRedefinePlaneDialog
from UI.model.feature_graph import Feature
from UI.model.geometry_references import make_reference
from UI.model.sketch_reprojected_moves import ReprojectedMirror
from UI.model.snapshot import load_snapshot, save_snapshot
from test_sketch_redefine_downstream_move import reproject
from test_sketch_redefine_downstream_scale import append_scale
from test_sketch_redefine_prism_review import projected_disks
from test_sketch_redefine_circular_stock_draft import stock_graph


def append_mirror(graph, stock, parameters):
    step = Feature.create('Reflect reviewed body', 'mirror', parameters, stock.id)
    return graph.inserting(len(graph.features), [step]), step


class ReprojectedMirrorTest(unittest.TestCase):
    def test_reflection_after_uniform_scale_keeps_two_shapes_and_exact_slot_order(self):
        graph, sketch, target, tool = projected_disks({}, hole=True)
        graph, scale = append_scale(graph, tool, {'factor': 1.2, 'center': [2., 0., 0.]})
        graph, mirror = append_mirror(graph, scale, {'plane': 'YZ', 'offset': 1.5, 'copy': False})
        before = graph.to_data()
        plan = reproject(graph, sketch, target)
        self.assertEqual(graph.to_data(), before)
        review = plan.retained_moves[-1]
        self.assertIsInstance(review, ReprojectedMirror)
        self.assertEqual(review.datum, 'YZ')
        self.assertEqual(review.offset, 1.5)
        self.assertEqual(review.targets, (None, None))
        self.assertEqual(plan.graph.body_names[mirror.id], (None, None))
        for stock, mirrored in zip(plan.graph.results[scale.id].solids(),
                                   plan.graph.latest_solid.solids(), strict=True):
            point = stock.center()
            expected = cad.Vector(3. - point.X, point.Y, point.Z)
            self.assertLess((mirrored.center() - expected).length, 2.e-8)
            self.assertAlmostEqual(mirrored.volume, stock.volume, places=7)
        self.assertGreater(plan.graph.latest_solid.solids()[0].center().X,
                           plan.graph.latest_solid.solids()[1].center().X)

    def test_tilted_datum_and_offset_expression_survive_archive_reload(self):
        graph, sketch, datum, tool = stock_graph()
        graph.set_parameters({**graph.parameters, 'mirrorGap': '1.2 mm'})
        graph, mirror = append_mirror(graph, tool, {
            'mirror_plane': {'kind': 'plane', 'feature_id': datum.id}, 'offset': 'mirrorGap', 'copy': False,
        })
        plan = reproject(graph, sketch, datum)
        self.assertEqual(plan.retained_moves[-1].datum, datum.name)
        self.assertEqual(plan.retained_moves[-1].offset, 1.2)
        self.assertEqual(plan.graph.feature_step(mirror.id), mirror)
        with TemporaryDirectory() as loc:
            file = Path(loc, 'Mirrored tilted taper.fcad')
            save_snapshot(file, plan.graph.latest_solid, [], [], feature_graph=plan.graph)
            reopened = load_snapshot(file, include_feature_graph=True)[-1]
        reopened.set_parameters({**reopened.parameters, 'mirrorGap': '2.7 mm'})
        source = reopened.results[tool.id].solids()[0]
        result = reopened.latest_solid.solids()[0]
        plane = reopened.results[datum.id]
        point = source.center()
        origin = plane.origin + plane.z_dir * 2.7
        expected = point - plane.z_dir * (2. * (point - origin).dot(plane.z_dir))
        self.assertLess((result.center() - expected).length, 2.e-8)
        self.assertEqual(reopened.body_names[mirror.id], graph.body_names[mirror.id])
        self.assertAlmostEqual(source.volume, result.volume)
        self.assertEqual(sum(f.geom_type == cad.GeomType.CONE for f in result.faces()), 1)

    def test_copy_and_source_body_face_are_not_reinterpreted_as_in_place_mirror(self):
        for case in ('default copy', 'explicit copy', 'source face'):
            graph, sketch, target, tool = projected_disks({}, second=False)
            cap = next(i for i, face in enumerate(graph.latest_solid.faces())
                       if face.geom_type == cad.GeomType.PLANE)
            reference = make_reference(tool.id, graph.latest_solid, 'face', cap, graph.body_names[tool.id])
            choices = {
                'default copy': {'plane': 'YZ', 'offset': 2.},
                'explicit copy': {'plane': 'YZ', 'offset': 2., 'copy': True},
                'source face': {'mirror_plane': {'kind': 'face', 'reference': reference}, 'copy': False},
            }
            graph, _ = append_mirror(graph, tool, choices[case])
            before = graph.to_data()
            with self.subTest(case=case), self.assertRaisesRegex(ValueError, 'shares or references'):
                reproject(graph, sketch, target)
            self.assertEqual(graph.to_data(), before)

    def test_dialog_labels_world_plane_offset_in_document_units(self):
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, sketch, target, tool = projected_disks({}, second=False)
        graph, _ = append_mirror(graph, tool, {'plane': 'XZ', 'offset': 25.4, 'copy': False})
        dialog = SketchRedefinePlaneDialog(graph, sketch.id, units='in')
        self.addCleanup(dialog.deleteLater)
        dialog.allow_reorient.setChecked(True)
        dialog.allow_reproject.setChecked(True)
        dialog.plane.setCurrentIndex(dialog.plane.findData(target.id))
        self.assertTrue(dialog.confirm.isEnabled(), dialog.review_label.text())
        self.assertIn('Reflect reviewed body: reflected across XZ, offset +1 in, bodies: 1.',
                      dialog.review_label.text())
