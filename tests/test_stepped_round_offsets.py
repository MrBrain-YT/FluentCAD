import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Surface

from UI.model.feature_graph import Feature,FeatureGraph
from UI.model.offset_face_sets import offset_face_sets,pack_offset_sets
from UI.model.snapshot import save_snapshot,load_snapshot
from UI.model.stepped_round_offsets import offset_stepped_round_stock,STEPPED_ROUND_PROFILE,STEPPED_ROUND_ARCHIVE
from test_round_face_modifications import _brep,_frozen
from test_sheet_base_flange import archive_version


def turned(plane=cad.Plane.XY):
    polygon=((0.,0.),(4.,0.),(4.,4.),(6.,4.),(6.,10.),(5.,14.),(2.,14.),(2.,8.),(0.,8.))
    wire=cad.Wire.make_polygon([plane.origin+plane.x_dir*r+plane.z_dir*z for r,z in polygon],close=True)
    return cad.Solid.revolve(cad.Face(wire),360.,cad.Axis(plane.origin,plane.z_dir))


def face_at(shape,kind,radius=None,station=None,plane=cad.Plane.XY):
    for i,face in enumerate(shape.faces()):
        if face.geom_type!=kind:
            continue
        if radius is not None and abs(face.radius-radius)>1.e-7:
            continue
        if station is not None and abs((face.center()-plane.origin).dot(plane.z_dir)-station)>1.e-7:
            continue
        return i
    raise AssertionError((kind,radius,station))


def rows(shape,plane=cad.Plane.XY):
    return [([face_at(shape,cad.GeomType.CYLINDER,radius=4.)],.5),
            ([face_at(shape,cad.GeomType.PLANE,station=4.,plane=plane)],1.),
            ([face_at(shape,cad.GeomType.CYLINDER,radius=2.)],.25),
            ([face_at(shape,cad.GeomType.PLANE,station=14.,plane=plane)],.5),
            ([face_at(shape,cad.GeomType.PLANE,station=8.,plane=plane)],.5)]


def frustum(length,a,b):
    return math.pi*length*(a*a+a*b+b*b)/3.


