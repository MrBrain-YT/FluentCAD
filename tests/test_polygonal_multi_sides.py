"""Atomic exact multi-side spline trim changes and genuine preview strips."""

from pathlib import Path
from unittest.mock import Mock
import tempfile
import unittest

import build123d as cad
import numpy as np

from UI.model.feature_graph import Feature
from UI.model.model_parameter_fields import model_parameter_fields
from UI.model.polygonal_spline_range import (
    POLYGON_SPLINE_MULTI_SIDE_ARCHIVE,POLYGON_SPLINE_SIDE_KIND,PRESERVE_POLYGON_SPLINE_HOLES,
    polygonal_spline_sides,shift_polygonal_spline_sides,
)
from UI.model.snapshot import load_snapshot,save_snapshot
from UI.model.surface_body import SurfaceBody
from test_planar_spline_patch import integrated_area
from test_polygonal_spline_range import original
from test_polygonal_spline_range_dialog import model
from test_restore_holed_polygonal_domain import holed_polygon
from test_round_face_modifications import _brep
from test_sheet_base_flange import archive_version


def moves_for(surface,*,outward,holes=False):
    choices=polygonal_spline_sides(surface,preserve_holes=holes)
    pair=next((a,b) for a,b in zip(choices,choices[1:]+choices[:1],strict=True)
              if all((side.outward_mm if outward else side.inward_mm)>.3 for side in (a,b)))
    return ((pair[0].reference(),.12),(pair[1].reference(),.16))


class PolygonalMultiSidesTest(unittest.TestCase):
    def test_adjacent_extensions_and_trims_exactly_tile_preview_area(self):
        surface=original(True)
        immutable=_brep(surface.face)
        for outward in (True,False):
            changes=moves_for(surface,outward=outward)
            result,review=shift_polygonal_spline_sides(surface,changes,outward=outward)
            reversed_result,reversed_review=shift_polygonal_spline_sides(surface,changes[::-1],outward=outward)
            self.assertIsInstance(review,cad.Compound)
            self.assertEqual(len(review.faces()),2)
            self.assertTrue(all(face.is_valid for face in review.faces()))
            self.assertAlmostEqual(sum(integrated_area(face) for face in review.faces()),
                                   abs(integrated_area(result.face)-integrated_area(surface.face)),places=7)
            self.assertAlmostEqual(integrated_area(result.face),integrated_area(reversed_result.face),places=7)
            self.assertAlmostEqual(sum(integrated_area(face) for face in review.faces()),
                                   sum(integrated_area(face) for face in reversed_review.faces()),places=7)
        self.assertEqual(_brep(surface.face),immutable)

    def test_duplicate_or_failed_second_move_refuses_all_changes(self):
        source=original(False)
        before=_brep(source.face)
        first,second=moves_for(source,outward=True)
        with self.assertRaisesRegex(ValueError,'only be adjusted once'):
            shift_polygonal_spline_sides(source,(first,first),outward=True)
        with self.assertRaisesRegex(ValueError,'leave the native domain'):
            shift_polygonal_spline_sides(source,(first,(second[0],100.)),outward=True)
        self.assertEqual(_brep(source.face),before)

    def test_simultaneous_holed_retraction_retains_two_unchanged_wires(self):
        source=SurfaceBody(holed_polygon(spline=True))
        moves=moves_for(source,outward=False,holes=True)
        result,preview=shift_polygonal_spline_sides(source,moves,outward=False,preserve_holes=True)
        self.assertEqual(len(result.face.inner_wires()),2)
        self.assertEqual(len(preview.faces()),2)
        for before in source.face.inner_wires():
            self.assertEqual(sum((before.center()-after.center()).length<1.e-7
                                 and abs(before.length-after.length)<1.e-7 for after in result.face.inner_wires()),1)
        self.assertGreater(integrated_area(source.face),integrated_area(result.face))

    def test_timeline_archive_has_one_feature_and_independent_editable_distances(self):
        graph,source=model()
        surface=graph.results[source.id]
        moves=moves_for(surface,outward=True)
        op=Feature.create('Adjust two sides',POLYGON_SPLINE_SIDE_KIND,
                          {'sides':[ref for ref,_ in moves],'distances':['travel',.16],'outward':True},source.id)
        built=graph.inserting(len(graph.features),[op])
        self.assertEqual(len(built.features),len(graph.features)+1)
        self.assertIs(built.latest_solid,graph.latest_solid)
        first=integrated_area(built.results[op.id].face)
        self.assertEqual([(item.key,item.index,item.dimension) for item in model_parameter_fields(op)],
                         [('distances',0,'length'),('distances',1,'length')])
        built.set_parameters({'travel':'0.27 mm'})
        self.assertGreater(integrated_area(built.results[op.id].face),first)
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'several-sides.fcad'
            save_snapshot(path,built.latest_solid,[],[],feature_graph=built)
            self.assertEqual(archive_version(path),POLYGON_SPLINE_MULTI_SIDE_ARCHIVE)
            *_, restored=load_snapshot(path,include_feature_graph=True)
            self.assertEqual(restored.to_data(),built.to_data())
            self.assertEqual(len(restored.results[op.id].strip.faces()),2)


