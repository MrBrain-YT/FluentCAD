"""One exact rim for a non-transverse native spline strictly beyond the side."""
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock
from zipfile import ZipFile

import build123d as cad
from PySide6 import QtCore, QtTest, QtWidgets

import test_independent_sketch_projection as owner_fixture
import test_sketch_scene_constraints as viewport_fixture
from test_planar_patch_surface import _brep
from test_sketch_project_ellipse_cylinder import side
from UI.main.shell_language import ShellLanguage
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.project_to_surface import SurfaceProjectionReferenceLost, make_surface_projection, named_surface_projection_curves
from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_spline_cylinder_rim import (
    SPLINE_CYLINDER_LOWER_RIM, SPLINE_CYLINDER_RIM_ARCHIVE, SPLINE_CYLINDER_UPPER_RIM,
    cylinder_rim_spline_mode, nearest_spline_on_cylinder_rim,
)
from UI.model.sketch_surface_projection_session import SketchSurfaceProjectionSession
from UI.model.snapshot import load_snapshot, save_snapshot


def raw_spline(z=12.):
    return cad.Edge.make_bezier((8.,-3.,z),(9.,2.,z+1.),(2.,7.,z+2.),(-2.,8.,z+.2),
                               weights=[1.,.8,1.3,1.])


def fixture(*, z=13.):
    stock = Feature.create('Finite side','primitive',{'type':'cylinder','dimensions':[5.,8.]})
    datum = Feature.create('Inclined source','datum_plane',{'origin':[0.,0.,z],'normal':[0.,-.6,.8],
                                                            'x_dir':[1.,0.,0.]})
    source = Feature.create('Tilted weighted spline','planar_sketch',{
        'points':dict(a=[8.,-3.],b=[9.,2.],c=[2.,7.],d=[-2.,8.]),
        'entities':[{'type':'nurbs','degree':3,'points':list('abcd'),
                     'knots':[0.]*4+[1.]*4,'weights':[1.,.8,1.3,1.]}],
    },datum.id)
    support = Feature.create('Receiver datum','datum_plane',{'origin':[0.,0.,2.]})
    receiver = Feature.create('Rim projection','planar_sketch',{'entities':[]},support.id)
    graph = FeatureGraph([stock,datum,source,support,receiver])
    (key,_), = named_surface_projection_curves(graph.results[source.id])
    index = next(i for i,f in enumerate(graph.results[stock.id].faces()) if f.geom_type==cad.GeomType.CYLINDER)
    return graph,stock,datum,source,receiver,key,index


