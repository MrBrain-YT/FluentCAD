"""One-sided capped sector projections keep the directed plateau owner."""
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
from test_sketch_spline_sector_rim import fixture, point, sector_face, weighted_arc
from UI.main.shell_language import ShellLanguage
from UI.model.project_to_surface import SurfaceProjectionReferenceLost, make_surface_projection
from UI.model.sketch_ellipse_cylinder_closest import RadialTrace
from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_spline_cylinder_rim import (
    SPLINE_CYLINDER_SECTOR_RIM_ARCHIVE, SPLINE_CYLINDER_SECTOR_UPPER_RIM,
    SPLINE_CYLINDER_SIDE_CLAMP_ARCHIVE, SPLINE_CYLINDER_SIDE_CLAMP_RECIPES,
    _one_side_clamp, _rim_spline_chart, cylinder_rim_spline_mode, nearest_spline_on_cylinder_rim,
)
from UI.model.snapshot import load_snapshot,save_snapshot


def changed_source(graph, source, *, first=None, last=None):
    original=graph.feature_step(source.id).parameters
    coordinates=dict(original['points'])
    for name,r,angle in (('a',7.,first),('d',9.,last)):
        if angle is not None:
            x,y=point(r,angle)
            coordinates[name]=[x,y/.8]
    graph.edit(source.id,parameters={**original,'points':coordinates})


