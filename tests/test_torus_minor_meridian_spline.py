"""Finite nearest meridian arc of a rational spline on a rectangular torus trim."""
from copy import deepcopy
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from zipfile import ZipFile

import build123d as cad
from PySide6 import QtWidgets

from UI.main.sketch_intersection_review import SketchIntersectionReview
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.project_to_surface import (
    make_surface_projection, named_surface_projection_curves, validate_surface_projection,
)
from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_spline_meridian_closest import (
    MERIDIAN_SPLINE_MODES_BY_KIND, TORUS_MERIDIAN_CLAMP, TORUS_MERIDIAN_CLAMP_ARCHIVE,
    closest_spline_on_torus_minor_rims,
)
from UI.model.snapshot import load_snapshot, save_snapshot
from test_piecewise_torus_closest import U, V, torus
from test_planar_patch_surface import _brep
from test_sheet_base_flange import archive_version
from test_zz_sweep_native_guides import frozen
import test_independent_sketch_projection as owner_fixture
import test_sketch_scene_constraints as viewport


BOTH = (-.85,-.35,.35,1.05)
FIRST = (-.85,-.35,0.,.34)
LAST = (-.30,.02,.46,1.05)
INSIDE = (-.30,-.10,.10,.34)
AZIMUTH = .9


def point(radial, height, azimuth=AZIMUTH):
    return cad.Vector(radial*math.cos(azimuth),radial*math.sin(azimuth),height)


def source_edge(angles=BOTH, azimuth=AZIMUTH):
    return cad.Edge.make_bezier(*(point(8.+4.*math.cos(v),4.*math.sin(v),azimuth) for v in angles),
                                weights=(1.,.82,1.18,1.))


def spline_parameters(angles, *, parametric=False):
    poles = {key:[8.+4.*math.cos(v),4.*math.sin(v)] for key,v in zip('abcd',angles,strict=True)}
    tip = poles['d'][1]
    if parametric:
        poles['d'][1] = 'tip'
    return ({'points':poles,'entities':[{'type':'nurbs','degree':3,'points':list('abcd'),
                                        'knots':[0.]*4+[1.]*4,'weights':[1.,.82,1.18,1.]}]}, tip)


def scene(angles=BOTH):
    stock = frozen('Finite torus',cad.Solid.make_torus(
        8.,2.,start_angle=math.degrees(V[0]),end_angle=math.degrees(V[1]),
        major_angle=math.degrees(U[1]-U[0])).rotate(cad.Axis.Z,math.degrees(U[0])))
    x,y = math.cos(AZIMUTH),math.sin(AZIMUTH)
    carrier = Feature.create('Meridian carrier','datum_plane',{'normal':[y,-x,0.],'x_dir':[x,y,0.]})
    parameters,tip = spline_parameters(angles,parametric=True)
    source = Feature.create('Trim-crossing cubic spline','planar_sketch',parameters,carrier.id)
    output = Feature.create('Projection result','planar_sketch',{'entities':[]},carrier.id)
    graph = FeatureGraph([stock,carrier,source,output],{'tip':tip})
    key, = dict(named_surface_projection_curves(graph.results[source.id]))
    index = next(i for i,f in enumerate(graph.results[stock.id].faces()) if f.geom_type==cad.GeomType.TORUS)
    return graph,stock,source,output,key,index


def project(graph,stock,source,key,index,**options):
    return make_surface_projection(source.id,graph.results[source.id],key,stock.id,
                                   graph.results[stock.id],index,graph.body_names[stock.id],closest=True,**options)


