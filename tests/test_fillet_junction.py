"""Removing individual patches where a rounded bore meets a rounded edge."""
import unittest
from unittest.mock import patch

import build123d as cad
from PySide6 import QtWidgets

from UI.main.smart_delete import delete_selected_faces
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.fillet_junction import plan_rim_repair
from UI.model.legacy_conversion import encode_body
from UI.model.smart_delete_faces import prepare_face_delete
from UI.model.split_face_review import same_patch_locus


def rounded_bore(seam_angle):
    stock = cad.Box(13, 7, 4.5)
    bore = cad.Cylinder(1.2, 9).rotate(cad.Axis.Z, seam_angle).translate((1.5, 1.47, 0))
    stock = stock - bore
    edge = next(e for e in stock.edges() if e.center().Y > 3.49 and e.center().Z > 2.24)
    rounded = cad.fillet([edge], .7)

    def lip(shape):
        opening = next(e for e in shape.edges() if e.geom_type == cad.GeomType.CIRCLE
                       and e.length > 4 and e.center().Z > 0)
        return cad.fillet([opening], .23)

    return lip(rounded), lip(stock)


def round_index(shape):
    return next(i for i, face in enumerate(shape.faces())
                if face.geom_type == cad.GeomType.CYLINDER and abs(face.radius - .7) < 1.e-7)


class FilletJunctionTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_one_pick_restores_sharp_edge_but_not_the_bore_corner(self):
        from test_smart_delete_faces import SmartDeleteTest

        for angle in (0, 90):
            with self.subTest(seam=angle):
                source, expected = rounded_bore(angle)
                base = Feature.create('Stock', 'frozen_body', {'brep': encode_body(source)})
                graph = FeatureGraph([base])
                viewport = SmartDeleteTest()
                viewport.setUp()
                self.addCleanup(viewport.doCleanups)
                viewport.install(graph)
                manager = viewport.manager
                pick = round_index(manager.current_part)
                viewport.select(pick)
                self.assertTrue(delete_selected_faces(viewport.owner))
                result = manager.parametric_graph
                self.assertEqual(len(result.features[-1].parameters['target_faces']), 1)
                self.assertEqual(result.features[-1].kind, 'delete_face_heal')
                self.assertEqual(len(manager.graph_undo), 1)
                for actual in (manager.current_part, FeatureGraph.from_data(result.to_data()).latest_solid):
                    self.assertTrue(actual.is_valid)
                    self.assertEqual(len(actual.solids()), 1)
                    self.assertAlmostEqual(actual.volume, expected.volume, places=5)
                    self.assertEqual(len(actual.faces()), len(expected.faces()))
                    for face in expected.faces():
                        self.assertTrue(any(same_patch_locus(face, f) for f in actual.faces()))
                self.assertTrue(manager.undo_solid())
                self.assertAlmostEqual(manager.current_part.volume, source.volume, places=5)
                self.assertTrue(manager.redo_solid())
                self.assertAlmostEqual(manager.current_part.volume, expected.volume, places=5)

    def test_partial_rim_never_erases_the_other_sector_or_the_roll(self):
        source, _ = rounded_bore(0)
        faces = tuple(source.faces())
        first, second = [i for i, f in enumerate(faces) if f.geom_type == cad.GeomType.TORUS]
        for ids in ((first,), (second,), (first, second)):
            with self.subTest(count=len(ids)), patch('UI.model.delete_face_heal._heal_one',
                                                     side_effect=AssertionError('unsafe spline extension')):
                result = prepare_face_delete(None, source, ids)
                self.assertTrue(result.is_valid)
                self.assertGreater(result.volume, source.volume)
                for i, face in enumerate(faces):
                    self.assertEqual(any(same_patch_locus(face, f) for f in result.faces()), i not in ids)

    def test_rejects_mixed_selection_and_loss_of_adjacent_torus(self):
        source, _ = rounded_bore(0)
        body = source.solids()[0]
        edge = source.faces()[round_index(source)]
        sector = next(f for f in source.faces() if f.geom_type == cad.GeomType.TORUS)
        with self.assertRaises(ValueError):
            plan_rim_repair(body, [edge, sector])
        plan = plan_rim_repair(body, [edge])
        self.assertEqual(len(plan.restored), 1)
        with self.assertRaises(ValueError):
            plan.restored[0].restored_rim(cad.Box(13, 7, 4.5).faces())


if __name__ == '__main__':
    unittest.main()