class PolygonalMultiSideViewportTest(unittest.TestCase):
    def test_two_side_preview_duplicate_guard_timeline_edit_and_redo(self):
        import pyvista as pv
        from PySide6 import QtWidgets
        from UI.main.content import LayoutManager
        from UI.main.surface_body_scene import SurfaceBodyScene
        from UI.model.ActionManager import ActionManager
        from test_sketch_scene_constraints import dispose_viewport_test_widget

        app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        plotter=pv.Plotter(off_screen=True,window_size=(480,380))
        self.addCleanup(plotter.close)
        owner=LayoutManager.__new__(LayoutManager)
        owner.window=QtWidgets.QMainWindow()
        self.addCleanup(dispose_viewport_test_widget,owner.window)
        owner.plotter=plotter
        owner.report_status=Mock()
        manager=owner.action_manager=ActionManager(plotter)
        graph,source=model()
        manager.install_parametric_graph(graph,reset_history=True)
        owner.surface_body_scene=SurfaceBodyScene(plotter)
        owner.surface_body_scene.sync(graph)
        chosen=moves_for(graph.results[source.id],outward=False)

        def configure(dialog):
            dialog.mode.setCurrentIndex(1)
            dialog.count.setValue(2)
            for row,(reference,distance) in enumerate(chosen):
                index=next(i for i,choice in enumerate(dialog.choices) if choice.reference()==reference)
                dialog.selectors[row].setCurrentIndex(index)
                dialog.distances[row].setText(str(distance))
            return dialog

        def review(dialog):
            configure(dialog)
            initial=dialog.selectors[1].currentIndex()
            dialog.selectors[1].setCurrentIndex(dialog.selectors[0].currentIndex())
            dialog.preview_button.click()
            self.assertIsNone(dialog.candidate)
            self.assertIn('only be adjusted once',dialog.message.text())
            dialog.selectors[1].setCurrentIndex(initial)
            dialog.preview_button.click()
            self.assertIsNotNone(dialog.candidate,dialog.message.text())
            self.assertIn('polygonal-spline-range-preview',plotter.actors)
            self.assertEqual(len(dialog.candidate[1].faces()),2)
            self.assertIs(manager.parametric_graph,graph)
            dialog.accept()
            return dialog.result()

        owner.exec_viewport_tool=review
        self.assertTrue(owner.open_polygonal_spline_range(source_id=source.id),owner.report_status.call_args_list)
        authored=manager.parametric_graph
        op=authored.features[-1]
        self.assertEqual(len(op.parameters['sides']),2)
        self.assertEqual(len(authored.features),len(graph.features)+1)
        first_area=integrated_area(authored.results[op.id].face)
        self.assertNotIn('polygonal-spline-range-preview',plotter.actors)

        def edit(dialog):
            self.assertEqual(dialog.count.value(),2)
            self.assertFalse(dialog.mode.currentData())
            self.assertEqual([dialog.choices[item.currentData()].reference() for item in dialog.selectors[:2]],
                             op.parameters['sides'])
            dialog.distances[1].setText('0.08')
            dialog.accept()
            return dialog.result()

        owner.exec_viewport_tool=edit
        self.assertTrue(owner.edit_feature_settings(op),owner.report_status.call_args_list)
        self.assertGreater(integrated_area(manager.parametric_graph.results[op.id].face),first_area)
        self.assertTrue(manager.undo_solid())
        self.assertAlmostEqual(integrated_area(manager.parametric_graph.results[op.id].face),first_area,places=7)
        self.assertTrue(manager.redo_solid())
        self.assertGreater(integrated_area(manager.parametric_graph.results[op.id].face),first_area)