class TorusMinorMeridianSplineTest(TestCase):
    def assertNearestArc(self, source, arc, face):
        self.assertEqual(arc.geom_type,cad.GeomType.CIRCLE)
        self.assertFalse(arc.is_closed)
        self.assertAlmostEqual(arc.radius,2.,places=7)
        for i in range(25):
            p = cad.Vertex(*source.position_at(i/24.))
            self.assertAlmostEqual(arc.distance_to(p),face.distance_to(p),delta=1.e-6)
            self.assertLess(face.distance_to(cad.Vertex(*arc.position_at(i/24.))),2.e-7)

    def test_exact_native_arc_for_each_rim_role_and_reversed_pose(self):
        face = torus()
        pose = cad.Pos(4.,-7.,3.)*cad.Rotation(-16.,27.,33.)
        for angles,role,limits in ((BOTH,'minor-clamped-both',V),(FIRST,'minor-clamped-start',(V[0],FIRST[-1])),
                                   (LAST,'minor-clamped-end',(LAST[0],V[1]))):
            with self.subTest(role=role):
                source = source_edge(angles)
                before = _brep(face),_brep(source)
                arc,actual = closest_spline_on_torus_minor_rims(source,face)
                self.assertEqual(actual,role)
                for t,v in zip((0.,1.),limits,strict=True):
                    self.assertLess((arc.position_at(t)-point(8.+2.*math.cos(v),2.*math.sin(v))).length,1.e-7)
                self.assertNearestArc(source,arc,face)
                reverse,reverse_role = closest_spline_on_torus_minor_rims(source.reversed().moved(pose),face.moved(pose))
                self.assertEqual(reverse_role,role)
                self.assertNearestArc(source.reversed().moved(pose),reverse,face.moved(pose))
                for t in (0.,.25,.67,1.):
                    self.assertLess((reverse.position_at(t)-arc.moved(pose).position_at(1.-t)).length,1.e-7)
                self.assertEqual((_brep(face),_brep(source)),before)

    def test_off_azimuth_tie_core_and_whole_plateau_fail_without_approximation(self):
        face = torus()
        core = cad.Edge.make_bezier(*(point(8.,z) for z in (-1.,-.4,.4,1.)))
        for curve,message in ((source_edge(azimuth=.2),'azimuth bounds'),
                              (source_edge((2.9,3.05,3.25,3.5)),'ambiguous middle'),
                              (source_edge((.82,.94,1.10,1.24)),'collapses to a minor rim point'),
                              (core,'ambiguous.*center')):
            with self.subTest(message=message):
                with self.assertRaisesRegex(ValueError,message):
                    closest_spline_on_torus_minor_rims(curve,face)

    def test_interior_recipe_remains_unchanged_and_role_validation_is_strict(self):
        graph,stock,source,_,key,index = scene(INSIDE)
        link,geometry = project(graph,stock,source,key,index)
        self.assertEqual(link['direction_mode'],MERIDIAN_SPLINE_MODES_BY_KIND[cad.GeomType.TORUS])
        self.assertNotIn('section_roles',link)
        self.assertEqual(len(geometry.edges),1)
        with self.assertRaisesRegex(ValueError,'no longer needs'):
            project(graph,stock,source,key,index,preserve_round_spline=TORUS_MERIDIAN_CLAMP)
        graph,stock,source,_,key,index = scene()
        link,_ = project(graph,stock,source,key,index)
        for wrong in ('clamped-both','minor-clamped-middle'):
            broken = deepcopy(link)
            broken['section_roles'] = [wrong]
            with self.assertRaisesRegex(ValueError,'minor-rim clamp role'):
                validate_surface_projection(broken)

    def test_saved_rim_roles_recover_after_loss_and_reject_older_archive(self):
        graph,stock,source,out,key,index = scene()
        link,geometry = project(graph,stock,source,key,index)
        self.assertEqual(link['section_roles'],['minor-clamped-both'])
        self.assertEqual(link['direction_mode'],TORUS_MERIDIAN_CLAMP)
        graph.edit(out.id,parameters={'entities':[],'links':[link]})
        expected, = [name for name,_ in geometry.edges]
        original = graph.feature_step(source.id).parameters
        graph.edit(source.id,parameters=spline_parameters(FIRST)[0])
        row, = lost_projections(graph,out.id)
        self.assertEqual(row.identifier,link['id'])
        self.assertEqual(graph.results[out.id].unresolved_section_curves,{expected})
        graph.edit(source.id,parameters=original)
        self.assertFalse(graph.link_issues.get(out.id))
        self.assertEqual(graph.results[out.id].linked_edges[0][0],expected)
        with TemporaryDirectory() as loc:
            p = Path(loc,'meridian-rims.fcad')
            save_snapshot(p,graph.latest_solid,[],[],feature_graph=graph)
            self.assertEqual(archive_version(p),TORUS_MERIDIAN_CLAMP_ARCHIVE)
            loaded = load_snapshot(p,include_feature_graph=True)[-1]
            self.assertEqual(loaded.feature_step(out.id).parameters['links'][0]['section_roles'],link['section_roles'])
            self.assertEqual(loaded.results[out.id].linked_edges[0][0],expected)
            with ZipFile(p) as src:
                entries = {name:src.read(name) for name in src.namelist()}
            meta = json.loads(entries['manifest.json'])
            meta['version'] = TORUS_MERIDIAN_CLAMP_ARCHIVE-1
            entries['manifest.json'] = json.dumps(meta)
            older = Path(loc,'older.fcad')
            with ZipFile(older,'w') as dst:
                for name,data in entries.items():
                    dst.writestr(name,data)
            with self.assertRaisesRegex(ValueError,'surface projection archive'):
                load_snapshot(older)

    def test_native_panel_previews_exact_single_arc_with_rim_role_and_undoes(self):
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph,stock,source,out,key,index = scene()
        manager,_ = viewport.SketchSceneConstraintsTest.viewport(self,out,graph)
        owner = owner_fixture.IndependentSketchProjectionTest.owner(self,manager)
        self.addCleanup(viewport.dispose_viewport_test_widget,owner.window)

        def show(panel):
            panel.session = manager.sketch_modifier
            owner.sketch_modifier_panel = panel
            self.addCleanup(viewport.dispose_viewport_test_widget,panel)

        owner.show_sketch_modifier_panel = show
        options = {'sketch_curve':source.id,'projection_face':stock.id}
        owner.choose_sketch_link_source = lambda kind,_title,*,allowed: options[kind]
        self.assertTrue(owner.start_sketch_surface_projection())
        panel,session = owner.sketch_modifier_panel,manager.sketch_modifier
        self.addCleanup(manager.stop_sketch_modifier)
        before = graph.to_data()
        with patch.object(session,'_picked_source',return_value=key), patch.object(session,'_picked_target',return_value=index):
            session.apply()
            session.apply()
        self.assertEqual(session.preview_link['direction_mode'],TORUS_MERIDIAN_CLAMP)
        row, = session.review_rows
        piece, = row.details
        self.assertEqual(piece.role,'minor-clamped-both')
        self.assertEqual(piece.native_type,'CIRCLE')
        review = panel.findChild(SketchIntersectionReview)
        self.assertIn('Clamped to both torus rims',review.rows.topLevelItem(0).child(0).text(0))
        self.assertEqual(manager.history_edit_graph.to_data(),before)
        session.original_mode = TORUS_MERIDIAN_CLAMP
        original = session.preview_link
        session.original_round_recipe = (original['section_topology'],original['section_roles'],None)
        relink,geometry = session._build_link(index,graph,'closest',None)
        self.assertEqual(relink['section_roles'],original['section_roles'])
        self.assertAlmostEqual(geometry.edges[0][1].length,2.3,places=7)
        changed = FeatureGraph.from_data(graph.to_data())
        changed.edit(source.id,parameters=spline_parameters(FIRST)[0])
        with self.assertRaisesRegex(ValueError,'keep the original round boundary roles'):
            session._build_link(index,changed,'closest',None)
        panel.apply_button.click()
        self.assertEqual(len(manager.history_edit_graph.results[out.id].linked_edges),1)
        manager.stop_sketch_modifier()
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(),before)
