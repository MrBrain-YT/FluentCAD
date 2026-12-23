"""Exact named interior points for a three-edge native Spatial Patch."""

from dataclasses import replace
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock

import build123d as cad

from UI.model.feature_graph import Feature, feature_dependencies
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.surface_body import BOUNDARY_PATCH_KIND, POINT_PATCH_KIND, TWO_POINT_PATCH_KIND, boundary_patch_references
from UI.model.triangular_patch import (
    TRIANGULAR_PATCH_BOUNDARY, TRIANGULAR_POINT_ARCHIVE, TRIANGULAR_POINT_CONSTRAINTS,
    fit_triangular_point_patch, triangular_spatial_patch,
)
from test_planar_patch_surface import _brep
from test_point_patch_surface import point_args
from test_sheet_base_flange import archive_version
from test_triangular_spatial_patch import outline, stock


def model():
    graph, indices = stock()
    parent, refs = boundary_patch_references(graph,indices)
    triangular = Feature.create('Triangle',BOUNDARY_PATCH_KIND,
                                {'edges':refs,TRIANGULAR_PATCH_BOUNDARY:True},parent)
    points = [Feature.create(label,'datum_point',point_args(coords)) for label,coords in
              (('One',(2.,3.,.9)),('Two',(4.,1.,.4)),('Outside',(7.,6.,.1)))]
    return graph.inserting(len(graph.features),[triangular,*points]), triangular,points


def step(source, points):
    two = len(points) == 2
    args = {'point_ids':[point.id for point in points]} if two else {'point_id':points[0].id}
    args[TRIANGULAR_POINT_CONSTRAINTS] = True
    return Feature.create('Exact Interior',TWO_POINT_PATCH_KIND if two else POINT_PATCH_KIND,args,source.id)


class TriangularPatchPointsTest(unittest.TestCase):
    def assert_loci(self, original, result):
        self.assertTrue(result.is_valid)
        self.assertEqual(len(result.edges()),3)
        self.assertFalse(result.inner_wires())
        for edge in original.edges():
            matches = [candidate for candidate in result.edges()
                       if all(candidate.distance_to(cad.Vertex(*edge.position_at(t))) <= 1.e-7
                              for t in (0.,.18,.37,.55,.72,.91,1.))]
            self.assertEqual(len(matches),1)

    def test_one_and_two_point_solutions_keep_boundary_and_pass_through_named_positions(self):
        source = triangular_spatial_patch(list(outline().edges()))
        original = _brep(source.face)
        points = [cad.Vector(2.,3.,.9),cad.Vector(4.,1.,.4)]
        for count, operation in ((1,POINT_PATCH_KIND),(2,TWO_POINT_PATCH_KIND)):
            result = fit_triangular_point_patch(source,points[:count],operation)
            self.assert_loci(source.face,result.face)
            for point in points[:count]:
                self.assertLess(result.face.distance_to(cad.Vertex(*point)),1.e-7)
            self.assertEqual(_brep(source.face),original)

    def test_close_outside_margin_and_extreme_points_are_rejected(self):
        source = triangular_spatial_patch(list(outline().edges()))
        for coords,error in (
                ([(.25,2.,.3)],'inside all three sides'),
                ([(7.,6.,.3)],'inside all three sides'),
                ([(2.,3.,100.)],'bounded height'),
                ([(2.,3.,.9),(2.04,3.02,.1)],'independently')):
            operation = TWO_POINT_PATCH_KIND if len(coords)==2 else POINT_PATCH_KIND
            with self.subTest(coords=coords), self.assertRaisesRegex(ValueError,error):
                fit_triangular_point_patch(source,[cad.Vector(p) for p in coords],operation)

    def test_named_constraints_rebuild_and_suppression_never_changes_the_source(self):
        graph, triangular, points = model()
        original = graph.results[triangular.id].face
        command = step(triangular,points[:2])
        fitted = graph.inserting(len(graph.features),[command])
        self.assertTrue({triangular.id,points[0].id,points[1].id}.issubset(feature_dependencies(command)))
        self.assertIs(fitted.latest_solid,graph.latest_solid)
        edited = fitted.replacing(replace(points[0],parameters=point_args((2.,3.,.7))))
        self.assert_loci(original,edited.results[command.id].face)
        self.assertGreater(edited.results[command.id].face.distance_to(cad.Vertex(2.,3.,.9)),.05)
        self.assertLess(edited.results[command.id].face.distance_to(cad.Vertex(2.,3.,.7)),1.e-7)
        hidden = edited.replacing(replace(points[1],suppressed=True))
        self.assertNotIn(command.id,hidden.results)
        self.assertIn(command.id,hidden.blocked)
        with self.assertRaisesRegex(ValueError,'inside all three sides'):
            bad = replace(command,parameters={**command.parameters,'point_ids':[points[2].id,points[1].id]})
            fitted.replacing(bad)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/'interior-triangular.fcad'
            save_snapshot(path,edited.latest_solid,[],[],feature_graph=edited)
            self.assertEqual(archive_version(path),TRIANGULAR_POINT_ARCHIVE)
            *_, restored = load_snapshot(path,include_feature_graph=True)
            self.assertEqual(restored.to_data(),edited.to_data())

    def test_viewport_dialog_uses_native_triangular_mode_clear_cancel_and_one_undo(self):
        import pyvista as pv
        from PySide6 import QtWidgets
        from UI.main.content import LayoutManager
        from UI.main.point_patch_dialog import TriangularTwoPointPatchDialog
        from UI.model.ActionManager import ActionManager
        from test_sketch_scene_constraints import dispose_viewport_test_widget

        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        plotter = pv.Plotter(off_screen=True,window_size=(460,360))
        self.addCleanup(plotter.close)
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(dispose_viewport_test_widget,owner.window)
        owner.plotter = plotter
        owner.report_status = Mock()
        manager = owner.action_manager = ActionManager(plotter)
        graph, triangle, points = model()
        manager.install_parametric_graph(graph,reset_history=True)

        def review(dialog, accept):
            self.assertIsInstance(dialog,TriangularTwoPointPatchDialog)
            dialog.selectors[0].setCurrentIndex(dialog.selectors[0].findData(points[0].id))
            dialog.selectors[1].setCurrentIndex(dialog.selectors[1].findData(points[1].id))
            self.assertIsNotNone(dialog.candidate,dialog.message.text())
            dialog.clear_buttons[1].click()
            self.assertIsNone(dialog.candidate)
            dialog.selectors[1].setCurrentIndex(dialog.selectors[1].findData(points[1].id))
            dialog.accept() if accept else dialog.reject()
            return dialog.result()

        owner.exec_viewport_tool = lambda dialog: review(dialog,False)
        self.assertFalse(owner.open_two_point_patch(surface_id=triangle.id))
        self.assertIs(manager.parametric_graph,graph)
        owner.exec_viewport_tool = lambda dialog: review(dialog,True)
        self.assertTrue(owner.open_two_point_patch(surface_id=triangle.id),owner.report_status.call_args_list)
        operation = manager.parametric_graph.features[-1]
        self.assertTrue(operation.parameters[TRIANGULAR_POINT_CONSTRAINTS])
        self.assertEqual(operation.parameters['point_ids'],[point.id for point in points[:2]])
        self.assertIs(manager.current_part,graph.latest_solid)
        self.assertTrue(manager.undo_solid())
        self.assertNotIn(operation.id,manager.parametric_graph.results)
