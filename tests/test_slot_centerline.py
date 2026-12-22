"""The slot center path remains a real editable sketch reference."""
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

import build123d as cad
import numpy as np
from PySide6 import QtWidgets
import pyvista as pv

from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature,FeatureGraph
from UI.model.sketch_capture import capture_sketch
from UI.model.sketch_drag import add_sketch_constraint,move_sketch_point
from UI.model.sketch_slot_centerline import centerline_entities,ensure_slot_centerline
from UI.model.snapshot import save_snapshot,load_snapshot
from UI.model.tools.Slot import normalize_slot_points
from UI.main.content import LayoutManager


def graph_with(entities,points,parameters=None,constraints=()):
    plane=Feature.create('Support','datum_plane',{})
    sketch=Feature.create('Slot','planar_sketch',{'points':points,'entities':entities,
                          'constraints':list(constraints)},plane.id)
    return FeatureGraph([plane,sketch],parameters or {}),sketch


class SlotCenterlineModelTest(unittest.TestCase):
    def test_typed_straight_slot_modes_all_capture_exact_center_axis(self):
        for mode,length in [('center_to_center',10.),('overall',10.),('center_point',20.)]:
            with self.subTest(mode=mode):
                normalized=normalize_slot_points([(0.,0.,0.),(10.,0.,0.),(0.,2.,0.)],(0.,0.,1.),mode)
                tool=SimpleNamespace(type='slot',mode=mode,points=normalized,
                                     placed_precision={1:{'Length':'length','Angle':0.},
                                                       2:{'Slot width':'width'}})
                args=capture_sketch({'sketch_func':[tool]},(0.,0.,0.),(1.,0.,0.),(0.,1.,0.))
                entity,axis=args['entities']
                self.assertEqual(axis,{'type':'line','points':entity['points'][:2],'construction':True})
                graph,sketch=graph_with(args['entities'],args['points'],{'length':length,'width':4.},args['constraints'])
                result=graph.results[sketch.id]
                self.assertEqual(len(result.profiles),1)
                self.assertTrue(result.tools[1].is_construction)
                l=length-4. if mode=='overall' else length
                self.assertAlmostEqual(result.profiles[0].area,4.*l+math.pi*4.,places=6)
                graph.set_parameters({'length':length+2.,'width':2.})
                result=graph.results[sketch.id]
                a,b,w=(np.asarray(result.constraint_status.points[name]) for name in entity['points'])
                self.assertAlmostEqual(float(np.dot(b-a,w-a)),0.,places=6)
                self.assertAlmostEqual(np.linalg.norm(w-a),1.,places=6)
                l=length+2.-2. if mode=='overall' else length+2.
                self.assertAlmostEqual(np.linalg.norm(b-a),l,places=6)
                self.assertEqual(len(result.profiles),1)
                self.assertAlmostEqual(result.profiles[0].area,2.*l+math.pi,places=6)

    def test_shared_centerline_remains_native_on_legacy_parameter_and_pose_edits(self):
        points={'a':[0.,0.],'b':[8.,0.],'w':[0.,1.]}
        graph,sketch=graph_with([{'type':'slot','points':['a','b','w']}],points,{},[
            {'kind':'fixed','entities':['a'],'value':[0.,0.]},
            {'kind':'perpendicular','entities':[['a','b'],['a','w']]},
            {'kind':'slot_width','entities':['a','b','w'],'value':2.},
            {'kind':'distance','entities':['a','b'],'value':8.},
        ])
        before=graph.to_data()
        candidate,indices=ensure_slot_centerline(graph,sketch.id,0)
        self.assertEqual(indices,(1,))
        self.assertEqual(graph.to_data(),before)
        self.assertEqual(candidate.results[sketch.id].profile_keys,graph.results[sketch.id].profile_keys)
        again,same=ensure_slot_centerline(candidate,sketch.id,0)
        self.assertIs(again,candidate)
        self.assertEqual(same,indices)
        for degrees in (40.,130.,250.,320.):
            direction=np.array([math.cos(math.radians(degrees)),math.sin(math.radians(degrees))])
            candidate=move_sketch_point(candidate,sketch.id,'b',8.*direction)
            resolved=candidate.results[sketch.id]
            a,b,w=(resolved.constraint_status.points[k] for k in ('a','b','w'))
            np.testing.assert_allclose(b-a,8.*direction,atol=1.e-6)
            self.assertAlmostEqual(float((b-a)@(w-a)),0.,places=6)
            self.assertAlmostEqual(resolved.profiles[0].area,16.+math.pi,places=6)
            np.testing.assert_allclose(resolved.tools[1].points[1],resolved.tools[0].points[1],atol=1.e-7)
        with TemporaryDirectory() as loc:
            file=Path(loc,'slot-centerline.fcad')
            save_snapshot(file,None,[],[],feature_graph=candidate)
            loaded=load_snapshot(file,include_feature_graph=True)[-1]
        self.assertEqual(loaded.feature_step(sketch.id).parameters['entities'][1],candidate.feature_step(sketch.id).parameters['entities'][1])
        self.assertAlmostEqual(loaded.results[sketch.id].profiles[0].area,16.+math.pi,places=6)
        self.assertEqual(ensure_slot_centerline(loaded,sketch.id,0)[1],(1,))

    def test_curved_and_polyline_slots_reuse_actual_named_paths(self):
        for entity,points,kind in (
            ({'type':'arc_slot','points':['a','b','m'],'radius':.3},
             {'a':[3.,0.],'b':[0.,3.],'m':[2.12,2.12]},'arc'),
            ({'type':'polyline_slot','points':['a','b','m'],'radius':.3},
             {'a':[0.,0.],'b':[3.,0.],'m':[3.,3.]},'line'),
        ):
            with self.subTest(kind=kind):
                graph,sketch=graph_with([entity],points)
                result=graph.results[sketch.id]
                candidate,indices=ensure_slot_centerline(graph,sketch.id,0)
                self.assertEqual(indices,(1,))
                axis=candidate.feature_step(sketch.id).parameters['entities'][1]
                self.assertEqual(axis,{'type':kind,'points':entity['points'],'construction':True})
                self.assertAlmostEqual(candidate.results[sketch.id].profiles[0].area,result.profiles[0].area,places=6)
                self.assertEqual(candidate.results[sketch.id].profile_keys,result.profile_keys)
        path={'type':'fit_spline','points':['a','m','b'],'construction':True}
        slot={'type':'spline_slot','curve':0,'radius':.2}
        graph,sketch=graph_with([path,slot],{'a':[0.,0.],'m':[3.,1.],'b':[6.,0.]})
        selected,indices=ensure_slot_centerline(graph,sketch.id,1)
        self.assertIs(selected,graph)
        self.assertEqual(indices,(0,))
        path_a={'type':'line','points':['a','b'],'construction':True}
        path_b={'type':'line','points':['b','c'],'construction':True}
        slot={'type':'composite_path_slot','curves':[0,1],'radius':.2}
        graph,sketch=graph_with([path_a,path_b,slot],{'a':[0.,0.],'b':[3.,0.],'c':[6.,0.]})
        selected,indices=ensure_slot_centerline(graph,sketch.id,2)
        self.assertIs(selected,graph)
        self.assertEqual(indices,(0,1))

    def test_duplicate_and_invalid_source_reference_never_guesses(self):
        slot={'type':'slot','points':['a','b','w']}
        axis={'type':'line','points':['b','a'],'construction':True}
        entities=[slot,axis]
        self.assertEqual(centerline_entities(entities,0),(1,))
        entities.append({'type':'line','points':['a','b'],'construction':True})
        with self.assertRaisesRegex(ValueError,'Multiple construction curves'):
            centerline_entities(entities,0)
        with self.assertRaisesRegex(ValueError,'no longer exists'):
            centerline_entities(entities,99)
        with self.assertRaises(ValueError):
            centerline_entities([{'type':'spline_slot','curve':3}],0)


class SlotCenterlineViewportTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    def manager(self,graph,sketch):
        plotter=pv.Plotter(off_screen=True,window_size=(560,440))
        self.addCleanup(plotter.close)
        plotter.suppress_rendering=True
        manager=ActionManager(plotter)
        manager.install_parametric_graph(graph,reset_history=True,allow_empty=True)
        manager.start_history_sketch(sketch.id)
        return manager

    def test_real_legacy_slot_context_selects_and_constrains_path_then_undo(self):
        graph,sketch=graph_with([{'type':'slot','points':['a','b','w']}],
                                {'a':[0.,0.],'b':[8.,1.],'w':[0.,1.]})
        manager=self.manager(graph,sketch)
        manager.history_selection=('entity',0)
        owner=LayoutManager.__new__(LayoutManager)
        owner.action_manager=manager
        owner.start_sketch_move_command=lambda:None
        menu=QtWidgets.QMenu()
        self.addCleanup(menu.deleteLater)
        owner.add_sketch_context_items(menu)
        action=next(a for a in menu.actions() if a.text()=='Select Slot Centerline')
        manager.sketch_display['construction']=False
        action.trigger()
        self.assertEqual(manager.history_selection,('entity',1))
        self.assertTrue(manager.sketch_display['construction'])
        actors=[actor for actor,index in manager.history_entity_actors.items() if index==1]
        self.assertEqual(len(actors),1)
        self.assertTrue(actors[0].GetVisibility())
        self.assertTrue(actors[0].GetPickable())
        ref=manager.history_edit_graph.feature_step(sketch.id).parameters['entities'][1]['points']
        manager.history_edit_graph=add_sketch_constraint(manager.history_edit_graph,sketch.id,
                              {'kind':'horizontal','entities':[ref]})
        manager.render_history_sketch()
        pts=manager.history_edit_graph.results[sketch.id].constraint_status.points
        self.assertAlmostEqual(pts['a'][1],pts['b'][1],places=6)
        manager.finish_history_sketch()
        self.assertEqual(len(manager.parametric_graph.feature_step(sketch.id).parameters['entities']),2)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(),graph.to_data())
        self.assertTrue(manager.redo_solid())
        self.assertEqual(len(manager.parametric_graph.feature_step(sketch.id).parameters['entities']),2)

    def test_interactive_new_slot_adds_pickable_centerline_with_named_points(self):
        graph,sketch=graph_with([], {})
        manager=self.manager(graph,sketch)
        manager.activate_slot()
        tool=manager.active_tool
        for position in ((0.,0.,0.),(8.,0.,0.),(0.,1.,0.)):
            self.assertTrue(tool.place_sketch_point(position))
        result=manager.history_edit_graph
        entities=result.feature_step(sketch.id).parameters['entities']
        self.assertEqual(len(entities),2)
        self.assertEqual(entities[0]['type'],'slot')
        self.assertEqual(entities[1]['points'],entities[0]['points'][:2])
        self.assertTrue(entities[1]['construction'])
        self.assertEqual(len(result.results[sketch.id].profiles),1)
        self.assertAlmostEqual(result.results[sketch.id].profiles[0].area,16.+math.pi,places=6)
        self.assertEqual(manager.select_slot_centerline(0),(1,))
        self.assertEqual(manager.history_selection,('entity',1))
        manager.finish_history_sketch()
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.feature_step(sketch.id).parameters['entities'],[])