class SteppedRoundOffsetsTest(unittest.TestCase):
    def assert_geometry(self,body,plane=cad.Plane.XY):
        radii=sorted(round(face.radius,6) for face in body.faces() if face.geom_type==cad.GeomType.CYLINDER)
        self.assertEqual(radii,[1.75,4.5,6.])
        stations=sorted(round((face.center()-plane.origin).dot(plane.z_dir),6)
                        for face in body.faces() if face.geom_type==cad.GeomType.PLANE)
        self.assertEqual(stations,[0.,3.,8.5,14.5])
        expected=math.pi*(4.5**2*3.+6.**2*7.-1.75**2*6.)+frustum(4.5,6.,4.875)
        self.assertAlmostEqual(body.volume,expected,places=6)

    def test_exact_stepped_shaft_blind_bore_and_shoulders_all_move_simultaneously(self):
        body=turned()
        shape=cad.Part([body,cad.Box(4.,5.,6.).moved(cad.Pos(30.,0.,0.))])
        before=_brep(shape)
        result,touched=offset_face_sets(shape,rows(shape),stepped_round=True)
        self.assertEqual(touched,(0,))
        self.assertTrue(result.is_valid)
        self.assertTrue(result.solids()[1].is_same(shape.solids()[1]))
        self.assertEqual(len(result.solids()[0].faces()),len(body.faces()))
        self.assert_geometry(result.solids()[0])
        self.assertEqual(_brep(shape),before)
        reverse,_=offset_face_sets(shape,list(reversed(rows(shape))),stepped_round=True)
        self.assertAlmostEqual(reverse.volume,result.volume,places=7)

    def test_conical_wall_normal_offset_and_rotated_axis_preservation(self):
        plane=cad.Plane((3.,7.,11.),z_dir=(.2,.4,1.))
        body=turned(plane)
        result,_=offset_face_sets(body,rows(body,plane),stepped_round=True)
        self.assert_geometry(result.solids()[0],plane)
        cone=next(face for face in body.faces() if face.geom_type==cad.GeomType.CONE)
        changed=offset_stepped_round_stock(body,[(cone,.5)])
        native=BRepAdaptor_Surface(next(face for face in changed.faces() if face.geom_type==cad.GeomType.CONE).wrapped,True)
        self.assertAlmostEqual(abs(math.tan(native.Cone().SemiAngle())),.25,places=8)
        self.assertEqual(len(changed.faces()),len(body.faces()))
        self.assertGreater(changed.volume,body.volume)

    def test_refuses_unrelated_side_hole_or_meridian_topology_change(self):
        body=turned()
        lower=body.faces()[face_at(body,cad.GeomType.CYLINDER,radius=4.)]
        with self.assertRaisesRegex(ValueError,'axis|collapse|cross|reverse'):
            offset_stepped_round_stock(body,[(lower,-5.)])
        shoulder=body.faces()[face_at(body,cad.GeomType.PLANE,station=4.)]
        with self.assertRaisesRegex(ValueError,'axis|collapse|cross|reverse'):
            offset_stepped_round_stock(body,[(shoulder,5.)])
        cross=cad.Solid.make_cylinder(.5,20.,cad.Plane((-10.,0.,6.),z_dir=(1.,0.,0.)))
        pierced=body.cut(cross)
        face=next(f for f in pierced.faces() if f.geom_type==cad.GeomType.CYLINDER)
        with self.assertRaises(ValueError):
            offset_stepped_round_stock(pierced,[(face,.25)])

    def test_through_bore_stepped_profile_and_native_inner_offsets(self):
        polygon=((2.,0.),(5.,0.),(5.,5.),(6.,5.),(6.,12.),(3.,12.),(3.,7.),(2.,7.))
        profile=cad.Face(cad.Wire.make_polygon([(r,0.,z) for r,z in polygon],close=True))
        stock=cad.Solid.revolve(profile,360.,cad.Axis.Z)
        inside=next(face for face in stock.faces() if face.geom_type==cad.GeomType.CYLINDER and abs(face.radius-3.)<1.e-7)
        other=next(face for face in stock.faces() if face.geom_type==cad.GeomType.CYLINDER and abs(face.radius-5.)<1.e-7)
        result=offset_stepped_round_stock(stock,[(inside,.4),(other,-.3)])
        self.assertTrue(result.is_valid)
        self.assertEqual(len(result.faces()),len(stock.faces()))
        self.assertEqual(sorted(round(face.radius,6) for face in result.faces() if face.geom_type==cad.GeomType.CYLINDER),
                         [2.,2.6,4.7,6.])
        self.assertFalse(result.is_inside((0.,0.,6.)))

    def test_archive_replay_keeps_exact_group_references_and_parameters(self):
        root=_frozen(turned())
        graph=FeatureGraph([root],{'shift':.5})
        source=graph.latest_solid
        picks=rows(source)
        params=pack_offset_sets(source,root.id,graph.body_names[root.id],
                    [(indices,'shift' if n==0 else distance,False) for n,(indices,distance) in enumerate(picks)],
                    stepped_round=True)
        step=Feature.create('Turned offsets','press_pull',params,root.id)
        built=graph.inserting(1,[step])
        self.assert_geometry(built.latest_solid.solids()[0])
        self.assertEqual(built.body_names[step.id],graph.body_names[root.id])
        with TemporaryDirectory() as loc:
            path=Path(loc,'turn.fcad')
            save_snapshot(path,built.latest_solid,[],[],feature_graph=built)
            self.assertEqual(archive_version(path),STEPPED_ROUND_ARCHIVE)
            loaded=load_snapshot(path,include_feature_graph=True)[-1]
        loaded.set_parameters({'shift':1.})
        self.assertIn(5.,[round(face.radius,6) for face in loaded.latest_solid.faces()
                          if face.geom_type==cad.GeomType.CYLINDER])
        self.assertEqual(loaded.body_names[step.id],graph.body_names[root.id])

    def test_native_offset_sets_ribbon_stepped_profile_toggle_and_timeline_edit(self):
        import test_fusion_fillet_flow as flow_fixture
        from test_sketch_scene_constraints import dispose_viewport_test_widget
        fixture=flow_fixture.FusionModifyFlowTest()
        fixture.setUpClass()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        owner,manager=fixture.owner,fixture.owner.action_manager
        root=_frozen(turned())
        graph=FeatureGraph([root])
        manager.install_parametric_graph(graph,reset_history=True)
        source=manager.current_part
        selected=face_at(source,cad.GeomType.CYLINDER,radius=4.)
        manager.selected_face_ids={selected}
        manager.selected_face_id=selected
        panel=owner.open_offset_face_sets()
        self.addCleanup(dispose_viewport_test_widget,panel)
        panel.distance.setValue(.5)
        panel.stepped_round.setChecked(True)
        self.assertFalse(panel.advanced.isChecked())
        panel.review()
        self.assertTrue(panel.ok.isEnabled(),panel.message.text())
        self.assertIs(manager.current_part,source)
        self.assertIn(4.5,[round(face.radius,6) for face in panel.result_shape.faces()
                           if face.geom_type==cad.GeomType.CYLINDER])
        panel.ok.click()
        result=manager.parametric_graph.features[-1]
        self.assertTrue(result.parameters[STEPPED_ROUND_PROFILE])
        editor=owner.open_offset_face_sets(editing=result)
        self.addCleanup(dispose_viewport_test_widget,editor)
        self.assertTrue(editor.stepped_round.isChecked())
        self.assertTrue(editor.ok.isEnabled(),editor.message.text())
        editor.distance.setValue(1.)
        editor.review()
        self.assertIn(5.,[round(face.radius,6) for face in editor.result_shape.faces()
                          if face.geom_type==cad.GeomType.CYLINDER])
        editor.reject()
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(),graph.to_data())
