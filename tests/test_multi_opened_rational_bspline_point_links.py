"""Three/four-hole face links persist and never silently repair to a two-hole face."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad
from PySide6 import QtCore, QtTest

from UI.main.sketch_point_surface_panel import DATUM_PICK_ITEM
from UI.model.feature_graph import Feature
from UI.model.legacy_conversion import encode_body
from UI.model.project_to_surface import make_multi_opened_rational_bspline_point_projection
from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_rational_bspline_point_projection import (
    MULTI_OPENED_RATIONAL_BSPLINE_DATUM_POINT_CLOSEST, MULTI_OPENED_RATIONAL_BSPLINE_POINT_ARCHIVE,
)
from UI.model.snapshot import load_snapshot, save_snapshot
import test_cylindrical_point_projection_panel as controls
from test_double_opened_rational_bspline_point_links import design as earlier
from test_multi_opened_rational_bspline_point_projection import design
from test_rational_bspline_point_links import top
from test_sketch_planar_datum_projection import point_params
from test_sketch_rational_bspline_point_projection import normal_query


def setup_links():
    graph,_,_,datum,receiver,_,_,two,_=earlier()
    surface,face=design()
    stock=Feature.create('Рациональная грань с четырьмя отверстиями','frozen_body',
                         {'brep':encode_body(cad.Solid.extrude(face,(0,0,-3)))})
    moving=Feature.create('Выбранная подвижная грань','move',{'translation':[0.,0.,0.]},stock.id)
    graph=graph.inserting(len(graph.features)-1,[stock,moving])
    _,query=normal_query(surface,(3.03,-.7),.21)
    graph.edit(datum.id,parameters=point_params(*query))
    return graph,surface,datum,receiver,two,stock,moving


def project(graph,datum,target):
    return make_multi_opened_rational_bspline_point_projection(
        datum.id,graph.results[datum.id],target.id,graph.results[target.id],
        top(graph,target),graph.body_names[target.id])


class MultiOpenedRationalBSplineLinksTest(TestCase):
    def test_link_follows_fourth_wall_through_live_rebuild_and_v800_archive(self):
        graph,surface,datum,receiver,two,stock,_=setup_links()
        link,start=project(graph,datum,stock)
        self.assertEqual(link['direction_mode'],MULTI_OPENED_RATIONAL_BSPLINE_DATUM_POINT_CLOSEST)
        self.assertAlmostEqual(start.points[0].X,surface.Value(3.05,-.7).X(),places=8)
        with self.assertRaisesRegex(ValueError,'three or four'):
            project(graph,datum,two)
        graph.edit(receiver.id,parameters={'entities':[],'links':[link]})
        _,query=normal_query(surface,(5.33,1.1),.21)
        graph.edit(datum.id,parameters=point_params(*query))
        self.assertFalse(lost_projections(graph,receiver.id))
        self.assertAlmostEqual(graph.results[receiver.id].linked_points[0].X,surface.Value(5.35,1.1).X(),places=8)
        saved,=graph.feature_step(receiver.id).parameters['links']
        self.assertEqual((saved['id'],saved['target_face']),(link['id'],link['target_face']))
        with TemporaryDirectory() as path:
            latest,legacy=(Path(path)/name for name in ('Четыре отверстия.fcad','Не v799.fcad'))
            save_snapshot(latest,graph.latest_solid,[],[],feature_graph=graph)
            restoring=load_snapshot(latest,include_feature_graph=True)[-1]
            self.assertEqual(restoring.to_data(),graph.to_data())
            with ZipFile(latest) as source,ZipFile(legacy,'w') as target:
                for name in source.namelist():
                    data=source.read(name)
                    if name=='manifest.json':
                        manifest=json.loads(data)
                        self.assertEqual(manifest['version'],MULTI_OPENED_RATIONAL_BSPLINE_POINT_ARCHIVE)
                        manifest['version']=MULTI_OPENED_RATIONAL_BSPLINE_POINT_ARCHIVE-1
                        data=json.dumps(manifest)
                    target.writestr(name,data)
            with self.assertRaisesRegex(ValueError,'Unsupported surface projection archive data'):
                load_snapshot(legacy)

    def test_russian_relink_keeps_id_and_cannot_offer_a_two_hole_face(self):
        graph,_,datum,receiver,two,stock,moving=setup_links()
        link,foot=project(graph,datum,moving)
        graph.edit(receiver.id,parameters={'entities':[],'links':[link]})
        graph.edit(moving.id,input_id=two.id)
        self.assertTrue(lost_projections(graph,receiver.id))
        self.assertLess((graph.results[receiver.id].linked_points[0]-foot.points[0]).length,2.e-8)
        owner,manager=controls.CylindricalPointPanelTest.shell(self,graph,receiver)
        baseline=manager.history_edit_graph.to_data()
        self.assertTrue(owner.start_sketch_surface_projection(repair_id=link['id']))
        panel=owner.sketch_modifier_panel
        self.assertEqual(panel.target.findData(two.id),-1)
        self.assertEqual(panel.target.findData(moving.id),-1)
        controls.CylindricalPointPanelTest.choose(self,panel,datum.id,DATUM_PICK_ITEM,stock.id,top(graph,stock))
        self.assertTrue(panel.apply_button.isEnabled(),panel.message.text())
        self.assertIn('тремя или четырьмя отверстиями',panel.face.currentText())
        QtTest.QTest.mouseClick(panel.apply_button,QtCore.Qt.LeftButton)
        after=manager.history_edit_graph
        saved,=after.feature_step(receiver.id).parameters['links']
        self.assertEqual((saved['id'],saved['direction_mode']),(link['id'],link['direction_mode']))
        self.assertFalse(lost_projections(after,receiver.id))
        self.assertTrue(manager._restore_constraint_change())
        self.assertEqual(manager.history_edit_graph.to_data(),baseline)
