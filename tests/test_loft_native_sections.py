"""Planar solid faces as stable, ordered Loft sections without tracing sketches."""
from dataclasses import replace
import math
import unittest

import build123d as cad
import pyvista as pv
from PySide6 import QtWidgets

from UI.main.loft_dialog import LoftDialog
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.legacy_conversion import encode_body
from UI.model.loft_section_sources import loft_face_selection


def model_sections():
    first = cad.Cylinder(2., 2., align=(cad.Align.CENTER, cad.Align.CENTER, cad.Align.MAX))
    second = cad.Cylinder(4., 2., align=(cad.Align.CENTER, cad.Align.CENTER, cad.Align.MIN)).translate((0., 0., 10.))
    stock = Feature.create('Original solids', 'frozen_body', {'brep': encode_body(cad.Part([first, second]))})
    graph = FeatureGraph([stock])
    stock_shape = graph.latest_solid
    caps = [next(i for i, face in enumerate(stock_shape.faces())
                 if face.geom_type == cad.GeomType.PLANE and abs(face.center().Z - z) < 1.e-7)
            for z in (0., 10.)]
    return graph, stock, caps


class LoftNativeSectionsTest(unittest.TestCase):
    def test_exact_frustum_and_preserved_bodies_from_native_faces(self):
        graph, stock, caps = model_sections()
        sections = [loft_face_selection(graph.latest_solid, stock.id, graph.body_names[stock.id], i) for i in caps]
        loft = Feature.create('Face Loft', 'loft', {'sections': sections, 'base_id': stock.id})
        built = graph.inserting(1, [loft])
        actual = built.latest_solid.solids()
        self.assertEqual(feature_dependencies(loft), {stock.id})
        self.assertTrue(all(a.is_same(b) for a, b in zip(actual, graph.latest_solid.solids())))
        self.assertAlmostEqual(actual[-1].volume, math.pi * 10 / 3 * (4 + 8 + 16), places=7)
        with self.assertRaisesRegex(ValueError, 'more than once'):
            built.replacing(replace(loft, parameters={**loft.parameters, 'sections': [sections[0], sections[0]]}))
        self.assertIn(loft.id, built.with_suppression([stock.id], True).blocked)

    def test_native_face_selection_in_the_scene_preserves_order_on_edit(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, stock, caps = model_sections()
        plotter = pv.Plotter(off_screen=True, window_size=(600, 500))
        self.addCleanup(plotter.close)
        manager = ActionManager(plotter)
        manager.install_parametric_graph(graph, record=False)
        plotter.camera.position = (20., -26., 20.)
        plotter.camera.focal_point = (0., 0., 5.)
        plotter.camera.parallel_scale = 10.
        plotter.enable_parallel_projection()
        plotter.show(auto_close=False)
        dialog = LoftDialog(manager)
        self.addCleanup(dialog.deleteLater)
        self.assertTrue(dialog.face_sections.isEnabled())
        dialog.face_sections.setChecked(True)
        for index in caps:
            point = graph.latest_solid.faces()[index].center()
            plotter.renderer.SetWorldPoint(*point, 1.)
            plotter.renderer.WorldToDisplay()
            x, y = plotter.renderer.GetDisplayPoint()[:2]
            plotter.iren.interactor.SetEventPosition(round(x), round(y))
            dialog.scene_click()
        self.assertEqual(dialog.sections, [(stock.id, index) for index in caps])
        self.assertTrue(dialog.ok.isEnabled(), dialog.message.text())
        candidate = dialog.candidate
        dialog.accept()
        self.assertIs(manager.parametric_graph, graph)
        manager.install_parametric_graph(candidate, record=False)
        edited = LoftDialog(manager, feature_id=candidate.features[-1].id)
        self.addCleanup(edited.deleteLater)
        self.assertEqual(edited.sections, [(stock.id, index) for index in caps])
        self.assertTrue(edited.ok.isEnabled(), edited.message.text())
        self.assertEqual(edited.candidate.features[-1].parameters['sections'],
                         candidate.features[-1].parameters['sections'])
        edited.reject()
        app.processEvents()
