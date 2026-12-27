"""Both directed endpoint plateaus are corners of one open sector rim."""
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad
from PySide6 import QtCore, QtTest, QtWidgets

import test_independent_sketch_projection as owner_fixture
import test_sketch_scene_constraints as viewport_fixture
from test_sketch_project_ellipse_cylinder import side
from test_sketch_spline_sector_rim import fixture,point,sector_face,weighted_arc
from test_sketch_spline_sector_side_rim import changed_source
from UI.main.shell_language import ShellLanguage
from UI.model.project_to_surface import SurfaceProjectionReferenceLost,make_surface_projection
from UI.model.sketch_ellipse_cylinder_closest import RadialTrace
from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_spline_cylinder_rim import (
    SPLINE_CYLINDER_BOTH_SIDES_ARCHIVE, SPLINE_CYLINDER_BOTH_SIDES_RECIPES,
    SPLINE_CYLINDER_SIDE_CLAMP_ARCHIVE, SPLINE_CYLINDER_SIDE_CLAMP_RECIPES,
    _both_sides_clamp, _rim_spline_chart, cylinder_rim_spline_mode, nearest_spline_on_cylinder_rim,
)
from UI.model.snapshot import load_snapshot,save_snapshot


class CylindricalSplineCompleteRimTest(TestCase):
    def assert_rim_locus(self, raw, target, result, rim, pose):
        self.assertEqual(result.geom_type,cad.GeomType.CIRCLE)
        self.assertTrue(result.is_valid)
        self.assertFalse(result.is_closed)
        self.assertAlmostEqual(result.radius,5.)
        self.assertAlmostEqual(result.length,5.*math.radians(75.),places=8)
        inverse=pose.inverse()
        plateau={345.:0,420.:0}
        for t in (0.,.04,.1,.18,.26,.38,.52,.67,.78,.85,.93,.97,1.):
            p=cad.Vertex(*raw.position_at(t)).moved(inverse).center()
            polar=math.degrees(math.atan2(p.Y,p.X))%360.
            if polar<203.:
                polar+=360.
            nearest=min(420.,max(345.,polar))
            foot=cad.Vector(*point(5.,nearest),rim)
            self.assertLess(result.distance_to(cad.Vertex(*foot).moved(pose)),1.e-7)
            self.assertAlmostEqual(target.distance_to(cad.Vertex(*raw.position_at(t))),(p-foot).length,places=7)
            if polar!=nearest:
                plateau[nearest]+=1
            if t in (0.,1.):
                self.assertLess((result.position_at(t)-cad.Vertex(*foot).moved(pose).center()).length,1.e-7)
        self.assertTrue(all(count>1 for count in plateau.values()))

    def test_exact_complete_trim_upper_lower_and_both_directed_endpoint_orders(self):
        target=sector_face()
        pose=cad.Pos(9.,-4.,7.)*cad.Rot(20.,-17.,51.)
        for level,z,rim in (('upper',12.,8.),('lower',-7.,0.)):
            for reverse in (False,True):
                with self.subTest(level=level,reverse=reverse):
                    raw=weighted_arc(z,first=331.,last=72.)
                    if reverse:
                        raw=raw.reversed()
                    edge,moved=raw.moved(pose),target.moved(pose)
                    mode=cylinder_rim_spline_mode(edge,moved)
                    self.assertEqual(SPLINE_CYLINDER_BOTH_SIDES_RECIPES[mode],(level,'end' if reverse else 'start'))
                    result=nearest_spline_on_cylinder_rim(edge,moved,mode=mode)
                    self.assert_rim_locus(edge,moved,result,rim,pose)
                    with self.assertRaisesRegex(ValueError,'original complete rim and ordered sides'):
                        nearest_spline_on_cylinder_rim(edge.reversed(),moved,mode=mode)

    def test_complete_recipe_requires_two_distinct_clear_clamps_and_no_cut(self):
        target=sector_face()
        both=weighted_arc(12.,first=331.,last=72.)
        chart=_rim_spline_chart(both,target)
        for start,sweep,message in ((202.5,226.,'ambiguous nearest boundary'),
                                    (190.,180.,'ambiguous nearest boundary'),
                                    (345.,85.,'too close'),
                                    (329.,10.,'distinct sector side'),
                                    (429.,15.,'distinct sector side'),
                                    (331.,75.,'distinct sector side')):
            with self.subTest(start=start,sweep=sweep),self.assertRaisesRegex(ValueError,message):
                _both_sides_clamp(RadialTrace(math.radians(start),math.radians(sweep)),chart)
        pinned=cylinder_rim_spline_mode(both,target)
        one=weighted_arc(12.,first=331.)
        single=cylinder_rim_spline_mode(one,target)
        self.assertIn(single,SPLINE_CYLINDER_SIDE_CLAMP_RECIPES)
        with self.assertRaisesRegex(ValueError,'distinct sector sides?'):
            nearest_spline_on_cylinder_rim(one,target,mode=pinned)
        with self.assertRaisesRegex(ValueError,'exactly one'):
            nearest_spline_on_cylinder_rim(both,target,mode=single)
        with self.assertRaisesRegex(ValueError,'original finite cylindrical sector'):
            nearest_spline_on_cylinder_rim(both,side(),mode=pinned)

    def test_roundtrip_pins_both_sides_and_cannot_relink_to_one_side(self):
        graph,stock,datum,source,receiver,key,index=fixture()
        changed_source(graph,source,first=331.,last=72.)
        original=graph.feature_step(source.id).parameters

        def projection(g,**settings):
            return make_surface_projection(source.id,g.results[source.id],key,stock.id,g.results[stock.id],
                                            index,g.body_names[stock.id],closest=True,**settings)

        link,geom=projection(graph)
        name,image=geom.edges[0]
        self.assertEqual(SPLINE_CYLINDER_BOTH_SIDES_RECIPES[link['direction_mode']],('upper','start'))
        graph.edit(receiver.id,parameters={'entities':[],'links':[link]})
        with TemporaryDirectory() as loc:
            snapshot=Path(loc,'Complete sector rim from weighted spline.fcad')
            save_snapshot(snapshot,graph.latest_solid,[],[],feature_graph=graph)
            opened=load_snapshot(snapshot,include_feature_graph=True)[-1]
            with ZipFile(snapshot) as saved:
                entries={member:saved.read(member) for member in saved.namelist()}
            meta=json.loads(entries['manifest.json'])
            self.assertEqual(meta['version'],SPLINE_CYLINDER_BOTH_SIDES_ARCHIVE)
            entries['manifest.json']=json.dumps({**meta,'version':SPLINE_CYLINDER_SIDE_CLAMP_ARCHIVE})
            with ZipFile(snapshot,'w') as legacy:
                for member,payload in entries.items():
                    legacy.writestr(member,payload)
            with self.assertRaisesRegex(ValueError,'projection archive'):
                load_snapshot(snapshot,include_feature_graph=True)
        self.assertEqual(opened.to_data(),graph.to_data())
        self.assertAlmostEqual(opened.results[receiver.id].linked_edges[0][1].length,image.length)
        changed_source(opened,source,first=336.,last=77.)
        self.assertFalse(opened.link_issues)
        self.assertEqual(opened.results[receiver.id].linked_edges[0][0],name)
        self.assertAlmostEqual(opened.results[receiver.id].linked_edges[0][1].length,image.length)
        changed_source(opened,source,last=51.)
        self.assertEqual(lost_projections(opened,receiver.id)[0].identifier,link['id'])
        with self.assertRaisesRegex(SurfaceProjectionReferenceLost,'distinct sector side'):
            projection(opened,preserve_spline_cylinder_rim=link['direction_mode'])
        fresh,_=projection(opened)
        self.assertEqual(SPLINE_CYLINDER_SIDE_CLAMP_RECIPES[fresh['direction_mode']],('upper','start','first'))
        opened.edit(source.id,parameters=original)
        reopened_name,edge=opened.results[receiver.id].linked_edges[0]
        self.assertEqual(reopened_name,name)
        self.assertAlmostEqual(edge.length,image.length)
        opened.edit(datum.id,parameters={**datum.parameters,'origin':[0.,0.,-13.]})
        self.assertEqual(lost_projections(opened,receiver.id)[0].identifier,link['id'])
        fresh_lower,_=projection(opened)
        self.assertEqual(SPLINE_CYLINDER_BOTH_SIDES_RECIPES[fresh_lower['direction_mode']],('lower','start'))

    def test_native_russian_preview_names_both_ordered_sides_applies_and_undoes(self):
        app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph,stock,_,source,receiver,key,index=fixture(z=-13.)
        changed_source(graph,source,first=331.,last=72.)
        manager,_=viewport_fixture.SketchSceneConstraintsTest.viewport(self,receiver,graph)
        owner=owner_fixture.IndependentSketchProjectionTest.owner(self,manager)
        self.addCleanup(viewport_fixture.dispose_viewport_test_widget,owner.window)
        owner.shell_language=ShellLanguage(owner)
        owner.shell_language.locale='Russian'
        messages=[]
        manager.status_callback=messages.append
        original=manager.history_edit_graph.to_data()

        def choose(kind,title,*,allowed):
            selected=source.id if kind=='sketch_curve' else stock.id
            self.assertIn(selected,allowed)
            return selected

        owner.choose_sketch_link_source=choose
        self.assertTrue(owner.start_sketch_surface_projection())
        panel,session=owner.sketch_modifier_panel,manager.sketch_modifier
        self.addCleanup(manager.stop_sketch_modifier)
        controller=panel.findChild(QtWidgets.QComboBox)
        controller.setCurrentIndex(controller.findData('closest'))
        session._picked_source=lambda:key
        session._picked_target=lambda:index
        manager._on_click()
        manager._on_click()
        (pending,)=session.preview_links
        self.assertEqual(SPLINE_CYLINDER_BOTH_SIDES_RECIPES[pending['direction_mode']],('lower','start'))
        self.assertTrue(any('Закреплены обе стороны: начальная боковая граница сектора → конечная боковая граница сектора' in msg
                            for msg in messages))
        self.assertEqual(manager.history_edit_graph.to_data(),original)
        QtTest.QTest.mouseClick(panel.apply_button,QtCore.Qt.LeftButton)
        QtTest.QTest.mouseClick(panel.done_button,QtCore.Qt.LeftButton)
        (_,arc),=manager.history_edit_graph.results[receiver.id].linked_edges
        self.assertFalse(arc.is_closed)
        self.assertAlmostEqual(arc.length,5.*math.radians(75.))
        for t,theta in ((0.,345.),(1.,420.)):
            self.assertLess((arc.position_at(t)-cad.Vector(*point(5.,theta),0.)).length,1.e-7)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(),original)
