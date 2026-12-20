"""Reviewed normal offsets and prismatic wall replacement, including docked UI."""

from dataclasses import replace
import math
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile
import json

import build123d as cad
import pyvista as pv
from PySide6 import QtCore, QtWidgets

from UI.main.face_edit_dialog import FaceEditDialog
from UI.main.solid_detail_dialog import SolidDetailDialog
from UI.model.ActionManager import ActionManager
from UI.model.exact_face_offset import EXACT_OFFSET_FLAG, exact_face_offset
from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.prismatic_face_offset import PRISMATIC_REPLACEMENT, offset_prismatic_cap, replace_prismatic_cap
from UI.model.round_surface_support import support_of
from UI.model.snapshot import load_snapshot, save_snapshot
from test_round_face_modifications import _box, _brep, _face, _frozen, _index, _native_band, _ref, CONE, CYLINDER, PLANE, SPHERE


def _top(body):
    return next(face for face in body.faces() if face.geom_type==PLANE and face.normal_at().Z>.99)


def _punched(*, blind=False, concave=False):
    base = _box(18.,9.,10.,(-9.,-4.5,-5.))
    cut = [cad.Solid.make_cylinder(2.,5. if blind else 20.,cad.Plane(origin=(3.,0.,1. if blind else -10.))),
           cad.Solid.make_cylinder(1.,20.,cad.Plane(origin=(-3.,0.,-10.)))]
    if concave:
        cut.append(_box(4.,4.,14.,(5.,2.,-7.)))
    return base.cut(*cut).solids()[0]


def _raw_face(body, face):
    return {'kind':'face','index':_index(body,face)}


def _round_caps(body):
    return sorted(round(face.center().Z,8) for face in body.faces() if face.geom_type==PLANE
                  and abs(face.normal_at().Z)>.99)


class PrismaticCapModelTest(unittest.TestCase):
    def test_signed_changes_on_two_openings_in_nonconvex_cap_preserve_material_and_holes(self):
        for concave in (False,True):
            source=_punched(concave=concave)
            before=_brep(source)
            cap=_top(source)
            for distance in (-2.25,1.5):
                with self.subTest(concave=concave,distance=distance):
                    out=offset_prismatic_cap(source,cap,distance)
                    self.assertAlmostEqual(out.volume,source.volume+cap.area*distance)
                    self.assertEqual(len(out.faces()),len(source.faces()))
                    self.assertEqual(len(_top(out).inner_wires()),2)
                    self.assertAlmostEqual(_top(out).area,cap.area)
                    self.assertAlmostEqual(_top(out).center().Z,5.+distance)
                    self.assertFalse(out.is_inside((3.,0.,5.+distance-.1)))
                    self.assertFalse(out.is_inside((-3.,0.,5.+distance-.1)))
                    self.assertTrue(out.is_inside((0.,2.,5.+distance-.1)))
            self.assertEqual(_brep(source),before)

    def test_blind_hole_bottom_and_tilted_side_block_unsafe_moves(self):
        stock=_punched(blind=True)
        cap=_top(stock)
        before=_brep(stock)
        with self.assertRaisesRegex(ValueError,'cross|outside|topology|preserve'):
            offset_prismatic_cap(stock,cap,-4.5)
        self.assertEqual(before,_brep(stock))
        cone=_native_band(CONE)
        with self.assertRaisesRegex(ValueError,'perpendicular'):
            offset_prismatic_cap(cone,_top(cone),.7)

    def test_replacement_plane_coverage_is_distinct_from_parallel_cap_mode(self):
        source=_punched()
        cap=_top(source)
        plane=cad.Plane(origin=(0.,0.,7.))
        too_small=cad.Face.make_rect(2.,2.,plane)
        with self.assertRaisesRegex(ValueError,'does not cover'):
            replace_prismatic_cap(source,cap,too_small)
        enlarged=replace_prismatic_cap(source,cap,too_small,extend=True)
        self.assertAlmostEqual(enlarged.volume,source.volume+2.*cap.area)
        self.assertEqual(len(_top(enlarged).inner_wires()),2)
        with self.assertRaisesRegex(ValueError,'parallel'):
            replace_prismatic_cap(source,cap,cad.Plane(origin=(0,0,9),z_dir=(.1,0.,1.)))


