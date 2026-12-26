"""A rational meridian spline has an exact clipped arc on a regular spherical band."""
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
    MERIDIAN_SPLINE_MODES_BY_KIND, SPHERE_MERIDIAN_CLAMP, SPHERE_MERIDIAN_CLAMP_ARCHIVE,
    closest_spline_on_sphere_latitude_rims,
)
from UI.model.snapshot import load_snapshot, save_snapshot
from test_piecewise_sphere_closest import sphere
from test_planar_patch_surface import _brep
from test_sheet_base_flange import archive_version
from test_zz_sweep_native_guides import frozen
import test_independent_sketch_projection as owner_fixture
import test_sketch_scene_constraints as viewport


BOTH = (-.70,-.34,.32,.94)
LOWER = (-.70,-.28,.10,.38)
UPPER = (.02,.23,.49,.94)
INSIDE = (.01,.14,.27,.39)
AZIMUTH = .9
LATITUDES = (-.10,.55)
WEIGHTS = (1.,.8,1.2,1.)


def point(radius, latitude, longitude=AZIMUTH):
    distance = radius*math.cos(latitude)
    return cad.Vector(distance*math.cos(longitude),distance*math.sin(longitude),radius*math.sin(latitude))


def radial_edge(angles=BOTH, azimuth=AZIMUTH):
    return cad.Edge.make_bezier(*(point(9.,v,azimuth) for v in angles),weights=WEIGHTS)


def parameters(angles):
    return {'points':{k:[9.*math.cos(v),9.*math.sin(v)] for k,v in zip('abcd',angles,strict=True)},
            'entities':[{'type':'nurbs','degree':3,'points':list('abcd'),
                         'knots':[0.]*4+[1.]*4,'weights':list(WEIGHTS)}]}


def scene(angles=BOTH):
    solid = cad.Solid.make_sphere(5.,angle1=math.degrees(LATITUDES[0]),angle2=math.degrees(LATITUDES[1]),
                                  angle3=math.degrees(.75)).rotate(cad.Axis.Z,math.degrees(.55))
    stock = frozen('Finite spherical sector',solid)
    x,y = math.cos(AZIMUTH),math.sin(AZIMUTH)
    carrier = Feature.create('Sphere meridian carrier','datum_plane',{'normal':[y,-x,0.],'x_dir':[x,y,0.]})
    source = Feature.create('Cubic spherical meridian spline','planar_sketch',parameters(angles),carrier.id)
    out = Feature.create('Closest section','planar_sketch',{'entities':[]},carrier.id)
    graph = FeatureGraph([stock,carrier,source,out])
    key, = dict(named_surface_projection_curves(graph.results[source.id]))
    slot = next(i for i,f in enumerate(graph.results[stock.id].faces()) if f.geom_type==cad.GeomType.SPHERE)
    return graph,stock,source,out,key,slot


def project(graph,stock,source,key,index,**options):
    return make_surface_projection(source.id,graph.results[source.id],key,stock.id,
                                   graph.results[stock.id],index,graph.body_names[stock.id],closest=True,**options)


