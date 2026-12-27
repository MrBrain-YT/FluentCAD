"""A native planar-face direction follows its model pose and retains a real witness."""
import json
from unittest.mock import patch
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad
from PySide6 import QtCore,QtTest
from UI.main.sketch_point_surface_panel import DATUM_PICK_ITEM
import test_cylindrical_point_projection_panel as controls

from UI.model.feature_graph import Feature,feature_dependencies
from UI.model.legacy_conversion import encode_body
from UI.model.project_to_surface import make_axial_ray_projection
from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_point_ray_guide import POINT_RAY_GEOMETRY_GUIDE_ARCHIVE,PointRayGeometryGuide
from UI.model.sketch_projection_direction import make_projection_model_direction
from UI.model.sketch_projection_model_direction import make_model_direction
from UI.model.snapshot import load_snapshot,save_snapshot
from test_axial_ray_links import design,face_index


def fixture():
    graph,datum,receiver,_,target,_,_=design()
    seed=Feature.create('Направляющий брусок','frozen_body',{'brep':encode_body(cad.Box(2.,3.,4.))})
    guide=Feature.create('Положение направляющего бруска','move',{'translation':[12.,6.,0.]},seed.id)
    graph=graph.inserting(len(graph.features)-1,[seed,guide])
    slot,=(i for i,face in enumerate(graph.results[guide.id].faces()) if face.normal_at().X>.99)
    return graph,datum,receiver,target,guide,slot


def direction(graph,guide,slot,*,reverse=False):
    witness=make_model_direction(guide.id,graph.results[guide.id],graph.body_names[guide.id],('model_face',slot))
    return make_projection_model_direction(guide.id,witness,reverse)


def project(graph,datum,target,reference):
    witness=PointRayGeometryGuide(reference,graph.results,graph.body_names)
    return make_axial_ray_projection(
        datum.id,graph.results[datum.id],target.id,graph.results[target.id],face_index(graph,target,cad.GeomType.CYLINDER),
        graph.body_names[target.id],vector=witness,conical=False,sector=True)


