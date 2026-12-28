"""Tilted circular intersections retain each physical meridian endpoint."""
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from zipfile import ZipFile

import build123d as cad
from PySide6 import QtWidgets

from UI.main.sketch_intersection_review import SketchIntersectionReview
from UI.model.exact_sphere_plane_section import SPHERE_PLANE_ARCS_ARCHIVE, exact_sphere_plane_arcs
from UI.model.exact_sphere_sector_arcs import (
    SPHERE_SECTOR_ARCS_ARCHIVE, SPHERE_SECTOR_ARCS_SECTION, exact_sphere_sector_arcs,
)
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.project_to_surface import (
    SurfaceProjectionReferenceLost, _analytic_round_pair_geometry, live_spherical_section_source,
    make_face_pair_intersection, validate_surface_projection,
)
from UI.model.sketch_group_relink_plan import GroupSurfaceRepairPlan
from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_surface_projection_session import SketchSurfaceProjectionSession
from UI.model.snapshot import load_snapshot, save_snapshot
from test_exact_sphere_plane_arcs import HOLES, N, X, Y, RADIUS, STATION, center_at, perforated, selection, wall
from test_round_face_modifications import _frozen
import test_sketch_scene_constraints as viewport_fixture
import test_zz_sketch_intersection_groups as group_fixture


ROLES = ['sphere-trim-pp-sector-2:1', 'sphere-trim-ph-sector-5:1']


def sphere_at(azimuth, **kwargs):
    return cad.Solid.make_sphere(8., angle3=azimuth, **kwargs)


def meridian_phase(azimuth_degree):
    phi = math.radians(azimuth_degree)
    m = cad.Vector(-math.sin(phi),math.cos(phi),0.)
    radial = cad.Vector(math.cos(phi),math.sin(phi),0.)
    a,b,c = m.dot(X),m.dot(Y),-m.dot(STATION*N)/RADIUS
    center = math.atan2(b,a)
    half = math.acos(c/math.hypot(a,b))
    roots = [(center+t)%math.tau for t in (half,-half)]
    (phase,) = [t for t in roots if center_at(t).dot(radial)>0.]
    return phase


def fixture(azimuth=210.):
    sphere = _frozen(sphere_at(azimuth))
    plate = _frozen(cad.Solid.extrude(perforated(), -.2*N))
    moved = Feature.create('Tilted section plate station','move',
                           {'translation':[f'{axis:.17g} * shift' for axis in N]},plate.id)
    support = Feature.create('Receiving workplane','datum_plane',{})
    sketch = Feature.create('Ordered meridian endpoint ownership','planar_sketch',{'entities':[]},support.id)
    return FeatureGraph([sphere,plate,moved,support,sketch],{'shift':'0 mm'}),sphere,moved,sketch


def link_for(graph, source, plate):
    return make_face_pair_intersection(*selection(graph,source),*selection(graph,plate,planar=True),
                                       exact_sphere_sector_arcs=True)


