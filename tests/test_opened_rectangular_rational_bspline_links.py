"""Live point links switch between the outer trim and a true inner edge."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad
from PySide6 import QtCore,QtTest

from UI.main.sketch_point_surface_panel import DATUM_PICK_ITEM
from UI.model.feature_graph import Feature
from UI.model.legacy_conversion import encode_body
from UI.model.project_to_surface import make_opened_rectangular_rational_bspline_point_projection
from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_rational_bspline_point_projection import (
    OPENED_RECTANGULAR_RATIONAL_BSPLINE_DATUM_POINT_CLOSEST, OPENED_RECTANGULAR_RATIONAL_BSPLINE_POINT_ARCHIVE,
)
from UI.model.snapshot import load_snapshot,save_snapshot
import test_cylindrical_point_projection_panel as controls
from test_double_opened_rational_bspline_point_links import design as untrimmed_fixture
from test_opened_rectangular_rational_bspline_projection import BOUNDS,HOLES,design
from test_rational_bspline_point_links import top
from test_sketch_planar_datum_projection import point_params
from test_sketch_rational_bspline_point_projection import normal_query


def fixture():
    graph,_,_,datum,receiver,single,complete,untrimmed,_=untrimmed_fixture()
    surface,section=design()
    target=Feature.create('Обрезанный B-сплайн с отверстиями','frozen_body',
                          {'brep':encode_body(cad.Solid.extrude(section,(0.,0.,-3.)))})
    moving=Feature.create('Выбранная грань','move',{'translation':[0.,0.,0.]},target.id)
    graph=graph.inserting(len(graph.features)-1,[target,moving])
    _,query=normal_query(surface,(2.19,.66),.3)
    graph.edit(datum.id,parameters=point_params(*query))
    return graph,surface,datum,receiver,(single,complete,untrimmed),target,moving


def project(graph,source,target):
    return make_opened_rectangular_rational_bspline_point_projection(
        source.id,graph.results[source.id],target.id,graph.results[target.id],top(graph,target),graph.body_names[target.id])


class OpenedRectangularRationalBSplineLinksTest(TestCase):
    def test_live_transfer_from_outer_to_inner_wall_and_v802_save(self):
        graph,surface,datum,receiver,_,target,_=fixture()
        link,foot=project(graph,datum,target)
        self.assertEqual(link['direction_mode'],OPENED_RECTANGULAR_RATIONAL_BSPLINE_DATUM_POINT_CLOSEST)
        self.assertAlmostEqual(foot.points[0].X,surface.Value(BOUNDS[0],.66).X(),places=8)
        graph.edit(receiver.id,parameters={'entities':[],'links':[link]})
        _,query=normal_query(surface,(3.67,1.24),.3)
        graph.edit(datum.id,parameters=point_params(*query))
        self.assertFalse(lost_projections(graph,receiver.id))
        self.assertAlmostEqual(graph.results[receiver.id].linked_points[0].X,surface.Value(HOLES[1][0],1.24).X(),places=8)
        saved,=graph.feature_step(receiver.id).parameters['links']
        self.assertEqual(saved['target_face'],link['target_face'])
        with TemporaryDirectory() as root:
            fresh,old=(Path(root)/name for name in ('Обрезанная грань.fcad','Старая версия.fcad'))
            save_snapshot(fresh,graph.latest_solid,[],[],feature_graph=graph)
            self.assertEqual(load_snapshot(fresh,include_feature_graph=True)[-1].to_data(),graph.to_data())
            with ZipFile(fresh) as archive,ZipFile(old,'w') as copy:
                for name in archive.namelist():
                    value=archive.read(name)
                    if name=='manifest.json':
                        data=json.loads(value)
                        self.assertEqual(data['version'],OPENED_RECTANGULAR_RATIONAL_BSPLINE_POINT_ARCHIVE)
                        data['version']=OPENED_RECTANGULAR_RATIONAL_BSPLINE_POINT_ARCHIVE-1
                        value=json.dumps(data)
                    copy.writestr(name,value)
            with self.assertRaisesRegex(ValueError,'Unsupported surface projection archive data'):
                load_snapshot(old)

    def test_relink_will_not_take_untrimmed_families_and_replays_exact_same_link(self):
        graph,_,datum,receiver,untrimmed,target,moving=fixture()
        link,before=project(graph,datum,moving)
        graph.edit(receiver.id,parameters={'entities':[],'links':[link]})
        graph.edit(moving.id,input_id=untrimmed[2].id)
        self.assertTrue(lost_projections(graph,receiver.id))
        self.assertLess((graph.results[receiver.id].linked_points[0]-before.points[0]).length,2.e-8)
        shell,manager=controls.CylindricalPointPanelTest.shell(self,graph,receiver)
        baseline=manager.history_edit_graph.to_data()
        self.assertTrue(shell.start_sketch_surface_projection(repair_id=link['id']))
        panel=shell.sketch_modifier_panel
        for wrong in (*untrimmed,moving):
            self.assertEqual(panel.target.findData(wrong.id),-1)
        controls.CylindricalPointPanelTest.choose(self,panel,datum.id,DATUM_PICK_ITEM,target.id,top(graph,target))
        self.assertIn('Обрезанная рациональная грань',panel.face.currentText())
        self.assertTrue(panel.apply_button.isEnabled())
        QtTest.QTest.mouseClick(panel.apply_button,QtCore.Qt.LeftButton)
        repaired=manager.history_edit_graph
        saved,=repaired.feature_step(receiver.id).parameters['links']
        self.assertEqual(saved['id'],link['id'])
        self.assertEqual(saved['direction_mode'],link['direction_mode'])
        self.assertFalse(lost_projections(repaired,receiver.id))
        self.assertTrue(manager._restore_constraint_change())
        self.assertEqual(manager.history_edit_graph.to_data(),baseline)
