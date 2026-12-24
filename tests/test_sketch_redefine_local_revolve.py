"""A local directed Revolve axis moves with its own sketch, not with the world."""
from math import pi
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import build123d as cad
import numpy as np

from UI.model.feature_graph import Feature, FeatureGraph, sketch_profile_witness
from UI.model.sketch_projection_curves import projectable_sketch_curves
from UI.model.sketch_redefine_plane import redefine_sketch_plane
from UI.model.snapshot import load_snapshot, save_snapshot


def design(axis_mode):
    old = Feature.create('Original','datum_plane',{})
    new = Feature.create('Tilted and moved datum','datum_plane',{
        'origin':[12.,8.,-4.],'normal':[0.,.8,.6],'x_dir':[1.,0.,0.],
    })
    sketch = Feature.create('Torus generator','planar_sketch',{'points':{
        'section':[4.,0.],'A':[0.,-6.],'B':[0.,6.],
    },'entities':[
        {'type':'circle','center':'section','radius':1.},
        {'type':'line','points':['A','B'],'construction':True},
    ]},old.id)
    graph = FeatureGraph([old,new,sketch],{'turn':'95 deg'})
    model = graph.results[sketch.id]
    settings = {'profile_index':0,'profile_count':1,'profile_key':model.profile_keys[0],
                'profile_witness':sketch_profile_witness(model,0),'operation':'new_body'}
    if axis_mode == 'intrinsic':
        settings.update(sketch_axis='vertical',full_revolution=True,angle=360.)
    elif axis_mode == 'world':
        settings.update(axis_origin=[0.,0.,0.],axis_direction=[0.,1.,0.],angle=90.)
    else:
        key = next(name for name,edge in projectable_sketch_curves(model) if edge.geom_type == cad.GeomType.LINE)
        settings.update(axis_selection={'kind':'sketch_curve','curve':key,'feature_id':sketch.id},
                        angle='turn',second_angle='30 deg')
    step = Feature.create('Reviewed revolution','revolve',settings,sketch.id)
    return graph.inserting(len(graph.features),[step]),sketch,new,step


class RedefineLocalRevolveTest(TestCase):
    def test_full_intrinsic_and_two_sided_named_axis_keep_exact_solid_after_tilt(self):
        for mode in ('intrinsic','named'):
            with self.subTest(mode=mode):
                graph,sketch,target,step = design(mode)
                old = graph.latest_solid
                plan = redefine_sketch_plane(graph,sketch.id,target.id,allow_reorient=True)
                self.assertEqual(plan.revolutions,(step.name,))
                self.assertEqual(plan.graph.feature_step(step.id),step)
                self.assertEqual(plan.graph.body_names[step.id],graph.body_names[step.id])
                moved = plan.graph.latest_solid
                self.assertAlmostEqual(moved.volume,8.*pi*pi*(1. if mode=='intrinsic' else 125./360.),places=6)
                expected = graph.results[target.id].from_local_coords(old.center())
                np.testing.assert_allclose(tuple(moved.center()),tuple(expected),atol=2.e-7)
                with TemporaryDirectory() as root:
                    path = Path(root,'Local axis revolve.fcad')
                    save_snapshot(path,moved,[],[],feature_graph=plan.graph)
                    loaded = load_snapshot(path,include_feature_graph=True)[-1]
                if mode == 'named':
                    loaded.set_parameters({'turn':'65 deg'})
                    self.assertAlmostEqual(loaded.latest_solid.volume,8.*pi*pi*95./360.,places=6)

    def test_numerically_coincident_world_axis_does_not_follow_redefinition(self):
        graph,sketch,target,step = design('world')
        original = graph.to_data()
        with self.assertRaisesRegex(ValueError,'axis and profile owned by this sketch'):
            redefine_sketch_plane(graph,sketch.id,target.id,allow_reorient=True)
        self.assertEqual(graph.to_data(),original)
        self.assertIn(step.id,graph.results)

    def test_browser_shows_new_revolve_body_without_moving_camera_or_source_and_undo_is_global(self):
        from types import SimpleNamespace
        import pyvista as pv
        from PySide6 import QtCore, QtWidgets
        from UI.main.content import LayoutManager
        from UI.model.ActionManager import ActionManager

        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph,sketch,target,step = design('named')
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QWidget()
        self.addCleanup(owner.window.deleteLater)
        plotter = pv.Plotter(off_screen=True,window_size=(580,430))
        self.addCleanup(plotter.close)
        manager = owner.action_manager = ActionManager(plotter)
        owner.report_status = lambda message:None
        manager.install_parametric_graph(graph)
        plotter.view_isometric()
        plotter.show(auto_close=False)
        view = plotter.camera_position
        old = graph.to_data()
        observed = []

        def choose(dialog):
            def inspect():
                dialog.allow_reorient.setChecked(True)
                dialog.plane.setCurrentIndex(dialog.plane.findData(target.id))
                preview = dialog.preview.__self__
                observed.append((preview.moved_geometry is not None, tuple(dialog.plan.rigid_consumer_ids),
                                 step.name in dialog.review_label.text(), manager.parametric_graph.to_data(),
                                 plotter.camera_position))
                dialog.confirm.click()
            QtCore.QTimer.singleShot(0,inspect)
            return dialog.exec()

        owner.panel_inputs = SimpleNamespace(exec_dialog=choose)
        self.assertTrue(owner.redefine_project_sketch_plane(sketch.id))
        self.assertEqual(observed,[(True,(step.id,),True,old,view)])
        self.assertEqual(manager.parametric_graph.feature_step(sketch.id).input_id,target.id)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(),old)
        self.assertFalse(manager.undo_solid())