class CylindricalSplineRimTest(TestCase):
    def assert_locus(self, raw, target, result, rim, pose=cad.Location()):
        self.assertEqual(result.geom_type,cad.GeomType.CIRCLE)
        self.assertFalse(result.is_closed)
        self.assertTrue(result.is_valid)
        self.assertAlmostEqual(result.radius,5.,places=8)
        inverse = pose.inverse()

        def nearest(sample):
            p = cad.Vertex(*sample).moved(inverse).center()
            radius = math.hypot(p.X,p.Y)
            return p, cad.Vector(5.*p.X/radius,5.*p.Y/radius,rim)

        for sample in (0.,.07,.26,.45,.61,.83,1.):
            p,foot = nearest(raw.position_at(sample))
            vertex = cad.Vertex(*foot).moved(pose)
            self.assertLess(result.distance_to(vertex),1.e-7)
            self.assertAlmostEqual(target.distance_to(cad.Vertex(*raw.position_at(sample))),(p-foot).length,places=7)
            if sample in (0.,1.):
                self.assertLess((result.position_at(sample)-vertex.center()).length,1.e-7)
        a,b = (nearest(raw.position_at(t))[1] for t in (0.,1.))
        angle = math.remainder(math.atan2(b.Y,b.X)-math.atan2(a.Y,a.X),math.tau)
        self.assertAlmostEqual(result.length,5.*abs(angle),places=7)

    def test_exact_weighted_upper_lower_reversed_and_tilted_pose_use_radial_nearest_locus(self):
        target = side()
        pose = cad.Pos(9.,7.,-4.)*cad.Rot(23.,-19.,54.)
        for z,rim,mode in ((12.,8.,SPLINE_CYLINDER_UPPER_RIM),(-6.,0.,SPLINE_CYLINDER_LOWER_RIM)):
            with self.subTest(mode=mode):
                raw = raw_spline(z)
                before = _brep(raw),_brep(target)
                self.assertEqual(cylinder_rim_spline_mode(raw,target),mode)
                native = nearest_spline_on_cylinder_rim(raw,target,mode=mode)
                self.assert_locus(raw,target,native,rim)
                reverse, moved = raw.reversed().moved(pose),target.moved(pose)
                result = nearest_spline_on_cylinder_rim(reverse,moved,mode=mode)
                self.assert_locus(reverse,moved,result,rim,pose)
                for t in (.12,.34,.63):
                    self.assertLess((result.position_at(t)-native.moved(pose).position_at(1.-t)).length,1.e-7)
                self.assertEqual((_brep(raw),_brep(target)),before)

    def test_multi_span_and_axial_uncertainty_fail_closed_without_endpoint_shortcut(self):
        source = cad.Edge.make_spline([(8.,-3.,11.),(8.,-.7,12.),(7.,2.,10.),(4.,6.,11.),(-2.,7.,13.)])
        target = side()
        self.assert_locus(source,target,nearest_spline_on_cylinder_rim(source,target,mode=SPLINE_CYLINDER_UPPER_RIM),8.)
        false_endpoints = cad.Edge.make_bezier((8.,-3.,10.),(9.,2.,7.99),(3.,7.,8.1),(-2.,8.,10.))
        cases = ((false_endpoints,target,'control heights'),
                 (raw_spline(),side(angle=100.),'complete cylindrical band'),
                 (cad.Edge.make_bezier((8.,-2.,12.),(8.,4.,14.),(8.,-3.,13.)),target,'reverses|ambiguous'),
                 (cad.Edge.make_bezier((-3.,0.,10.),(-1.,0.,11.),(1.,0.,12.),(3.,0.,13.)),target,'reaches the cylinder axis'))
        for source,face,message in cases:
            with self.subTest(message=message), self.assertRaisesRegex(ValueError,message):
                nearest_spline_on_cylinder_rim(source,face,mode=SPLINE_CYLINDER_UPPER_RIM)

    def test_archive_pins_rim_and_source_edit_cannot_retarget_to_other_side(self):
        g,stock,datum,source,receiver,key,index = fixture()
        args = (source.id,g.results[source.id],key,stock.id,g.results[stock.id],index,g.body_names[stock.id])
        link,geom = make_surface_projection(*args,closest=True)
        self.assertEqual(link['direction_mode'],SPLINE_CYLINDER_UPPER_RIM)
        name,image = geom.edges[0]
        self.assertAlmostEqual(image.position_at(0.).Z,4.)
        g.edit(receiver.id,parameters={'entities':[],'links':[link]})
        with TemporaryDirectory() as loc:
            snapshot = Path(loc,'Exact weighted spline rim arc.fcad')
            save_snapshot(snapshot,g.latest_solid,[],[],feature_graph=g)
            opened = load_snapshot(snapshot,include_feature_graph=True)[-1]
            with ZipFile(snapshot) as saved:
                entries = {name:saved.read(name) for name in saved.namelist()}
            meta = json.loads(entries['manifest.json'])
            self.assertEqual(meta['version'],SPLINE_CYLINDER_RIM_ARCHIVE)
            entries['manifest.json'] = json.dumps({**meta,'version':364})
            downgrade = Path(loc,'Unsupported legacy projection archive.fcad')
            with ZipFile(downgrade,'w') as saved:
                for member_name,payload in entries.items():
                    saved.writestr(member_name,payload)
            with self.assertRaisesRegex(ValueError,'projection archive|Unsupported sketch'):
                load_snapshot(downgrade,include_feature_graph=True)
        self.assertEqual(opened.to_data(),g.to_data())
        opened.edit(stock.id,parameters={'type':'cylinder','dimensions':[6.,9.]})
        self.assertFalse(opened.link_issues)
        rebuilt_id, rebuilt = opened.results[receiver.id].linked_edges[0]
        self.assertEqual(rebuilt_id,name)
        self.assertAlmostEqual(rebuilt.radius,6.)
        self.assertAlmostEqual(rebuilt.position_at(.3).Z,4.5)
        opened.edit(datum.id,parameters={**datum.parameters,'origin':[0.,0.,-13.]})
        self.assertEqual(lost_projections(opened,receiver.id)[0].identifier,link['id'])
        changed = (source.id,opened.results[source.id],key,stock.id,opened.results[stock.id],
                   index,opened.body_names[stock.id])
        with self.assertRaisesRegex(SurfaceProjectionReferenceLost,'original axial cylinder rim'):
            make_surface_projection(*changed,closest=True,preserve_spline_cylinder_rim=SPLINE_CYLINDER_UPPER_RIM)
        new,lower = make_surface_projection(*changed,closest=True)
        self.assertEqual(new['direction_mode'],SPLINE_CYLINDER_LOWER_RIM)
        self.assertAlmostEqual(lower.edges[0][1].position_at(.3).Z,-4.5)
        opened.edit(datum.id,parameters=datum.parameters)
        self.assertFalse(lost_projections(opened,receiver.id))
        self.assertEqual(opened.results[receiver.id].linked_edges[0][0],name)

    def test_relink_preview_preserves_rim_and_shows_guides_without_commit(self):
        graph,stock,_,source,receiver,key,index = fixture(z=-13.)
        link,_ = make_surface_projection(source.id,graph.results[source.id],key,stock.id,graph.results[stock.id],
                                         index,graph.body_names[stock.id],closest=True)
        graph.edit(receiver.id,parameters={'entities':[],'links':[link]})
        manager = ActionManager(None)
        manager.sketch_editing = True
        manager.history_edit_graph,manager.history_edit_id = graph,receiver.id
        manager.plotter = Mock()
        manager.draw_sketch_edge = Mock(side_effect=lambda *a,**kw:Mock())
        manager.refresh_camera_clipping = Mock()
        session = SketchSurfaceProjectionSession(manager,source.id,stock.id,lambda:('closest',None),repair_id=link['id'])
        self.addCleanup(session.close)
        session.source = key
        session.face = index
        session.closest_guides = True
        original = graph.to_data()
        session._preview_faces((index,))
        self.assertEqual(session.preview_link['direction_mode'],SPLINE_CYLINDER_LOWER_RIM)
        self.assertEqual(session.preview_link['id'],link['id'])
        self.assertGreater(len(session.preview),1)
        self.assertEqual(graph.to_data(),original)

    def test_native_russian_panel_labels_upper_rim_commits_and_undoes_one_projection(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph,stock,_,source,receiver,key,index = fixture()
        manager,_ = viewport_fixture.SketchSceneConstraintsTest.viewport(self,receiver,graph)
        owner = owner_fixture.IndependentSketchProjectionTest.owner(self,manager)
        self.addCleanup(viewport_fixture.dispose_viewport_test_widget,owner.window)
        owner.shell_language = ShellLanguage(owner)
        owner.shell_language.locale = 'Russian'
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
        self.assertEqual(pending['direction_mode'],SPLINE_CYLINDER_UPPER_RIM)
        self.assertTrue(any('Точная проекция сплайна на верхнюю кромку цилиндра' in s for s in messages))
        self.assertEqual(manager.history_edit_graph.to_data(),original)
        QtTest.QTest.mouseClick(panel.apply_button,QtCore.Qt.LeftButton)
        QtTest.QTest.mouseClick(panel.done_button,QtCore.Qt.LeftButton)
        edge=manager.history_edit_graph.results[receiver.id].linked_edges[0][1]
        self.assertEqual(edge.geom_type,cad.GeomType.CIRCLE)
        self.assertAlmostEqual(edge.position_at(.24).Z,4.)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(),original)