class ExactOffsetModelTest(unittest.TestCase):
    def test_cone_moves_by_true_normal_distance_not_radial_distance(self):
        source=_native_band(CONE)
        before=_brep(source)
        face=_face(source,CONE)
        for d in (-.6,.8):
            with self.subTest(distance=d):
                result, touched=exact_face_offset(source,[_index(source,face)],d)
                self.assertEqual(touched,(0,))
                saved=support_of(_face(source,CONE))
                made=support_of(_face(result,CONE))
                radial=d*math.hypot(1.,saved.slope)
                self.assertAlmostEqual(made.base_radius-saved.base_radius,radial)
                self.assertAlmostEqual(made.slope,saved.slope)
                self.assertEqual(_round_caps(result),[-4.,4.])
        self.assertEqual(before,_brep(source))

    def test_outer_sphere_and_internal_bore_use_opposite_geometric_radius_signs(self):
        sphere=_native_band(SPHERE)
        stock=_punched()
        collateral=_box(3.,4.,5.,(30,0,0))
        whole=cad.Part([sphere,stock,collateral])
        bore=next(face for face in stock.faces() if face.geom_type==CYLINDER and face.radius>1.5)
        indices=[_index(whole,_face(sphere,SPHERE)),_index(whole,bore)]
        for d in (-.5,.75):
            with self.subTest(distance=d):
                result,touched=exact_face_offset(whole,indices,d)
                self.assertEqual(touched,(0,1))
                self.assertAlmostEqual(result.solids()[0].volume,4./3.*math.pi*(4.+d)**3)
                expected=stock.volume+10.*math.pi*(4.-(2.-d)**2)
                self.assertAlmostEqual(result.solids()[1].volume,expected)
                self.assertTrue(result.solids()[2].is_same(collateral))
                self.assertEqual(sorted(round(face.radius,7) for face in result.solids()[1].faces()
                                        if face.geom_type==CYLINDER),[1.,2.-d])
        with self.assertRaisesRegex(ValueError,'collapse'):
            exact_face_offset(whole,indices,2.)

    def test_several_planar_supports_move_in_one_result_and_reject_mixed_round_same_body(self):
        stock=_box(6.,8.,10.,(0.,0.,0.))
        ids=[i for i,f in enumerate(stock.faces()) if f.normal_at().Z>.99 or f.normal_at().X>.99]
        result,_=exact_face_offset(stock,ids,1.5)
        self.assertAlmostEqual(result.volume,7.5*8.*11.5)
        self.assertAlmostEqual(result.bounding_box().max.X,7.5)
        self.assertAlmostEqual(result.bounding_box().max.Z,11.5)
        barrel=_native_band(CYLINDER)
        a,b=_top(barrel),_face(barrel,CYLINDER)
        with self.assertRaisesRegex(ValueError,'one complete round'):
            exact_face_offset(barrel,[_index(barrel,a),_index(barrel,b)],.5)

    def test_stable_face_scope_formula_archive_and_failure_restore(self):
        original=_frozen(_punched(),_box(4.,6.,8.,(25.,0.,0.)))
        graph=FeatureGraph([original],{'offset_distance':'.5'})
        cap=_top(graph.latest_solid.solids()[0])
        args={'faces':[{'kind':'face','reference':_ref(graph,original,cap)}],
              'distance':'offset_distance','tangent_chain':False,EXACT_OFFSET_FLAG:True}
        feature=Feature.create('Verified cap move','press_pull',args,original.id)
        built=graph.inserting(1,[feature])
        self.assertEqual(built.reviewed_touched[feature.id],graph.body_names[original.id][:1])
        self.assertEqual(built.body_names[feature.id],graph.body_names[original.id])
        self.assertAlmostEqual(_top(built.latest_solid.solids()[0]).center().Z,5.5)
        with tempfile.TemporaryDirectory() as loc:
            file=Path(loc)/'offset.fcad'
            save_snapshot(file,built.latest_solid,[],[],feature_graph=built)
            with ZipFile(file) as archive:
                manifest=json.loads(archive.read('manifest.json'))
                members={n:archive.read(n) for n in archive.namelist()}
            self.assertEqual(manifest['version'],228)
            restored=load_snapshot(file,include_feature_graph=True)[-1]
            manifest['version']=227
            members['manifest.json']=json.dumps(manifest)
            with ZipFile(file,'w') as archive:
                for n,v in members.items():
                    archive.writestr(n,v)
            with self.assertRaisesRegex(ValueError,'exact face offset format'):
                load_snapshot(file)
        restored.set_parameters({'offset_distance':'-.8'})
        self.assertAlmostEqual(_top(restored.latest_solid.solids()[0]).center().Z,4.2)
        graph_state=restored.to_data()
        with self.assertRaises(ValueError):
            restored.set_parameters({'offset_distance':'-15'})
        self.assertEqual(restored.to_data(),graph_state)
        with self.assertRaisesRegex(ValueError,'Invalid native exact'):
            built.replacing(replace(feature,parameters=args|{EXACT_OFFSET_FLAG:False}))


class PrismaticReviewTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def fixture(self):
        root=_frozen(_punched(),_box(4.,6.,8.,(25.,0.,0.)))
        plane=Feature.create('Reviewed cap station','datum_plane',{'origin':[0.,0.,4.]})
        graph=FeatureGraph([root,plane])
        plotter=pv.Plotter(off_screen=True)
        self.addCleanup(plotter.close)
        manager=ActionManager(plotter)
        manager.install_parametric_graph(graph,record=False)
        manager.selected_face_ids={_index(manager.current_part,_top(manager.current_part.solids()[0]))}
        plotter.show(auto_close=False)
        window=QtWidgets.QMainWindow()

        def release():
            window.close()
            window.deleteLater()
            QtCore.QCoreApplication.sendPostedEvents(window,QtCore.QEvent.DeferredDelete)

        self.addCleanup(release)
        return root,plane,graph,manager,window

    def test_replacement_dialog_review_cancel_edit_and_single_undo(self):
        root,plane,graph,manager,window=self.fixture()
        dialog=FaceEditDialog(manager,'replace_face',window)
        choice=next(i for i in range(dialog.replacement.count()) if
                    isinstance(data:=dialog.replacement.itemData(i),dict) and data.get('feature_id')==plane.id)
        dialog.replacement.setCurrentIndex(choice)
        dialog.prismatic.setChecked(True)
        self.assertTrue(dialog.ok.isEnabled(),dialog.message.text())
        replacement=dialog.candidate.features[-1]
        self.assertIs(replacement.parameters[PRISMATIC_REPLACEMENT],True)
        self.assertEqual(feature_dependencies(replacement),{root.id,plane.id})
        self.assertAlmostEqual(_top(dialog.result_shape.solids()[0]).center().Z,4.)
        self.assertIs(manager.parametric_graph,graph)
        dialog.reject()
        self.assertFalse(manager.graph_undo)
        self.assertIs(manager.parametric_graph,graph)
        self.assertNotIn('face-edit-preview',manager.plotter.actors)

        accepted=FaceEditDialog(manager,'replace_face',window)
        accepted.replacement.setCurrentIndex(choice)
        accepted.prismatic.setChecked(True)
        accepted.accept()
        self.assertEqual(accepted.result(),QtWidgets.QDialog.Accepted)
        manager.install_parametric_graph(accepted.candidate)
        self.assertEqual(len(manager.graph_undo),1)
        self.assertAlmostEqual(_top(manager.current_part.solids()[0]).center().Z,4.)
        change=manager.parametric_graph.features[-1]
        review=FaceEditDialog(manager,'replace_face',window,editing=change)
        self.assertTrue(review.prismatic.isChecked())
        self.assertAlmostEqual(_top(review.result_shape.solids()[0]).center().Z,4.)
        review.reject()
        self.assertTrue(manager.undo_solid())
        self.assertAlmostEqual(_top(manager.current_part.solids()[0]).center().Z,5.)
        self.assertTrue(manager.redo_solid())
        self.assertAlmostEqual(_top(manager.current_part.solids()[0]).center().Z,4.)

    def test_press_pull_checkbox_pins_reviewed_faces_and_never_uses_legacy_fallback(self):
        _,_,graph,manager,window=self.fixture()
        with patch('UI.main.solid_detail_dialog.create_operation_handles',return_value=None):
            dialog=SolidDetailDialog(manager,'press_pull',window)
        option=dialog.controls[EXACT_OFFSET_FLAG]
        self.assertFalse(option.isChecked())
        self.assertNotIn(EXACT_OFFSET_FLAG,dialog.parameters())
        option.setChecked(True)
        dialog.controls['distance'].setValue(1.25)
        dialog.update_preview()
        self.assertIsNotNone(dialog.result_shape,dialog.message.text())
        parameters=dialog.parameters()
        self.assertTrue(parameters[EXACT_OFFSET_FLAG])
        self.assertIs(parameters['faces'][0]['reference']['body_frame'],True)
        self.assertAlmostEqual(_top(dialog.result_shape.solids()[0]).center().Z,6.25)
        self.assertIs(manager.parametric_graph,graph)
        dialog.reject()
        self.assertFalse(manager.graph_undo)
        self.assertAlmostEqual(_top(manager.current_part.solids()[0]).center().Z,5.)
