"""Nonconvex uniform extrusions retain original cap depth and untouched openings."""
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
import zipfile

import build123d as cad
from PySide6 import QtWidgets
from shiboken6 import isValid

import test_fusion_fillet_flow as flow_fixture
from test_round_face_modifications import _brep, _frozen
from test_sketch_scene_constraints import dispose_viewport_test_widget
from test_zz_move_face_groups import record
from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.geometry_references import make_reference
from UI.model.move_face_groups import FaceMotion, MOVE_FACE_GROUPS
from UI.model.prismatic_side_walls import PRISMATIC_SIDE_WALLS, PRISMATIC_SIDE_WALLS_VERSION, WallTarget, replace_prismatic_side_walls
from UI.model.snapshot import load_snapshot, save_snapshot


def stock(*,holes=True,rectangular=False):
    loop = cad.Wire.make_polygon([(-8.,-8.,0.),(8.,-8.,0.),(8.,0.,0.),(0.,0.,0.),(0.,8.,0.),(-8.,8.,0.)])
    apertures = [cad.Wire.make_circle(1.,cad.Plane(origin=(-4.,-4.,0.)))] if holes else []
    if rectangular:
        apertures.append(cad.Wire.make_polygon([(2.,-6.,0.),(5.,-6.,0.),(5.,-2.,0.),(2.,-2.,0.)]))
    return cad.Solid.extrude(cad.Face(loop,apertures),(0.,0.,10.))


def wall(shape, *, x=8.):
    return next(f for f in shape.faces() if f.geom_type == cad.GeomType.PLANE and abs(f.center().X-x) < 1.e-7
                and f.normal_at().X > .999)


def face_id(shape, query):
    return next(i for i,f in enumerate(shape.faces()) if query.is_same(f))


