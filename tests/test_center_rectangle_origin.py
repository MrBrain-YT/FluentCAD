import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

import build123d as cad
import numpy as np

from UI.model.feature_graph import Feature,FeatureGraph
from UI.model.sketch_capture import capture_sketch
from UI.model.tools.StraightShape import shape_points
from UI.model.snapshot import save_snapshot,load_snapshot


class CenterRectangleOriginTest(unittest.TestCase):
    def definition(self,plane,center,corner):
        origin=np.asarray(tuple(plane.origin))
        x=np.asarray(tuple(plane.x_dir))
        y=np.asarray(tuple(plane.y_dir))
        clicks=[origin+u*x+v*y for u,v in (center,corner)]
        points=shape_points('center_rectangle',clicks,origin,x,y)
        tool=SimpleNamespace(kind='center_rectangle',type='line',points=points,clicks=clicks,
                              placed_precision={1:{'Width':'width','Height':'height'}})
        return capture_sketch({'sketch_func':[tool]},origin,x,y)

    def test_exact_origin_center_is_preserved_through_parameter_edits_and_archive(self):
        support=cad.Plane((3.,7.,11.),z_dir=(0.,1.,1.),x_dir=(1.,0.,0.))
        definition=self.definition(support,(0.,0.),(2.,3.))
        self.assertIn('L1.Center',definition['points'])
        self.assertEqual(definition['points']['L1.Center'],[0.,0.])
        self.assertIn('coincident_origin',[item['kind'] for item in definition['constraints']])
        self.assertIn('midpoint',[item['kind'] for item in definition['constraints']])
        plane=Feature.create('Support','datum_plane',{'origin':list(support.origin),
                                 'normal':list(support.z_dir),'x_dir':list(support.x_dir)})
        sketch=Feature.create('Rectangle','planar_sketch',definition,plane.id)
        graph=FeatureGraph([plane,sketch],{'width':4.,'height':6.})
        result=graph.results[sketch.id]
        self.assertAlmostEqual(result.profiles[0].area,24.)
        graph.set_parameters({'width':10.,'height':4.})
        result=graph.results[sketch.id]
        self.assertAlmostEqual(result.profiles[0].area,40.)
        points=result.constraint_status.points
        names=definition['entities'][0]['points'][:-1]
        np.testing.assert_allclose(points['L1.Center'],[0.,0.],atol=1.e-8)
        np.testing.assert_allclose(np.mean([points[name] for name in names],axis=0),[0.,0.],atol=1.e-8)
        self.assertLess((result.profiles[0].center()-support.origin).length,1.e-7)
        with TemporaryDirectory() as loc:
            path=Path(loc,'origin-rectangle.fcad')
            save_snapshot(path,None,[],[],feature_graph=graph)
            loaded=load_snapshot(path,include_feature_graph=True)[-1]
        loaded.set_parameters({'width':6.,'height':8.})
        self.assertLess((loaded.results[sketch.id].profiles[0].center()-support.origin).length,1.e-7)
        self.assertAlmostEqual(loaded.results[sketch.id].profiles[0].area,48.)

    def test_off_origin_center_does_not_gain_implicit_origin_constraint(self):
        definition=self.definition(cad.Plane.XY,(1.,1.),(3.,4.))
        self.assertEqual(len(definition['points']),4)
        self.assertNotIn('coincident_origin',[item['kind'] for item in definition['constraints']])
        self.assertNotIn('midpoint',[item['kind'] for item in definition['constraints']])

    def test_interactive_grid_origin_snap_retains_center_in_history(self):
        import pyvista as pv
        from PySide6 import QtWidgets
        from UI.model.ActionManager import ActionManager

        self.app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        plotter=pv.Plotter(off_screen=True,window_size=(560,440))
        self.addCleanup(plotter.close)
        plotter.suppress_rendering=True
        plane=Feature.create('Plane','datum_plane',{})
        sketch=Feature.create('Sketch','planar_sketch',{'points':{},'entities':[]},plane.id)
        graph=FeatureGraph([plane,sketch])
        manager=ActionManager(plotter)
        manager.install_parametric_graph(graph,reset_history=True,allow_empty=True)
        manager.start_history_sketch(sketch.id)
        manager.snap_to_grid=True
        manager.grid_step=1.
        plotter.camera.parallel_scale=10.
        manager.activate_straight_shape('center_rectangle')
        tool=manager.active_tool
        self.assertTrue(tool.place_sketch_point((.03,.04,0.)))
        np.testing.assert_allclose(tool.clicks[0],(0.,0.,0.))
        self.assertTrue(tool.place_sketch_point((2.,3.,0.)))
        edited=manager.history_edit_graph
        definition=edited.features[-1].parameters
        center=next(item['entities'][0] for item in definition['constraints'] if item['kind']=='coincident_origin')
        self.assertIn(center,definition['points'])
        self.assertEqual(definition['points'][center],[0.,0.])
        self.assertEqual(len(definition['points']),5)
        self.assertEqual(len(edited.results[sketch.id].profiles),1)
        self.assertAlmostEqual(edited.results[sketch.id].profiles[0].area,24.)
        manager.finish_history_sketch()
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.features[-1].parameters['points'],{})
        self.assertTrue(manager.redo_solid())
        self.assertEqual(manager.parametric_graph.features[-1].parameters['points'],definition['points'])
