"""Full Round applies an exact tangent arc to inclined side walls."""
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock
import zipfile

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Surface
from PySide6 import QtWidgets

import test_fusion_fillet_flow as flow_fixture
from test_round_face_modifications import _brep, _frozen
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.full_round_fillet import EXTENDED_ROUND, full_round_references, preview_full_round_sets
from UI.model.full_round_tapered import TAPERED_FULL_ROUND, TAPERED_FULL_ROUND_VERSION
from UI.model.geometry_references import make_reference
from UI.model.snapshot import load_snapshot, save_snapshot


def wedge(*, tilted=False, asym=False):
    section = cad.Face(cad.Wire.make_polygon([(-8.,-12.,0.),(9. if asym else 8.,-12.,0.),
                                             (5.,0.,0.),(-5.,0.,0.)]))
    if tilted:
        solid = cad.Solid.extrude(section.moved(cad.Pos(0.,0.,-5.)),(0.,0.,26.))
        return solid.split(cad.Plane(origin=(0.,0.,1.),z_dir=(-.1,.08,1.)),keep=cad.Keep.TOP).split(
            cad.Plane(origin=(0.,0.,14.),z_dir=(.13,-.04,1.)), keep=cad.Keep.BOTTOM)
    return cad.Solid.extrude(section,(0.,0.,14.))


def roles(model):
    options = [(i,f) for i,f in enumerate(model.faces()) if f.center().X<10. and f.geom_type==cad.GeomType.PLANE]
    cap, = (i for i,f in options if f.normal_at().Y>.999)
    sides = [i for i,f in options if f.normal_at().Y>.1 and abs(f.normal_at().X)>.6]
    return (cap,*sides)


class TaperedRoundTest(unittest.TestCase):
    def assert_tangent(self,before,after,group):
        curve, = (face for face in after.faces() if face.geom_type==cad.GeomType.CYLINDER)
        native = BRepAdaptor_Surface(curve.wrapped).Cylinder()
        axis_point = cad.Vector(native.Location().Coord())
        radius = native.Radius()
        cap,left,right = [before.faces()[i] for i in group]
        for face in (cap,left,right):
            self.assertAlmostEqual(abs((axis_point-face.center()).dot(face.normal_at())),radius,places=7)
        self.assertAlmostEqual(curve.bounding_box().max.Y,0.)
        self.assertGreater(after.volume,before.volume*.5)
        self.assertLess(after.volume,before.volume)

    def test_exact_tangent_circle_for_parallel_and_oblique_ends(self):
        for tilted,asym in ((False,False),(False,True),(True,True)):
            with self.subTest(tilted=tilted,asym=asym):
                solid = wedge(tilted=tilted,asym=asym)
                before = _brep(solid)
                group = roles(solid)
                result,use_cut = preview_full_round_sets(solid,[group])
                self.assertTrue(use_cut)
                self.assert_tangent(solid,result,group)
                if not asym:
                    radius = next(f.radius for f in result.faces() if f.geom_type==cad.GeomType.CYLINDER)
                    self.assertAlmostEqual(radius,5./(math.sqrt(1.+.25**2)-.25),places=7)
                self.assertEqual(_brep(solid),before)

    def test_material_intrusion_and_wrong_face_are_rejected(self):
        solid = wedge()
        group = roles(solid)
        wrong = next(i for i,f in enumerate(solid.faces()) if f.normal_at().Z>.999)
        with self.assertRaisesRegex(ValueError,'opposite tapered|parallel cap|two parallel sides'):
            preview_full_round_sets(solid,[(group[0],group[1],wrong)])
        drill = cad.Solid.make_cylinder(.5,18.,cad.Plane(origin=(-2.,-3.,-2.)))
        pierced = solid.cut(drill)
        with self.assertRaisesRegex(ValueError,'material|cover'):
            preview_full_round_sets(pierced,[roles(pierced)])

    def test_archive_version_and_mixed_same_batch_preserve_body_identity(self):
        root = _frozen(wedge(tilted=True),cad.Solid.make_box(4.,4.,4.).translate((40.,0.,0.)))
        prefix = FeatureGraph([root])
        shape = prefix.latest_solid
        selections = [roles(shape)]
        ordinary = [i for i,f in enumerate(shape.faces()) if f.center().X>38. and
                    (f.normal_at().Y>.999 or abs(f.normal_at().X)>.999)]
        selections.append(tuple(sorted(ordinary,key=lambda i:-shape.faces()[i].normal_at().Y)))
        names = prefix.body_names[root.id]
        refs = [full_round_references(indices,lambda i:make_reference(root.id,shape,'face',i,names,body_frame=True))
                for indices in selections]
        args = {'full_round_sets':refs,EXTENDED_ROUND:True,TAPERED_FULL_ROUND:True}
        feature = Feature.create('Mixed full round','fillet',args,root.id)
        graph = prefix.inserting(1,[feature])
        self.assertEqual(graph.body_names[feature.id],names)
        self.assertEqual(len(graph.latest_solid.solids()),2)
        with TemporaryDirectory() as work:
            path = Path(work)/'Tapered round.fcad'
            save_snapshot(path,graph.latest_solid,[],[],feature_graph=graph)
            with zipfile.ZipFile(path) as archive:
                files = {name:archive.read(name) for name in archive.namelist()}
            manifest = json.loads(files['manifest.json'])
            self.assertEqual(manifest['version'],TAPERED_FULL_ROUND_VERSION)
            restored = load_snapshot(path,include_feature_graph=True)[-1]
            self.assertAlmostEqual(restored.latest_solid.volume,graph.latest_solid.volume,places=6)
            manifest['version'] -= 1
            files['manifest.json'] = json.dumps(manifest)
            with zipfile.ZipFile(path,'w') as archive:
                for name,value in files.items():
                    archive.writestr(name,value)
            with self.assertRaisesRegex(ValueError,'tapered Full Round archive'):
                load_snapshot(path,include_feature_graph=True)


class TaperedRoundViewportTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        flow_fixture.FusionModifyFlowTest.setUp(self)

    def close_dialog(self):
        flow_fixture.FusionModifyFlowTest.close_dialog(self)

    def test_full_round_command_selects_tapered_walls_and_replays_undo(self):
        source = _frozen(wedge(asym=True))
        graph = FeatureGraph([source])
        owner,manager = self.owner,self.owner.action_manager
        manager.install_parametric_graph(graph,reset_history=True)
        initial = manager.current_part
        flow_fixture.FusionModifyFlowTest.press_f(self,owner.plotter)
        dialog = owner.active_operation_dialog
        dialog.fillet_type.setCurrentIndex(dialog.fillet_type.findData('full_round'))
        manager._get_face_under_mouse = Mock(side_effect=[(i,None) for i in roles(initial)])
        for _ in range(3):
            manager._on_click()
        self.assertIsNotNone(dialog.result_shape,dialog.message.text())
        self.assertIs(manager.current_part,initial)
        dialog.accept()
        result = manager.parametric_graph.features[-1]
        self.assertTrue(result.parameters[TAPERED_FULL_ROUND])
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(),graph.to_data())
