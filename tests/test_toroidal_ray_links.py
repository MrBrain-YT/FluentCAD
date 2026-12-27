"""Directed toroidal links distinguish full, sweep-trimmed and tube-trimmed native rings."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad
from PySide6 import QtCore,QtTest

from UI.main.sketch_point_surface_panel import DATUM_PICK_ITEM
from UI.model.feature_graph import Feature
from UI.model.project_to_surface import make_toroidal_ray_projection,validate_surface_projection
from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_planar_point_projection import PlanarPointConstructionDirection
from UI.model.sketch_projection_direction import make_projection_direction
from UI.model.sketch_rational_ray_recipes import TOROIDAL_RAY_RECIPE
from UI.model.sketch_toroidal_point_projection import TOROIDAL_POINT_REGION
from UI.model.sketch_toroidal_ray import TOROIDAL_RAY_ARCHIVE
from UI.model.snapshot import load_snapshot,save_snapshot
import test_cylindrical_point_projection_panel as controls
from test_sketch_planar_datum_projection import point_params
from test_sketch_planar_point_axis_direction import axis_definition
from test_toroidal_point_projection_links import design as torus_fixture,support


def design():
    graph,targets,_,_,datum,_,receiver=torus_fixture()
    direction=Feature.create('Ось для тора','datum_axis',axis_definition(1.,0.,0.))
    graph=graph.inserting(len(graph.features)-1,[direction])
    graph.edit(datum.id,parameters=point_params(-25.,0.,0.))
    return graph,datum,receiver,targets,direction


def project(graph,datum,target,vector):
    return make_toroidal_ray_projection(datum.id,graph.results[datum.id],*support(graph,target),vector=vector)


class ToroidalRayLinksTest(TestCase):
    def test_four_regions_keep_distinct_first_retained_roots_and_archive(self):
        graph,datum,receiver,targets,direction=design()
        ref=make_projection_direction(direction.id,'axis')
        links=[]
        for target,region,x in zip(targets,('full-ring','incomplete-sweep','incomplete-tube','bounded-both'),
                                   (-13.,7.,-13.,13.),strict=True):
            with self.subTest(region=region):
                link,preview=project(graph,datum,target,PlanarPointConstructionDirection(ref,graph.results))
                self.assertEqual(link[TOROIDAL_POINT_REGION],region)
                self.assertAlmostEqual(preview.points[0].X,x,places=8)
                self.assertEqual(link['direction_mode'],
                                 TOROIDAL_RAY_RECIPE.mode(trimmed=region!='full-ring',named=False,axis=True))
                links.append(link)
        with self.assertRaisesRegex(ValueError,'fixed trim family'):
            validate_surface_projection({**links[-1],TOROIDAL_POINT_REGION:'full-ring'})
        graph.edit(receiver.id,parameters={'entities':[],'links':links})
        graph.edit(direction.id,parameters=axis_definition(0.,0.,1.))
        self.assertEqual({row.identifier for row in lost_projections(graph,receiver.id)},{link['id'] for link in links})
        self.assertEqual([round(p.X,8) for p in graph.results[receiver.id].linked_points],[-13.,7.,-13.,13.])
        graph.edit(direction.id,parameters=axis_definition(1.,0.,0.))
        self.assertFalse(lost_projections(graph,receiver.id))
        with TemporaryDirectory() as directory:
            path,old=(Path(directory)/name for name in ('Луч на торе.fcad','Не v809.fcad'))
            save_snapshot(path,graph.latest_solid,[],[],feature_graph=graph)
            self.assertEqual(load_snapshot(path,include_feature_graph=True)[-1].to_data(),graph.to_data())
            with ZipFile(path) as src,ZipFile(old,'w') as dst:
                for name in src.namelist():
                    data=src.read(name)
                    if name=='manifest.json':
                        manifest=json.loads(data)
                        self.assertEqual(manifest['version'],TOROIDAL_RAY_ARCHIVE)
                        manifest['version']=TOROIDAL_RAY_ARCHIVE-1
                        data=json.dumps(manifest)
                    dst.writestr(name,data)
            with self.assertRaisesRegex(ValueError,'Unsupported surface projection archive data'):
                load_snapshot(old)

    def test_russian_review_previews_last_retained_root_and_undoes_without_switching_modes(self):
        graph,datum,receiver,targets,direction=design()
        owner,manager=controls.CylindricalPointPanelTest.shell(self,graph,receiver)
        baseline=manager.history_edit_graph.to_data()
        self.assertTrue(owner.start_sketch_surface_projection())
        panel=owner.sketch_modifier_panel
        target=targets[-1]
        controls.CylindricalPointPanelTest.choose(self,panel,datum.id,DATUM_PICK_ITEM,target.id,support(graph,target)[2])
        driver=panel.direction
        driver.mode.setCurrentIndex(driver.mode.findData('axis'))
        reference=make_projection_direction(direction.id,'axis')
        driver.axis_choice.setCurrentIndex(driver.axis_choice.findData(reference))
        self.assertTrue(panel.apply_button.isEnabled(),panel.message.text())
        self.assertIn('на торе по направлению построения',panel.message.text())
        self.assertAlmostEqual(panel.session.review[3][0],13.,places=8)
        driver.axis_reverse.setChecked(True)
        self.assertFalse(panel.apply_button.isEnabled())
        self.assertEqual(manager.history_edit_graph.to_data(),baseline)
        driver.axis_reverse.setChecked(False)
        QtTest.QTest.mouseClick(panel.apply_button,QtCore.Qt.LeftButton)
        saved,=manager.history_edit_graph.feature_step(receiver.id).parameters['links']
        self.assertEqual(saved[TOROIDAL_POINT_REGION],'bounded-both')
        self.assertEqual(saved['direction_reference'],reference)
        self.assertTrue(manager._restore_constraint_change())
        self.assertEqual(manager.history_edit_graph.to_data(),baseline)