class ExactSphereSectorArcsTest(TestCase):
    def assert_arc_geometry(self, arcs, support, plate, *, pose=None):
        self.assertEqual([x.role for x in arcs],ROLES)
        cuts = [2.*math.asin(h/(2.*RADIUS)) for _,h in HOLES]
        limits = ((HOLES[0][0]+cuts[0],HOLES[1][0]-cuts[1]),
                  (HOLES[1][0]+cuts[1],meridian_phase(210.)))
        for part,(start,end) in zip(arcs,limits,strict=True):
            edge=part.edge
            self.assertEqual(edge.geom_type,cad.GeomType.CIRCLE)
            self.assertFalse(edge.is_closed)
            self.assertAlmostEqual(edge.radius,RADIUS,places=7)
            self.assertAlmostEqual(edge.length,RADIUS*(end-start),places=6)
            for t,phase in ((0.,start),(1.,end)):
                p=center_at(phase)
                if pose:
                    p=cad.Vertex(*p).moved(pose).center()
                self.assertLess((edge.position_at(t)-p).length,2.e-6)
            for t in (0.,.17,.54,.88,1.):
                vertex=cad.Vertex(*edge.position_at(t))
                self.assertLess(vertex.distance_to(support),2.e-6)
                self.assertLess(vertex.distance_to(plate),2.e-6)

    def test_exact_tilted_arcs_end_on_named_meridian_before_and_after_a_common_pose(self):
        support,plate = wall(sphere_at(210.)),perforated()
        self.assert_arc_geometry(exact_sphere_sector_arcs(support,plate),support,plate)
        pose=cad.Location((18.,-30.,16.),(-25.,36.,17.))
        moved_sphere,moved_plate=support.moved(pose),plate.moved(pose)
        self.assert_arc_geometry(exact_sphere_sector_arcs(moved_plate,moved_sphere),moved_sphere,moved_plate,pose=pose)
        with self.assertRaisesRegex(ValueError,'complete spherical support'):
            exact_sphere_plane_arcs(support,plate)

    def test_both_meridians_keep_distinct_native_endpoint_roles(self):
        support,plate = wall(sphere_at(210.)),perforated(HOLES[1:])
        parts=exact_sphere_sector_arcs(support,plate)
        self.assertEqual(len(parts),2)
        lower=next(p for p in parts if p.role.startswith('sphere-trim-lp-'))
        upper=next(p for p in parts if p.role.startswith('sphere-trim-ph-'))
        self.assertLess((lower.edge.position_at(0.)-center_at(meridian_phase(0.))).length,2.e-6)
        self.assertLess((upper.edge.position_at(1.)-center_at(meridian_phase(210.))).length,2.e-6)
        self.assertAlmostEqual(lower.edge.length+upper.edge.length,
                               RADIUS*((meridian_phase(210.)-meridian_phase(0.)) % math.tau
                                       -4.*math.asin(HOLES[1][1]/(2.*RADIUS))),
                               places=6)

    def test_excludes_missing_two_meridians_short_section_and_simultaneous_contacts(self):
        with self.assertRaisesRegex(ValueError,'two native meridians'):
            exact_sphere_sector_arcs(wall(cad.Solid.make_sphere(8.)),perforated())
        with self.assertRaisesRegex(ValueError,'two native meridians'):
            exact_sphere_sector_arcs(wall(sphere_at(210.,angle1=-45.)),perforated())
        with self.assertRaisesRegex(ValueError,'two to four separate'):
            exact_sphere_sector_arcs(wall(sphere_at(112.)),perforated())
        # Add a new hole whose entry lies at exactly the active meridian.
        # Its center is angularly offset, so this is not an ordinary tangency.
        hole=.50
        phase=meridian_phase(210.)+2.*math.asin(hole/(2.*RADIUS))
        with self.assertRaisesRegex(ValueError,'tangent|simultaneous|transversely'):
            exact_sphere_sector_arcs(wall(sphere_at(210.)),perforated((*HOLES,(phase,hole))))

    def test_rebuild_preserves_meridian_owners_and_relink_preserves_sectors(self):
        g,source,plate,_=fixture(275.)
        saved,_=link_for(g,source,plate)
        other_g,other_s,other_p,_=fixture(295.)
        other,_=link_for(other_g,other_s,other_p)
        self.assertEqual(saved['section_topology'],other['section_topology'])
        self.assertNotEqual(saved['section_roles'],other['section_roles'])
        with self.assertRaisesRegex(SurfaceProjectionReferenceLost,'lost or split'):
            _analytic_round_pair_geometry(saved,wall(other_g.results[other_s.id]),perforated(),creating=False)
        # Within the same sector, changing the expected end from the true
        # meridian to the plate is also not a valid match.
        roles=saved['section_roles']
        wrong={**saved,'section_roles':[roles[0].replace('-pp-','-lp-'),*roles[1:]]}
        validate_surface_projection(wrong)
        with self.assertRaisesRegex(SurfaceProjectionReferenceLost,'lost or split'):
            _analytic_round_pair_geometry(wrong,wall(g.results[source.id]),perforated(),creating=False)
        def preview(graph, one, two):
            session=SimpleNamespace(source=selection(graph,one)[3],face_pair=True,
                                    source_id=one.id,target_id=two.id,repair_id=saved['id'],
                                    original_mode=SPHERE_SECTOR_ARCS_SECTION,locked_section_source=None,
                                    original_sphere_pair=None, original_round_slot_topology=None,
                                    original_plate_section=None, original_cone_window_section=None,
                                    original_bounded_spline=False,
                                    original_round_recipe=(saved['section_topology'],saved['section_roles'],None))
            return SketchSurfaceProjectionSession._build_link(
                session,selection(graph,two,planar=True)[3],graph,SPHERE_SECTOR_ARCS_SECTION,None)
        fixed,_=preview(g,source,plate)
        self.assertEqual(fixed['section_roles'],saved['section_roles'])
        with self.assertRaisesRegex(ValueError,'preserve the split circular section sectors'):
            preview(other_g,other_s,other_p)

    def test_archive_reopen_restores_sector_roles_after_sheet_station_restoration(self):
        graph,source,plate,sketch=fixture()
        link,geometry=link_for(graph,source,plate)
        self.assertEqual(link['section_roles'],ROLES)
        self.assertEqual(GroupSurfaceRepairPlan(link).settings,(SPHERE_SECTOR_ARCS_SECTION,None))
        self.assertEqual(live_spherical_section_source(graph,link),selection(graph,source)[3])
        for bad in ([ROLES[1],ROLES[0]],[ROLES[0],ROLES[1].replace('-5:','-2:')],
                    [ROLES[0],ROLES[1].replace('-ph-','-pp-')]):
            with self.assertRaisesRegex(ValueError,'distinct sectors and endpoint owners'):
                validate_surface_projection({**link,'section_roles':bad})
        graph.edit(sketch.id,parameters={'entities':[],'links':[link]})
        graph.set_parameters({'shift':'.15 mm'})
        live=graph.results[sketch.id].linked_edges
        self.assertFalse(lost_projections(graph,sketch.id))
        self.assertEqual([i for i,_ in live],[i for i,_ in geometry.edges])
        self.assertNotAlmostEqual(geometry.edges[1][1].length,live[1][1].length,places=4)
        graph.set_parameters({'shift':'6 mm'})
        self.assertEqual(lost_projections(graph,sketch.id)[0].identifier,link['id'])
        group_fixture.assert_same_named_geometry(live,graph.results[sketch.id].linked_edges)
        with TemporaryDirectory() as folder:
            filename=Path(folder,'Meridian-owned arcs.fcad')
            save_snapshot(filename,graph.latest_solid,[],[],feature_graph=graph)
            opened=load_snapshot(filename,include_feature_graph=True)[-1]
            self.assertEqual(opened.to_data(),graph.to_data())
            with ZipFile(filename) as saved:
                entries={name:saved.read(name) for name in saved.namelist()}
            meta=json.loads(entries['manifest.json'])
            self.assertEqual(meta['version'],SPHERE_SECTOR_ARCS_ARCHIVE)
            entries['manifest.json']=json.dumps({**meta,'version':SPHERE_PLANE_ARCS_ARCHIVE})
            with ZipFile(filename,'w') as saved:
                for name,data in entries.items():
                    saved.writestr(name,data)
            with self.assertRaisesRegex(ValueError,'projection archive data'):
                load_snapshot(filename,include_feature_graph=True)
        opened.set_parameters({'shift':'0 mm'})
        self.assertFalse(lost_projections(opened,sketch.id))
        group_fixture.assert_same_named_geometry(geometry.edges,opened.results[sketch.id].linked_edges)

    def test_native_preview_names_physical_ends_and_commits_as_one_undo(self):
        self.app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph,source,plate,sketch=fixture()
        editor,_hover=viewport_fixture.SketchSceneConstraintsTest.viewport(self,sketch,graph)
        owner,statuses=group_fixture.SectionReviewControlsTest.owner(self,editor)
        group_fixture.SectionReviewControlsTest.choose(self,owner,source,plate,second_title='Choose the Second Solid')
        before=graph.to_data()
        self.assertTrue(owner.start_sketch_surface_projection(face_pair=True))
        panel=owner.sketch_modifier_panel
        arcs=panel.findChild(QtWidgets.QCheckBox,'sketchFacePairExactSphereSectorArcs')
        full=panel.findChild(QtWidgets.QCheckBox,'sketchFacePairExactSpherePlaneArcs')
        arcs.setChecked(True)
        self.assertFalse(full.isEnabled())
        session=editor.sketch_modifier
        session._picked_source=lambda:selection(graph,source)[3]
        session._picked_target=lambda:selection(graph,plate,planar=True)[3]
        editor._on_click()
        editor._on_click()
        self.assertTrue(panel.apply_button.isEnabled())
        self.assertEqual(session.preview_link['direction_mode'],SPHERE_SECTOR_ARCS_SECTION)
        review=panel.findChild(SketchIntersectionReview)
        self.assertEqual([review.rows.topLevelItem(i).text(0) for i in range(2)],
                         ['Spherical sector arc 2: Plate edge → Plate edge',
                          'Spherical sector arc 5: Plate edge → Second meridian'])
        self.assertEqual(graph.to_data(),before)
        panel.apply_button.click()
        panel.done_button.click()
        self.assertFalse(statuses)
        self.assertEqual(len(editor.history_edit_graph.results[sketch.id].linked_edges),2)
        self.assertTrue(editor.undo_solid())
        self.assertEqual(editor.history_edit_graph.to_data(),before)