class SphereMeridianLatitudeSplineTest(TestCase):
    def assertExactNearest(self, source, arc, face):
        self.assertEqual(arc.geom_type,cad.GeomType.CIRCLE)
        self.assertFalse(arc.is_closed)
        self.assertAlmostEqual(arc.radius,5.,places=7)
        for i in range(25):
            p = cad.Vertex(*source.position_at(i/24.))
            self.assertAlmostEqual(arc.distance_to(p),face.distance_to(p),delta=1.e-6)
            self.assertLess(face.distance_to(cad.Vertex(*arc.position_at(i/24.))),2.e-7)

    def test_exact_native_arc_for_each_latitude_role_on_sector_and_full_band(self):
        for face in (sphere(),sphere(u=(0.,math.tau))):
            for angles,role,limits in ((BOTH,'latitude-clamped-both',LATITUDES),
                                       (LOWER,'latitude-clamped-start',(LATITUDES[0],LOWER[-1])),
                                       (UPPER,'latitude-clamped-end',(UPPER[0],LATITUDES[1]))):
                with self.subTest(role=role,u=face.area):
                    source = radial_edge(angles)
                    before = _brep(source),_brep(face)
                    arc,actual = closest_spline_on_sphere_latitude_rims(source,face)
                    self.assertEqual(actual,role)
                    for t,v in zip((0.,1.),limits,strict=True):
                        self.assertLess((arc.position_at(t)-point(5.,v)).length,1.e-7)
                    self.assertExactNearest(source,arc,face)
                    self.assertEqual((_brep(source),_brep(face)),before)

    def test_pose_and_reversal_preserve_directed_native_meridian(self):
        source,face = radial_edge(),sphere()
        arc,role = closest_spline_on_sphere_latitude_rims(source,face)
        pose = cad.Pos(-3.,8.,12.)*cad.Rotation(31.,-22.,44.)
        reversed_source = source.reversed().moved(pose)
        moved,actual = closest_spline_on_sphere_latitude_rims(reversed_source,face.moved(pose))
        self.assertEqual(actual,role)
        self.assertExactNearest(reversed_source,moved,face.moved(pose))
        for t in (0.,.11,.36,.78,1.):
            self.assertLess((moved.position_at(t)-arc.moved(pose).position_at(1.-t)).length,1.e-7)

    def test_outside_azimuth_polar_support_hole_and_collapsed_latitude_refused(self):
        face = sphere()
        with self.assertRaisesRegex(ValueError,'sphere azimuth bounds'):
            closest_spline_on_sphere_latitude_rims(radial_edge(azimuth=.2),face)
        with self.assertRaisesRegex(ValueError,'away from both poles'):
            closest_spline_on_sphere_latitude_rims(radial_edge(),sphere(v=(-.1,math.pi/2.)))
        with self.assertRaises(ValueError):
            closest_spline_on_sphere_latitude_rims(radial_edge(),sphere(holes=((.8,.35,.08),)))
        with self.assertRaisesRegex(ValueError,'collapses to a latitude rim point'):
            closest_spline_on_sphere_latitude_rims(radial_edge((.71,.86,1.,1.16)),face)

    def test_regular_interior_keeps_legacy_recipe_and_kind_roles_are_not_interchangeable(self):
        graph,stock,source,_,key,index = scene(INSIDE)
        link,geometry = project(graph,stock,source,key,index)
        self.assertEqual(link['direction_mode'],MERIDIAN_SPLINE_MODES_BY_KIND[cad.GeomType.SPHERE])
        self.assertNotIn('section_roles',link)
        self.assertEqual(len(geometry.edges),1)
        with self.assertRaisesRegex(ValueError,'no longer needs'):
            project(graph,stock,source,key,index,preserve_round_spline=SPHERE_MERIDIAN_CLAMP)
        graph,stock,source,_,key,index = scene()
        link,_ = project(graph,stock,source,key,index)
        with self.assertRaisesRegex(ValueError,'latitude-rim clamp role'):
            validate_surface_projection({**deepcopy(link),'section_roles':['minor-clamped-both']})

    def test_saved_latitude_mode_recovers_same_native_id_and_gates_archive(self):
        graph,stock,source,out,key,index = scene()
        link,geometry = project(graph,stock,source,key,index)
        self.assertEqual(link['direction_mode'],SPHERE_MERIDIAN_CLAMP)
        self.assertEqual(link['section_roles'],['latitude-clamped-both'])
        graph.edit(out.id,parameters={'entities':[],'links':[link]})
        expected, = [name for name,_ in geometry.edges]
        self.assertAlmostEqual(geometry.edges[0][1].length,3.25,places=7)
        graph.edit(source.id,parameters=parameters(LOWER))
        row, = lost_projections(graph,out.id)
        self.assertEqual(row.identifier,link['id'])
        self.assertEqual(graph.results[out.id].unresolved_section_curves,{expected})
        graph.edit(source.id,parameters=parameters(BOTH))
        self.assertFalse(graph.link_issues.get(out.id))
        self.assertEqual(graph.results[out.id].linked_edges[0][0],expected)
        with TemporaryDirectory() as loc:
            p = Path(loc,'sphere latitude rims.fcad')
            save_snapshot(p,graph.latest_solid,[],[],feature_graph=graph)
            self.assertEqual(archive_version(p),SPHERE_MERIDIAN_CLAMP_ARCHIVE)
            loaded = load_snapshot(p,include_feature_graph=True)[-1]
            self.assertEqual(loaded.feature_step(out.id).parameters['links'][0]['section_roles'],link['section_roles'])
            self.assertEqual(loaded.results[out.id].linked_edges[0][0],expected)
            with ZipFile(p) as src:
                entries = {name:src.read(name) for name in src.namelist()}
            meta = json.loads(entries['manifest.json'])
            meta['version'] = SPHERE_MERIDIAN_CLAMP_ARCHIVE-1
            entries['manifest.json'] = json.dumps(meta)
            older = Path(loc,'old sphere latitude.fcad')
            with ZipFile(older,'w') as dst:
                for name,data in entries.items():
                    dst.writestr(name,data)
            with self.assertRaisesRegex(ValueError,'surface projection archive'):
                load_snapshot(older)

    def test_native_panel_previews_latitude_label_refuses_mismatched_relink_and_undoes(self):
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
        mode = panel.findChild(QtWidgets.QComboBox,'sketchSurfaceProjectionDirection')
        mode.setCurrentIndex(mode.findData('closest'))
        before = graph.to_data()
        with patch.object(session,'_picked_source',return_value=key), patch.object(session,'_picked_target',return_value=index), \
                patch.object(session,'status',wraps=session.status) as status:
            session.apply()
            session.apply()
        self.assertIsNotNone(session.preview_link,status.call_args_list)
        self.assertEqual(session.preview_link['direction_mode'],SPHERE_MERIDIAN_CLAMP)
        row, = session.review_rows
        piece, = row.details
        self.assertEqual(piece.role,'latitude-clamped-both')
        review = panel.findChild(SketchIntersectionReview)
        self.assertIn('Clamped to both latitude rims',review.rows.topLevelItem(0).child(0).text(0))
        self.assertEqual(manager.history_edit_graph.to_data(),before)
        session.original_mode = SPHERE_MERIDIAN_CLAMP
        original = session.preview_link
        session.original_round_recipe = (original['section_topology'],original['section_roles'],None)
        relink,geometry = session._build_link(index,graph,'closest',None)
        self.assertEqual(relink['section_roles'],original['section_roles'])
        self.assertAlmostEqual(geometry.edges[0][1].length,3.25,places=7)
        changed = FeatureGraph.from_data(graph.to_data())
        changed.edit(source.id,parameters=parameters(LOWER))
        with self.assertRaisesRegex(ValueError,'keep the original round boundary roles'):
            session._build_link(index,changed,'closest',None)
        panel.apply_button.click()
        self.assertEqual(len(manager.history_edit_graph.results[out.id].linked_edges),1)
        manager.stop_sketch_modifier()
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(),before)