class CylindricalSplineSectorSideRimTest(TestCase):
    def assert_locus(self, raw, target, result, rim, pose=cad.Location()):
        inverse=pose.inverse()
        self.assertEqual(result.geom_type,cad.GeomType.CIRCLE)
        self.assertTrue(result.is_valid)
        self.assertFalse(result.is_closed)
        self.assertAlmostEqual(result.radius,5.)
        clips = []
        for t in (0.,.04,.12,.19,.28,.41,.62,.86,.96,1.):
            p=cad.Vertex(*raw.position_at(t)).moved(inverse).center()
            polar=math.degrees(math.atan2(p.Y,p.X))%360.
            if polar<203.:
                polar+=360.
            adjusted=min(420.,max(345.,polar))
            phi=math.radians(adjusted)
            foot=cad.Vector(5.*math.cos(phi),5.*math.sin(phi),rim)
            self.assertLess(result.distance_to(cad.Vertex(*foot).moved(pose)),1.e-7)
            self.assertAlmostEqual(target.distance_to(cad.Vertex(*raw.position_at(t))),(p-foot).length,places=7)
            if polar!=adjusted:
                clips.append(adjusted)
            if t in (0.,1.):
                expected=cad.Vertex(*foot).moved(pose).center()
                self.assertLess((result.position_at(t)-expected).length,1.e-7)
        self.assertGreater(len(clips),1)
        self.assertEqual(len(set(clips)),1)

    def test_exact_top_bottom_both_sides_and_reversed_native_owner(self):
        target=sector_face()
        pose=cad.Pos(9.,-4.,7.)*cad.Rot(20.,-17.,51.)
        for level,z,rim in (('upper',12.,8.),('lower',-7.,0.)):
            for boundary,choice,span in (('start',{'first':331.},59.),('end',{'last':72.},69.)):
                for reverse in (False,True):
                    with self.subTest(level=level,boundary=boundary,reverse=reverse):
                        raw=weighted_arc(z,**choice)
                        raw=(raw.reversed() if reverse else raw).moved(pose)
                        face=target.moved(pose)
                        mode=cylinder_rim_spline_mode(raw,face)
                        owner='first' if (boundary=='start') != reverse else 'last'
                        self.assertEqual(SPLINE_CYLINDER_SIDE_CLAMP_RECIPES[mode],(level,boundary,owner))
                        native=nearest_spline_on_cylinder_rim(raw,face,mode=mode)
                        self.assert_locus(raw,face,native,rim,pose)
                        self.assertAlmostEqual(native.length,5.*math.radians(span),places=7)
                        with self.assertRaisesRegex(ValueError,'original clamped rim and directed endpoint'):
                            nearest_spline_on_cylinder_rim(raw.reversed(),face,mode=mode)

    def test_cut_contact_grazing_double_clamp_and_family_changes_refuse(self):
        target=sector_face()
        raw=weighted_arc(12.,first=331.)
        chart=_rim_spline_chart(raw,target)
        for start,sweep,message in ((202.5,145.,'ambiguous nearest boundary'),
                                    (190.,180.,'ambiguous nearest boundary'),
                                    (345.,50.,'too close'),
                                    (331.,101.,'exactly one'),
                                    (351.,53.,'exactly one')):
            with self.subTest(start=start,sweep=sweep),self.assertRaisesRegex(ValueError,message):
                _one_side_clamp(RadialTrace(math.radians(start),math.radians(sweep)),chart)
        pinned=cylinder_rim_spline_mode(raw,target)
        with self.assertRaisesRegex(ValueError,'original finite cylindrical sector'):
            nearest_spline_on_cylinder_rim(raw,side(),mode=pinned)
        with self.assertRaisesRegex(ValueError,'strictly interior'):
            nearest_spline_on_cylinder_rim(raw,target,mode=SPLINE_CYLINDER_SECTOR_UPPER_RIM)
        with self.assertRaisesRegex(ValueError,'original clamped rim'):
            nearest_spline_on_cylinder_rim(weighted_arc(12.,last=72.),target,mode=pinned)

    def test_saved_one_sided_recipe_does_not_retarget_after_edit_and_reopens(self):
        graph,stock,_,source,receiver,key,index=fixture()
        changed_source(graph,source,first=331.)
        original=graph.feature_step(source.id).parameters

        def projection(g,**settings):
            return make_surface_projection(source.id,g.results[source.id],key,stock.id,g.results[stock.id],
                                            index,g.body_names[stock.id],closest=True,**settings)

        link,geom=projection(graph)
        name,image=geom.edges[0]
        self.assertEqual(SPLINE_CYLINDER_SIDE_CLAMP_RECIPES[link['direction_mode']],('upper','start','first'))
        graph.edit(receiver.id,parameters={'entities':[],'links':[link]})
        with TemporaryDirectory() as loc:
            snapshot=Path(loc,'Exact weighted spline with one pinned side.fcad')
            save_snapshot(snapshot,graph.latest_solid,[],[],feature_graph=graph)
            opened=load_snapshot(snapshot,include_feature_graph=True)[-1]
            with ZipFile(snapshot) as saved:
                entries={key:saved.read(key) for key in saved.namelist()}
            meta=json.loads(entries['manifest.json'])
            self.assertEqual(meta['version'],SPLINE_CYLINDER_SIDE_CLAMP_ARCHIVE)
            entries['manifest.json']=json.dumps({**meta,'version':SPLINE_CYLINDER_SECTOR_RIM_ARCHIVE})
            with ZipFile(snapshot,'w') as legacy:
                for key_,value in entries.items():
                    legacy.writestr(key_,value)
            with self.assertRaisesRegex(ValueError,'projection archive'):
                load_snapshot(snapshot,include_feature_graph=True)
        self.assertEqual(opened.to_data(),graph.to_data())
        self.assertAlmostEqual(opened.results[receiver.id].linked_edges[0][1].length,image.length)
        # A same-side edit keeps the source recipe; crossing to the other
        # side (or removing the clamp) is a lost, not retargeted, link.
        changed_source(opened,source,first=336.)
        self.assertFalse(lost_projections(opened,receiver.id))
        self.assertEqual(opened.results[receiver.id].linked_edges[0][0],name)
        changed_source(opened,source,first=351.,last=72.)
        self.assertEqual(lost_projections(opened,receiver.id)[0].identifier,link['id'])
        with self.assertRaisesRegex(SurfaceProjectionReferenceLost,'original clamped rim'):
            projection(opened,preserve_spline_cylinder_rim=link['direction_mode'])
        fresh,_=projection(opened)
        self.assertEqual(SPLINE_CYLINDER_SIDE_CLAMP_RECIPES[fresh['direction_mode']],('upper','end','last'))
        changed_source(opened,source,last=44.)
        self.assertEqual(lost_projections(opened,receiver.id)[0].identifier,link['id'])
        opened.edit(source.id,parameters=original)
        self.assertFalse(lost_projections(opened,receiver.id))
        self.assertEqual(opened.results[receiver.id].linked_edges[0][0],name)

    def test_native_russian_label_pins_source_end_and_sector_side_with_one_undo(self):
        app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph,stock,_,source,receiver,key,index=fixture(z=-13.)
        changed_source(graph,source,last=72.)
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
        pending,=session.preview_links
        self.assertEqual(SPLINE_CYLINDER_SIDE_CLAMP_RECIPES[pending['direction_mode']],('lower','end','last'))
        self.assertTrue(any('последний конец исходной кривой' in s and
                            'конечная боковая граница сектора' in s for s in messages))
        self.assertEqual(manager.history_edit_graph.to_data(),original)
        QtTest.QTest.mouseClick(panel.apply_button,QtCore.Qt.LeftButton)
        QtTest.QTest.mouseClick(panel.done_button,QtCore.Qt.LeftButton)
        edge=manager.history_edit_graph.results[receiver.id].linked_edges[0][1]
        end=cad.Vector(*point(5.,60.),0.)
        self.assertLess((edge.position_at(1.)-end).length,1.e-7)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(),original)
