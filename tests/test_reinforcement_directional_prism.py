"""Rib and Web To Next with a native directional nonconvex prism."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock

import build123d as cad
from PySide6 import QtWidgets

from UI.main.reinforcement_dialog import ReinforcementDialog
from UI.model.ActionManager import ActionManager
from UI.model.body_visibility import solid_body_reference
from UI.model.feature_graph import Feature,FeatureGraph
from UI.model.reinforcement import scoped_reinforcement
from UI.model.reinforcement_directional_limit import DIRECTIONAL_PRISM_STOP,DIRECTIONAL_PRISM_STOP_ARCHIVE,certified_directional_prism
from UI.model.reinforcement_round_limit import certified_convex_stock
from UI.model.sketch_projection_curves import sketch_curve_name
from UI.model.snapshot import save_snapshot,load_snapshot
from test_round_face_modifications import _frozen,_brep
from test_sheet_base_flange import archive_version


def prism(u_shape=False):
    section=[(5.,-4.),(10.,-4.),(10.,4.),(7.,4.),(7.,0.),(5.,0.)]
    if u_shape:
        section=[(5.,-4.),(10.,-4.),(10.,-2.),(7.,-2.),(7.,2.),(10.,2.),(10.,4.),(5.,4.)]
    return cad.Solid.extrude(cad.Face(cad.Wire.make_polygon([(x,y,-2.) for x,y in section],close=True)),(0.,0.,4.))


def fixture():
    base=_frozen(prism())
    plane=Feature.create('Profile plane','datum_plane',{})
    entity={'type':'line','points':['a','b']}
    line=Feature.create('Rib profile','planar_sketch',{'points':{'a':[0.,-3.],'b':[0.,3.]},
                                                     'entities':[entity]},plane.id)
    graph=FeatureGraph([base,plane,line])
    token=sketch_curve_name(entity,0)
    args={'curves':[[line.id,token]],'thickness':1.,'operation':'new_body','to_next':True,'flip':False,'angle':0.,
          'reinforcement':{'wall':'center','target':solid_body_reference(graph.latest_solid.solids(),graph.body_names[base.id],0),
                           DIRECTIONAL_PRISM_STOP:True}}
    return graph,base,line,token,Feature.create('Directional first-contact Rib','rib',args,base.id)


class ExactDirectionalPrismTest(unittest.TestCase):
    def test_nonconvex_direction_certifies_every_ray_and_rejects_reentrant_other_direction(self):
        target=prism(u_shape=True)
        self.assertFalse(certified_convex_stock(target))
        self.assertTrue(certified_directional_prism(target,(1.,0.,0.)))
        self.assertTrue(certified_directional_prism(target,(-1.,0.,0.)))
        self.assertFalse(certified_directional_prism(target,(0.,1.,0.)))
        self.assertFalse(certified_directional_prism(target,(0.,1.,1.)))
        self.assertTrue(certified_directional_prism(target,(1.,0.,.4)))
        self.assertTrue(certified_directional_prism(target,(0.,0.,1.)))

    def test_native_rib_and_web_stop_at_two_reentrant_exact_front_faces(self):
        target=prism()
        source=cad.Part([target])
        before=_brep(target)
        edge=cad.Edge.make_line((0.,-3.,0.),(0.,3.,0.))
        for kind,frame in (('rib',cad.Plane.XY),('web',cad.Plane((0.,0.,0.),x_dir=(0.,1.,0.),z_dir=(1.,0.,0.)))):
            with self.subTest(kind=kind):
                result=scoped_reinforcement(source,[edge],frame,1.,0.,method=kind,
                    to_next=True,operation='new_body',target_index=0,exact_directional=True)
                added=result.shape.solids()[-1]
                self.assertAlmostEqual(added.volume,36.,places=6)
                faces=[f for f in added.faces() if f.geom_type==cad.GeomType.PLANE and f.normal_at().X>.99]
                self.assertEqual(sorted(round(f.center().X,6) for f in faces),[5.,7.])
                self.assertTrue(result.shape.solids()[0].is_same(target))
        self.assertEqual(_brep(target),before)

    def test_holed_prism_certifies_axis_but_partial_profile_coverage_is_refused(self):
        target=prism().cut(cad.Solid.make_cylinder(.5,6.,cad.Plane((8.,2.,-3.))))
        self.assertTrue(certified_directional_prism(target,(0.,0.,1.)))
        self.assertFalse(certified_directional_prism(target,(1.,0.,0.)))
        path=cad.Edge.make_line((7.5,2.,-5.),(8.5,2.,-5.))
        with self.assertRaisesRegex(ValueError,'fully separate|full advancing profile'):
            scoped_reinforcement(cad.Part([target]),[path],cad.Plane((0.,0.,-5.)),.2,0.,method='web',
                to_next=True,operation='new_body',target_index=0,exact_directional=True)

    def test_named_target_archive_and_real_mode_controls(self):
        app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph,base,line,token,step=fixture()
        built=graph.inserting(len(graph.features),[step])
        self.assertAlmostEqual(built.latest_solid.solids()[-1].volume,36.)
        with TemporaryDirectory() as loc:
            file=Path(loc,'directional-rib.fcad')
            save_snapshot(file,built.latest_solid,[],[],feature_graph=built)
            self.assertEqual(archive_version(file),DIRECTIONAL_PRISM_STOP_ARCHIVE)
            loaded=load_snapshot(file,include_feature_graph=True)[-1]
            self.assertEqual(loaded.feature_step(step.id),step)
        manager=ActionManager(None)
        manager.parametric_graph=graph
        manager.plotter=Mock()
        manager.plotter.actors={'main_part':Mock()}
        manager.selected_sketch_operation_inputs=Mock(return_value=([],[(line.id,token)]))
        manager.selected_body_index=Mock(return_value=0)
        panel=ReinforcementDialog(manager,'rib')
        self.addCleanup(panel.deleteLater)
        panel.extent.setCurrentIndex(panel.extent.findData(True))
        panel.operation.setCurrentIndex(panel.operation.findData('new_body'))
        panel.fields['thickness'].setValue(1.)
        panel.directional_stop.setChecked(True)
        panel.refresh()
        self.assertTrue(panel.ok.isEnabled(),panel.message.text())
        self.assertTrue(panel.parameters()['reinforcement'][DIRECTIONAL_PRISM_STOP])
        panel.reject()
        manager.parametric_graph=built
        editor=ReinforcementDialog(manager,'rib',editing=step)
        self.addCleanup(editor.deleteLater)
        self.assertTrue(editor.directional_stop.isChecked())
        self.assertTrue(editor.ok.isEnabled(),editor.message.text())
        editor.reject()
