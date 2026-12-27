"""Analytic axial rays preserve selected trim, construction direction and last good feet."""
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad
from PySide6 import QtCore,QtTest

from UI.main.sketch_point_surface_panel import DATUM_PICK_ITEM
from UI.model.feature_graph import Feature,feature_dependencies
from UI.model.project_to_surface import SurfaceProjectionReferenceLost,make_axial_ray_projection
from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_planar_point_projection import PlanarPointConstructionDirection
from UI.model.sketch_projection_direction import make_projection_direction
from UI.model.sketch_rational_ray_recipes import CYLINDRICAL_RAY_RECIPE,CONICAL_RAY_RECIPE
from UI.model.snapshot import load_snapshot,save_snapshot
import test_cylindrical_point_projection_panel as controls
from test_conical_point_projection_links import design as graph_design,face_index
from test_sketch_planar_datum_projection import point_params
from test_sketch_planar_point_axis_direction import axis_definition
from test_zz_sweep_native_guides import frozen


def design():
    graph,_,_,_,_,_,datum,_,receiver=graph_design()
    full=frozen('Целый цилиндр',cad.Solid.make_cylinder(5.,8.))
    cylinder=frozen('Сектор цилиндра',cad.Solid.make_cylinder(5.,8.,angle=90.))
    cone=frozen('Сектор усечённого конуса',cad.Solid.make_cone(6.,3.,8.,angle=90.))
    axis=Feature.create('Направление вдоль X','datum_axis',axis_definition(1.,0.,0.))
    graph=graph.inserting(len(graph.features)-1,[full,cylinder,cone,axis])
    graph.edit(datum.id,parameters=point_params(-12.,2.,4.))
    return graph,datum,receiver,full,cylinder,cone,axis


def project(graph,datum,target,*,conical=False,sector=True,vector=(1.,0.,0.)):
    kind=cad.GeomType.CONE if conical else cad.GeomType.CYLINDER
    return make_axial_ray_projection(datum.id,graph.results[datum.id],target.id,graph.results[target.id],
                                    face_index(graph,target,kind),graph.body_names[target.id],
                                    vector=vector,conical=conical,sector=sector)


class AxialRayLinksTest(TestCase):
    def test_two_sector_links_follow_distinct_roots_and_respect_finite_height(self):
        graph,datum,receiver,full,cyl,cone,axis=design()
        straight,cylinder=project(graph,datum,cyl)
        ref=make_projection_direction(axis.id,'axis')
        bound,conical=project(graph,datum,cone,conical=True,vector=PlanarPointConstructionDirection(ref,graph.results))
        self.assertEqual(straight['direction_mode'],CYLINDRICAL_RAY_RECIPE.mode(trimmed=True,named=False,axis=False))
        self.assertEqual(bound['direction_mode'],CONICAL_RAY_RECIPE.mode(trimmed=True,named=False,axis=True))
        self.assertAlmostEqual(cylinder.points[0].X,math.sqrt(21.),places=8)
        self.assertAlmostEqual(conical.points[0].X,math.sqrt(16.25),places=8)
        with self.assertRaisesRegex(SurfaceProjectionReferenceLost,'reviewed periodic or sector'):
            project(graph,datum,full)
        graph.edit(receiver.id,parameters={'entities':[],'links':[straight,bound]})
        self.assertIn(axis.id,feature_dependencies(graph.feature_step(receiver.id)))
        graph.edit(datum.id,parameters=point_params(-12.,2.,8.6))
        self.assertEqual({item.identifier for item in lost_projections(graph,receiver.id)},{straight['id'],bound['id']})
        for actual,last in zip(graph.results[receiver.id].linked_points,(cylinder.points[0],conical.points[0]),strict=True):
            self.assertLess((actual-last).length,2.e-8)
        graph.edit(datum.id,parameters=point_params(-12.,2.,6.))
        self.assertFalse(lost_projections(graph,receiver.id))
        updated=graph.results[receiver.id].linked_points
        self.assertAlmostEqual(updated[0].X,math.sqrt(21.),places=8)
        self.assertAlmostEqual(updated[1].X,math.sqrt(10.0625),places=8)
        with TemporaryDirectory() as folder:
            path,old=(Path(folder)/name for name in ('Два боковых луча.fcad','Не v808.fcad'))
            save_snapshot(path,graph.latest_solid,[],[],feature_graph=graph)
            self.assertEqual(load_snapshot(path,include_feature_graph=True)[-1].to_data(),graph.to_data())
            with ZipFile(path) as src,ZipFile(old,'w') as dst:
                for name in src.namelist():
                    data=src.read(name)
                    if name=='manifest.json':
                        manifest=json.loads(data)
                        self.assertEqual(manifest['version'],809)
                        manifest['version']=808
                        data=json.dumps(manifest)
                    dst.writestr(name,data)
            with self.assertRaisesRegex(ValueError,'Unsupported surface projection archive data'):
                load_snapshot(old)
        graph.edit(axis.id,parameters=axis_definition(-1.,0.,0.))
        lost,=lost_projections(graph,receiver.id)
        self.assertEqual(lost.identifier,bound['id'])
        self.assertEqual(graph.feature_step(receiver.id).parameters['links'][1]['direction_reference'],ref)

    def test_russian_panel_treats_cone_axis_choice_as_live_not_closest(self):
        graph,datum,receiver,_,_,cone,axis=design()
        owner,manager=controls.CylindricalPointPanelTest.shell(self,graph,receiver)
        original=manager.history_edit_graph.to_data()
        self.assertTrue(owner.start_sketch_surface_projection())
        panel=owner.sketch_modifier_panel
        controls.CylindricalPointPanelTest.choose(self,panel,datum.id,DATUM_PICK_ITEM,cone.id,
                                                 face_index(graph,cone,cad.GeomType.CONE))
        driver=panel.direction
        driver.mode.setCurrentIndex(driver.mode.findData('axis'))
        ref=make_projection_direction(axis.id,'axis')
        driver.axis_choice.setCurrentIndex(driver.axis_choice.findData(ref))
        self.assertTrue(panel.apply_button.isEnabled(),panel.message.text())
        self.assertIn('цилиндра или конуса',panel.message.text())
        self.assertAlmostEqual(panel.session.review[3][0],math.sqrt(16.25),places=8)
        driver.axis_reverse.setChecked(True)
        self.assertFalse(panel.apply_button.isEnabled())
        self.assertEqual(manager.history_edit_graph.to_data(),original)
        driver.axis_reverse.setChecked(False)
        QtTest.QTest.mouseClick(panel.apply_button,QtCore.Qt.LeftButton)
        record,=manager.history_edit_graph.feature_step(receiver.id).parameters['links']
        self.assertEqual(record['direction_reference'],ref)
        self.assertEqual(record['direction_mode'],CONICAL_RAY_RECIPE.mode(trimmed=True,named=False,axis=True))
        self.assertTrue(manager._restore_constraint_change())
        self.assertEqual(manager.history_edit_graph.to_data(),original)