class DirectedPointGeometryGuideTest(TestCase):
    def test_russian_geometry_selector_hides_manual_vector_and_saves_body_frame(self):
        graph,datum,receiver,target,guide,slot=fixture()
        owner,manager=controls.CylindricalPointPanelTest.shell(self,graph,receiver)
        baseline=manager.history_edit_graph.to_data()
        self.assertTrue(owner.start_sketch_surface_projection())
        panel=owner.sketch_modifier_panel
        controls.CylindricalPointPanelTest.choose(self,panel,datum.id,DATUM_PICK_ITEM,target.id,
                                                 face_index(graph,target,cad.GeomType.CYLINDER))
        widget=panel.direction
        widget.mode.setCurrentIndex(widget.mode.findData('guide'))
        self.assertTrue(widget.world.isHidden())
        self.assertFalse(widget.geometry_source.isHidden())
        self.assertFalse(panel.apply_button.isEnabled())
        selector=widget.geometry_source
        selector.feature.setCurrentIndex(selector.feature.findData(guide.id))
        row=next(i for i in range(selector.axis.count()) if tuple(selector.axis.itemData(i))==('model_face',slot))
        selector.axis.setCurrentIndex(row)
        self.assertTrue(panel.apply_button.isEnabled(),panel.message.text())
        self.assertAlmostEqual(panel.session.review[3][0],21.**.5,places=8)
        reference=direction(graph,guide,slot)
        self.assertEqual(selector.reference(),reference)
        selector.reverse.setChecked(True)
        self.assertFalse(panel.apply_button.isEnabled())
        self.assertEqual(manager.history_edit_graph.to_data(),baseline)
        selector.reverse.setChecked(False)
        QtTest.QTest.mouseClick(panel.apply_button,QtCore.Qt.LeftButton)
        saved,=manager.history_edit_graph.feature_step(receiver.id).parameters['links']
        self.assertEqual(saved['direction_reference'],reference)
        self.assertTrue(manager._restore_constraint_change())
        self.assertEqual(manager.history_edit_graph.to_data(),baseline)

    def test_model_guide_pick_closes_cleanly_and_uses_only_the_chosen_model(self):
        graph,datum,receiver,target,guide,slot=fixture()
        owner,manager=controls.CylindricalPointPanelTest.shell(self,graph,receiver)
        baseline=manager.history_edit_graph.to_data()
        self.assertTrue(owner.start_sketch_surface_projection())
        panel=owner.sketch_modifier_panel
        controls.CylindricalPointPanelTest.choose(self,panel,datum.id,DATUM_PICK_ITEM,target.id,
                                                 face_index(graph,target,cad.GeomType.CYLINDER))
        widget=panel.direction
        widget.mode.setCurrentIndex(widget.mode.findData('guide'))
        selector=widget.geometry_source
        selector.feature.setCurrentIndex(selector.feature.findData(guide.id))
        selector.axis.setCurrentIndex(next(i for i in range(selector.axis.count())
                                           if tuple(selector.axis.itemData(i))[0]=='model_face'))
        session=panel.session
        with patch('UI.main.sketch_point_surface_panel.SketchProjectionDirectionPicker') as picker:
            active=picker.return_value
            active.feature_id,active.kind,active.shape=guide.id,'model_face',session.graph.results[guide.id]
            active.actor.GetBounds.return_value=(0,1,0,1,0,1)
            selector.pick.click()
            picker.assert_called_once_with(manager,guide.id,active.shape,'model_face')
            self.assertTrue(selector.pick_active)
            self.assertFalse(panel.apply_button.isEnabled())
            self.assertIsNone(session.review)
            selector.pick_cancel.click()
            active.close.assert_called_once()
            self.assertFalse(selector.pick_active)
            selector.pick.click()
            active.picked.return_value=slot
            self.assertTrue(session.apply())
            self.assertFalse(selector.pick_active)
            self.assertTrue(panel.apply_button.isEnabled(),panel.message.text())
            self.assertEqual(selector.reference(),direction(graph,guide,slot))
            self.assertEqual(manager.history_edit_graph.to_data(),baseline)
            QtTest.QTest.mouseClick(panel.apply_button,QtCore.Qt.LeftButton)
        record,=manager.history_edit_graph.feature_step(receiver.id).parameters['links']
        self.assertEqual(record['direction_reference'],direction(graph,guide,slot))

    def test_body_frame_direction_rebuilds_on_rotation_and_native_archive_requires_v811(self):
        graph,datum,receiver,target,guide,slot=fixture()
        reference=direction(graph,guide,slot)
        link,preview=project(graph,datum,target,reference)
        self.assertAlmostEqual(preview.points[0].X,21.**.5,places=8)
        self.assertEqual(link['direction_reference'],reference)
        body_ref=link['direction_reference']['model']['reference']
        self.assertEqual(body_ref['body_id'],graph.body_names[guide.id][0])
        self.assertTrue(body_ref['body_frame'])
        graph.edit(receiver.id,parameters={'entities':[],'links':[link]})
        self.assertIn(guide.id,feature_dependencies(graph.feature_step(receiver.id)))
        graph.edit(guide.id,parameters={'translation':[12.,6.,0.],'rotation':[0.,0.,180.]})
        row,=lost_projections(graph,receiver.id)
        self.assertIn('misses the retained',row.issue)
        self.assertLess((graph.results[receiver.id].linked_points[0]-preview.points[0]).length,2.e-8)
        graph.edit(guide.id,parameters={'translation':[10.,1.,0.],'rotation':[0.,0.,0.]})
        self.assertFalse(lost_projections(graph,receiver.id))
        rescued,=graph.feature_step(receiver.id).parameters['links']
        self.assertEqual(rescued['direction_reference'],reference)
        with TemporaryDirectory() as folder:
            path,old=(Path(folder)/name for name in ('Без потери направляющей.fcad','Не v810.fcad'))
            save_snapshot(path,graph.latest_solid,[],[],feature_graph=graph)
            self.assertEqual(load_snapshot(path,include_feature_graph=True)[-1].to_data(),graph.to_data())
            with ZipFile(path) as src,ZipFile(old,'w') as dst:
                for name in src.namelist():
                    data=src.read(name)
                    if name=='manifest.json':
                        manifest=json.loads(data)
                        self.assertEqual(manifest['version'],POINT_RAY_GEOMETRY_GUIDE_ARCHIVE)
                        manifest['version']=POINT_RAY_GEOMETRY_GUIDE_ARCHIVE-1
                        data=json.dumps(manifest)
                    dst.writestr(name,data)
            with self.assertRaisesRegex(ValueError,'Unsupported surface projection archive data'):
                load_snapshot(old)
