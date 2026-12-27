"""Directed spherical sector links keep the first retained root and save separately from Closest Point."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile
import json

import build123d as cad
from PySide6 import QtCore,QtTest

from UI.main.sketch_point_surface_panel import DATUM_PICK_ITEM
from UI.model.project_to_surface import make_spherical_ray_projection
from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_rational_ray_recipes import SPHERICAL_RAY_RECIPE
from UI.model.sketch_spherical_ray import SPHERICAL_RAY_ARCHIVE
from UI.model.snapshot import load_snapshot,save_snapshot
import test_cylindrical_point_projection_panel as controls
from test_sketch_planar_datum_projection import point_params
from test_sketch_spherical_point_projection import geographic
from test_spherical_point_projection_links import design,face_index
from test_zz_sweep_native_guides import frozen


class SphericalRayLinksTest(TestCase):
    def test_russian_forward_control_hits_far_retained_sector_and_saves_v807(self):
        graph,_,_,_,_,_,_,datum,_,receiver=design()
        frame=cad.Plane.XY
        target=frozen('Сектор с двумя меридианами',cad.Solid.make_sphere(13.,frame,-90,90,90))
        graph=graph.inserting(len(graph.features)-1,[target])
        source=geographic(frame,25.,225.,0.)
        vector=-source.normalized()
        graph.edit(datum.id,parameters=point_params(*source))
        index=face_index(graph,target,cad.GeomType.SPHERE)
        reference,preview=make_spherical_ray_projection(
            datum.id,graph.results[datum.id],target.id,graph.results[target.id],index,graph.body_names[target.id],
            vector=tuple(vector),sector=True)
        target_world=geographic(frame,13.,45.,0.)
        self.assertLess((preview.points[0]-target_world).length,2.e-8)
        owner,manager=controls.CylindricalPointPanelTest.shell(self,graph,receiver)
        baseline=manager.history_edit_graph.to_data()
        self.assertTrue(owner.start_sketch_surface_projection())
        panel=owner.sketch_modifier_panel
        controls.CylindricalPointPanelTest.choose(self,panel,datum.id,DATUM_PICK_ITEM,target.id,index)
        direction=panel.direction
        direction.mode.setCurrentIndex(direction.mode.findData('vector'))
        for axis,value in zip('XYZ',vector,strict=True):
            direction.components[axis].setText(format(value,'.16g'))
        self.assertTrue(panel.apply_button.isEnabled(),panel.message.text())
        self.assertLess((cad.Vector(panel.session.review[3])-target_world).length,2.e-8)
        QtTest.QTest.mouseClick(direction.flip,QtCore.Qt.LeftButton)
        self.assertFalse(panel.apply_button.isEnabled())
        self.assertEqual(manager.history_edit_graph.to_data(),baseline)
        QtTest.QTest.mouseClick(direction.flip,QtCore.Qt.LeftButton)
        QtTest.QTest.mouseClick(panel.apply_button,QtCore.Qt.LeftButton)
        after=manager.history_edit_graph
        saved,=after.feature_step(receiver.id).parameters['links']
        self.assertEqual(saved['direction_mode'],SPHERICAL_RAY_RECIPE.mode(trimmed=True,named=False,axis=False))
        self.assertEqual(saved['target_face'],reference['target_face'])
        self.assertFalse(lost_projections(after,receiver.id))
        with TemporaryDirectory() as folder:
            path=Path(folder)/'Сектор вдоль вектора.fcad'
            save_snapshot(path,after.latest_solid,[],[],feature_graph=after)
            self.assertEqual(load_snapshot(path,include_feature_graph=True)[-1].to_data(),after.to_data())
            with ZipFile(path) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'],SPHERICAL_RAY_ARCHIVE)
        self.assertTrue(manager._restore_constraint_change())
        self.assertEqual(manager.history_edit_graph.to_data(),baseline)