class PrismSideWallsTest(unittest.TestCase):
    def test_move_exterior_reentrant_outline_and_keep_round_hole(self):
        for holes in (False,True):
            body = stock(holes=holes)
            before = _brep(body)
            target = cad.Plane(origin=(10.,0.,0.),z_dir=(1.,0.,0.))
            edited = replace_prismatic_side_walls(body,[WallTarget(wall(body),target)])
            self.assertAlmostEqual(edited.volume,(208.-(math.pi if holes else 0.))*10.,places=6)
            self.assertAlmostEqual(edited.bounding_box().max.X,10.)
            self.assertAlmostEqual(edited.bounding_box().size.Z,10.)
            self.assertFalse(edited.is_inside((4.,4.,5.)))
            self.assertEqual(len([f for f in edited.faces() if f.geom_type == cad.GeomType.CYLINDER]),int(holes))
            self.assertEqual(_brep(body),before)

    def test_change_one_rectangular_aperture_without_moving_another(self):
        body = stock(rectangular=True)
        interior = wall(body,x=2.)
        tool = cad.Plane(origin=(1.,0.,0.),z_dir=(1.,0.,0.))
        result = replace_prismatic_side_walls(body,[WallTarget(interior,tool)])
        self.assertAlmostEqual(body.volume-result.volume,40.,places=6)
        self.assertFalse(result.is_inside((1.5,-4.,5.)))
        self.assertTrue(result.is_inside((.6,-4.,5.)))
        self.assertFalse(result.is_inside((-4.,-4.,5.)))
        self.assertEqual(len(result.faces()),len(body.faces()))

    def test_bad_finite_tool_crossing_or_tilt_fails_closed(self):
        body = stock(rectangular=True)
        before = _brep(body)
        face = wall(body)
        plane = cad.Plane(origin=(10.,0.,0.),z_dir=(1.,0.,0.))
        with self.assertRaisesRegex(ValueError,'does not cover'):
            replace_prismatic_side_walls(body,[WallTarget(face,plane,cad.Face.make_rect(2.,2.,plane))])
        large = cad.Face.make_rect(40.,40.,plane)
        self.assertTrue(replace_prismatic_side_walls(body,[WallTarget(face,plane,large)]).is_valid)
        with self.assertRaisesRegex(ValueError,'parallel to the extrusion'):
            replace_prismatic_side_walls(body,[WallTarget(face,cad.Plane(origin=(10.,0.,0.),z_dir=(1.,0.,.1)))])
        with self.assertRaisesRegex(ValueError,'outside boundary'):
            replace_prismatic_side_walls(body,[WallTarget(face,cad.Plane(origin=(4.,0.,0.),z_dir=(1.,0.,0.)))])
        self.assertEqual(_brep(body),before)

    def test_replacement_datum_replay_and_snapshot_version(self):
        root = _frozen(stock(),cad.Solid.make_box(2.,2.,2.).translate((40.,0.,0.)))
        datum = Feature.create('Side wall plane','datum_plane',
                               {'origin':['newside',0.,0.], 'normal':[1.,0.,0.], 'x_dir':[0.,1.,0.]})
        prefix = FeatureGraph([root,datum],{'newside':'10 mm'})
        names = prefix.body_names[root.id]
        idx = face_id(prefix.latest_solid,wall(prefix.latest_solid))
        reference = make_reference(root.id,prefix.latest_solid,'face',idx,names,body_frame=True)
        reference['track_survivors'] = False
        feature = Feature.create('New straight side','replace_face',{PRISMATIC_SIDE_WALLS:True,
                        'replacement_sets':[{'target_faces':[reference],
                        'replacement':{'kind':'plane','feature_id':datum.id},'extend_replacement':True}]},root.id)
        self.assertEqual(feature_dependencies(feature),{root.id,datum.id})
        graph = prefix.inserting(2,[feature])
        graph.set_parameters({'newside':'11 mm'})
        self.assertEqual(graph.body_names[feature.id],names)
        self.assertTrue(graph.latest_solid.solids()[-1].is_same(graph.results[root.id].solids()[-1]))
        self.assertAlmostEqual(graph.latest_solid.solids()[0].volume,(216.-math.pi)*10.,places=6)
        with TemporaryDirectory() as work:
            path = Path(work)/'Prismatic side wall.fcad'
            save_snapshot(path,graph.latest_solid,[],[],feature_graph=graph)
            with zipfile.ZipFile(path) as archive:
                files = {name:archive.read(name) for name in archive.namelist()}
            manifest = json.loads(files['manifest.json'])
            self.assertEqual(manifest['version'],PRISMATIC_SIDE_WALLS_VERSION)
            restored = load_snapshot(path,include_feature_graph=True)[-1]
            self.assertEqual(restored.body_names[feature.id],names)
            manifest['version'] -= 1
            files['manifest.json'] = json.dumps(manifest)
            with zipfile.ZipFile(path,'w') as archive:
                for name,value in files.items():
                    archive.writestr(name,value)
            with self.assertRaisesRegex(ValueError,'prismatic side wall edit archive'):
                load_snapshot(path,include_feature_graph=True)

    def test_grouped_motion_changes_two_different_rims_at_once(self):
        root = _frozen(stock(rectangular=True))
        graph = FeatureGraph([root])
        source = graph.latest_solid
        indices = [face_id(source,wall(source,x=x)) for x in (8.,2.)]
        jobs = [FaceMotion((indices[0],),(2.,0.,0.),(0.,0.,0.),(0.,0.,0.)),
                FaceMotion((indices[1],),(-1.,0.,0.),(0.,0.,0.),(0.,0.,0.))]
        rows = [record(source,root.id,graph.body_names[root.id],job) for job in jobs]
        step = Feature.create('Independent prismatic walls','move_planar_faces',
                              {PRISMATIC_SIDE_WALLS:True,MOVE_FACE_GROUPS:rows},root.id)
        built = graph.inserting(1,[step])
        self.assertAlmostEqual(built.latest_solid.volume-source.volume,120.,places=6)
        self.assertEqual(built.body_names[step.id],graph.body_names[root.id])


class PrismWallViewportTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        flow_fixture.FusionModifyFlowTest.setUp(self)

    def close_dialog(self):
        flow_fixture.FusionModifyFlowTest.close_dialog(self)

    def close_owned(self, dialog):
        if dialog is not None and isValid(dialog) and self.owner.active_operation_dialog is dialog:
            dialog.reject()
        dispose_viewport_test_widget(dialog)

    def test_move_face_concave_stock_one_step_preview_and_undo(self):
        root = _frozen(stock())
        graph = FeatureGraph([root])
        owner,manager = self.owner,self.owner.action_manager
        manager.install_parametric_graph(graph,reset_history=True)
        source = manager.current_part
        selected = face_id(source,wall(source))
        manager.selected_face_ids={selected}
        manager.selected_face_id=selected
        panel = owner.open_face_edit('move_planar_faces')
        self.addCleanup(self.close_owned,panel)
        panel.motion['translation'][0].setValue(2.)
        self.assertFalse(panel.ok.isEnabled())
        panel.prismatic_sides.setChecked(True)
        self.assertTrue(panel.ok.isEnabled(),panel.message.text())
        self.assertIs(manager.current_part,source)
        self.assertTrue(panel.parameters()[PRISMATIC_SIDE_WALLS])
        panel.ok.click()
        step = manager.parametric_graph.features[-1]
        editor = owner.open_face_edit('move_planar_faces',editing=step)
        self.addCleanup(self.close_owned,editor)
        self.assertTrue(editor.prismatic_sides.isChecked())
        self.assertTrue(editor.ok.isEnabled(),editor.message.text())
        editor.reject()
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(),graph.to_data())
