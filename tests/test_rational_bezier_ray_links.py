"""Bézier ray links retain separate surface type, proper trim and axis identity."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad
from PySide6 import QtCore,QtTest

from UI.main.sketch_point_surface_panel import DATUM_PICK_ITEM
from UI.model.feature_graph import Feature
from UI.model.project_to_surface import make_rational_bezier_ray_projection,validate_surface_projection
from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_planar_point_projection import PlanarPointConstructionDirection
from UI.model.sketch_projection_direction import make_projection_direction
from UI.model.sketch_rational_bezier_ray import RATIONAL_BEZIER_RAY_ARCHIVE
from UI.model.sketch_rational_ray_recipes import BEZIER_RAY_RECIPE
from UI.model.snapshot import load_snapshot,save_snapshot
import test_cylindrical_point_projection_panel as controls
from test_rational_bezier_point_links import design,top_cap
from test_sketch_planar_datum_projection import point_params
from test_sketch_rational_bezier_point_projection import weighted
from test_sketch_planar_point_axis_direction import axis_definition


def fixture():
    graph,_,_,datum,_,receiver,full,trim,_,_=design()
    chart=weighted(frame=cad.Plane.XY)
    hit=cad.Vector(chart.Value(.43,.6).Coord())
    graph.edit(datum.id,parameters=point_params(*(hit+cad.Vector(0,0,3))))
    axis=Feature.create('Ось для Безье','datum_axis',axis_definition(0.,0.,-2.))
    graph=graph.inserting(len(graph.features)-1,[axis])
    return graph,chart,datum,receiver,full,trim,axis,hit


def project(graph,source,target,vector,*,subtrim):
    return make_rational_bezier_ray_projection(
        source.id,graph.results[source.id],target.id,graph.results[target.id],
        top_cap(graph,target),graph.body_names[target.id],vector=vector,subtrim=subtrim)


class RationalBezierRayLinksTest(TestCase):
    def test_full_fixed_and_trim_axis_links_roundtrip_without_snapping_when_trim_misses(self):
        graph,chart,datum,receiver,full,trim,axis,expected=fixture()
        plain,_=project(graph,datum,full,[0.,0.,-1.],subtrim=False)
        reference=make_projection_direction(axis.id,'axis')
        bounded,foot=project(graph,datum,trim,PlanarPointConstructionDirection(reference,graph.results),subtrim=True)
        self.assertEqual(bounded['direction_mode'],BEZIER_RAY_RECIPE.mode(trimmed=True,named=False,axis=True))
        self.assertEqual(bounded['direction_reference'],reference)
        self.assertLess((foot.points[0]-expected).length,2.e-8)
        with self.assertRaisesRegex(ValueError,'Unexpected fields'):
            validate_surface_projection({**bounded,'rational_bspline_ray_openings':0})
        graph.edit(receiver.id,parameters={'entities':[],'links':[plain,bounded]})
        outside=cad.Vector(chart.Value(.92,.55).Coord())
        graph.edit(datum.id,parameters=point_params(*(outside+cad.Vector(0,0,3))))
        issue,=lost_projections(graph,receiver.id)
        self.assertEqual(issue.identifier,bounded['id'])
        fixed,last=graph.results[receiver.id].linked_points
        self.assertLess((fixed-outside).length,2.e-8)
        self.assertLess((last-expected).length,2.e-8)

        with TemporaryDirectory() as directory:
            path,old=(Path(directory)/name for name in ('Луч Безье.fcad','Не v805.fcad'))
            save_snapshot(path,graph.latest_solid,[],[],feature_graph=graph)
            again=load_snapshot(path,include_feature_graph=True)[-1]
            self.assertEqual(again.to_data(),graph.to_data())
            self.assertEqual(lost_projections(again,receiver.id)[0].identifier,bounded['id'])
            with ZipFile(path) as src,ZipFile(old,'w') as dst:
                for name in src.namelist():
                    data=src.read(name)
                    if name=='manifest.json':
                        m=json.loads(data)
                        self.assertEqual(m['version'],RATIONAL_BEZIER_RAY_ARCHIVE)
                        m['version']=RATIONAL_BEZIER_RAY_ARCHIVE-1
                        data=json.dumps(m)
                    dst.writestr(name,data)
            with self.assertRaisesRegex(ValueError,'Unsupported surface projection archive data'):
                load_snapshot(old)

    def test_russian_axis_preview_can_confirm_and_reverse_cannot_apply(self):
        graph,_,datum,receiver,_,trim,axis,expected=fixture()
        owner,manager=controls.CylindricalPointPanelTest.shell(self,graph,receiver)
        baseline=manager.history_edit_graph.to_data()
        self.assertTrue(owner.start_sketch_surface_projection())
        panel=owner.sketch_modifier_panel
        controls.CylindricalPointPanelTest.choose(self,panel,datum.id,DATUM_PICK_ITEM,trim.id,top_cap(graph,trim))
        direction=panel.direction
        direction.mode.setCurrentIndex(direction.mode.findData('axis'))
        ref=make_projection_direction(axis.id,'axis')
        direction.axis_choice.setCurrentIndex(direction.axis_choice.findData(ref))
        self.assertTrue(panel.apply_button.isEnabled(),panel.message.text())
        self.assertIn('на грани Безье по направлению построения',panel.message.text())
        self.assertLess((cad.Vector(panel.session.review[3])-expected).length,2.e-8)
        direction.axis_reverse.setChecked(True)
        self.assertFalse(panel.apply_button.isEnabled())
        self.assertEqual(manager.history_edit_graph.to_data(),baseline)
        direction.axis_reverse.setChecked(False)
        QtTest.QTest.mouseClick(panel.apply_button,QtCore.Qt.LeftButton)
        saved,=manager.history_edit_graph.feature_step(receiver.id).parameters['links']
        self.assertEqual(saved['direction_mode'],BEZIER_RAY_RECIPE.mode(trimmed=True,named=False,axis=True))
        self.assertEqual(saved['direction_reference'],ref)
        self.assertTrue(manager._restore_constraint_change())
        self.assertEqual(manager.history_edit_graph.to_data(),baseline)
