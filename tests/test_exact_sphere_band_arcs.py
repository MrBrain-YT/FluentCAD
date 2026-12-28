"""Both latitude circles keep distinct roles in exact spherical band sections."""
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
from UI.model.exact_sphere_band_arcs import (
    SPHERE_BAND_ARCS_ARCHIVE, SPHERE_BAND_ARCS_SECTION, exact_sphere_band_arcs,
)
from UI.model.exact_sphere_sector_arcs import SPHERE_SECTOR_ARCS_ARCHIVE, exact_sphere_sector_arcs
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.project_to_surface import (
    SurfaceProjectionReferenceLost, _analytic_round_pair_geometry, live_spherical_section_source,
    make_face_pair_intersection,
)
from UI.model.sketch_group_relink_plan import GroupSurfaceRepairPlan
from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_surface_projection_session import SketchSurfaceProjectionSession
from UI.model.snapshot import load_snapshot, save_snapshot
from test_exact_sphere_plane_arcs import HOLES, N, X, Y, RADIUS, STATION, center_at, perforated, selection, wall
from test_round_face_modifications import _frozen
import test_sketch_scene_constraints as viewport_fixture
import test_zz_sketch_intersection_groups as group_fixture


EXPECTED = ['sphere-band-trim-ph-sector-2:1', 'sphere-band-trim-pl-sector-7:1']


def ball(low=-4.,high=23.,azimuth=360.):
    return cad.Solid.make_sphere(8.,angle1=low,angle2=high,angle3=azimuth)


def latitude_phases(latitude):
    phase=math.atan2(Y.Z,X.Z)
    station=8.*math.sin(math.radians(latitude))
    half=math.acos((station-STATION*N.Z)/(RADIUS*math.hypot(X.Z,Y.Z)))
    return sorted(((phase+half)%math.tau,(phase-half)%math.tau))


def fixture(low=-4.,high=23.):
    model=_frozen(ball(low,high))
    sheet=_frozen(cad.Solid.extrude(perforated(),-.2*N))
    moved=Feature.create('Plate station','move',{'translation':[f'{axis:.17g} * shift' for axis in N]},sheet.id)
    support=Feature.create('Receiving workplane','datum_plane',{})
    sketch=Feature.create('Latitude endpoint links','planar_sketch',{'entities':[]},support.id)
    graph=FeatureGraph([model,sheet,moved,support,sketch],{'shift':'0 mm'})
    return graph,model,moved,sketch


def link_for(graph,one,two,**kw):
    return make_face_pair_intersection(*selection(graph,one),*selection(graph,two,planar=True),
                                       exact_sphere_band_arcs=True,**kw)


class ExactSphereBandArcsTest(TestCase):
    def assert_bound_geometry(self, parts, sphere, plate, *, pose=None):
        self.assertEqual([x.role for x in parts],EXPECTED)
        for part, hole_index, latitude in zip(parts,(0,2),(23.,-4.),strict=True):
            theta,hole=HOLES[hole_index]
            start=theta+2.*math.asin(hole/(2.*RADIUS))
            end=min(t for t in latitude_phases(latitude) if t > start)
            edge=part.edge
            self.assertTrue(edge.is_valid)
            self.assertEqual(edge.geom_type,cad.GeomType.CIRCLE)
            self.assertFalse(edge.is_closed)
            self.assertAlmostEqual(edge.radius,RADIUS,places=7)
            self.assertAlmostEqual(edge.length,RADIUS*(end-start),places=6)
            for t,phase in ((0.,start),(1.,end)):
                p=center_at(phase)
                if pose:
                    p=cad.Vertex(*p).moved(pose).center()
                self.assertLess((edge.position_at(t)-p).length,2.e-6)
            for t in (.11,.43,.72):
                v=cad.Vertex(*edge.position_at(t))
                self.assertLess(v.distance_to(sphere),2.e-6)
                self.assertLess(v.distance_to(plate),2.e-6)

    def test_plate_to_both_latitudes_have_exact_endpoints_under_common_rigid_pose(self):
        support,plate=wall(ball()),perforated()
        self.assert_bound_geometry(exact_sphere_band_arcs(support,plate),support,plate)
        pose=cad.Location((18.,-30.,16.),(-25.,36.,17.))
        rotated_sphere,rotated_plate=support.moved(pose),plate.moved(pose)
        self.assert_bound_geometry(exact_sphere_band_arcs(rotated_plate,rotated_sphere),
                                   rotated_sphere,rotated_plate,pose=pose)

    def test_one_arc_can_run_from_lower_to_upper_latitude_with_no_plate_endpoint(self):
        support,plate=wall(ball(16.,33.)),perforated()
        arcs=exact_sphere_band_arcs(support,plate)
        self.assertEqual([x.role for x in arcs],['sphere-band-trim-lh-sector-3:1',
                                               'sphere-band-trim-hp-sector-5:1',
                                               'sphere-band-trim-pl-sector-6:1'])
        e=arcs[0].edge
        self.assertAlmostEqual(e.position_at(0.).Z,8.*math.sin(math.radians(16.)),places=7)
        self.assertAlmostEqual(e.position_at(1.).Z,8.*math.sin(math.radians(33.)),places=7)
        a,b=(latitude_phases(v)[0] for v in (16.,33.))
        self.assertAlmostEqual(e.length,RADIUS*(b-a),places=7)
        self.assertGreater(min(cad.Vertex(*e.position_at(t)).distance_to(edge)
                               for t in (0.,1.) for edge in plate.edges()),.1)

    def test_sector_support_full_sphere_and_simultaneous_rim_contacts_fail_closed(self):
        plate=perforated()
        for solid in (cad.Solid.make_sphere(8.),ball(azimuth=240.),ball(low=-90.)):
            with self.assertRaisesRegex(ValueError,'two complete latitude circles'):
                exact_sphere_band_arcs(wall(solid),plate)
        with self.assertRaisesRegex(ValueError,'two native meridians'):
            exact_sphere_sector_arcs(wall(ball()),plate)
        # Exact entry of a separate plate hole at the upper latitude contact.
        hole=.50
        phase=latitude_phases(23.)[0]+2.*math.asin(hole/(2.*RADIUS))
        with self.assertRaisesRegex(ValueError,'simultaneous|transversely'):
            exact_sphere_band_arcs(wall(ball()),perforated((*HOLES,(phase,hole))))

    def test_equal_slot_change_from_latitude_to_plate_refuses_rebuild_and_relink(self):
        graph,source,plate,_=fixture(-8.,16.)
        archived,geometry=link_for(graph,source,plate)
        changed,src2,plate2,_=fixture(-8.,20.)
        fresh,_=link_for(changed,src2,plate2)
        self.assertEqual(archived['section_topology'],fresh['section_topology'])
        self.assertEqual([r.rsplit('-',1)[1] for r in archived['section_roles']],
                         [r.rsplit('-',1)[1] for r in fresh['section_roles']])
        self.assertEqual(archived['section_roles'][-1],'sphere-band-trim-hl-sector-7:1')
        self.assertEqual(fresh['section_roles'][-1],'sphere-band-trim-pl-sector-7:1')
        with self.assertRaisesRegex(SurfaceProjectionReferenceLost,'lost or split'):
            _analytic_round_pair_geometry(archived,wall(changed.results[src2.id]),perforated(),creating=False)
        session=SimpleNamespace(source=selection(changed,src2)[3],face_pair=True,
                                source_id=src2.id,target_id=plate2.id,repair_id=archived['id'],
                                original_mode=SPHERE_BAND_ARCS_SECTION,locked_section_source=None,
                                original_sphere_pair=None, original_round_slot_topology=None,
                                original_plate_section=None, original_cone_window_section=None,
                                original_bounded_spline=False,
                                original_round_recipe=(archived['section_topology'],archived['section_roles'],None))
        with self.assertRaisesRegex(ValueError,'preserve the split circular section sectors'):
            SketchSurfaceProjectionSession._build_link(session,selection(changed,plate2,planar=True)[3],
                                                       changed,SPHERE_BAND_ARCS_SECTION,None)
        pinned,pinned_geo=link_for(graph,source,plate,link_id=archived['id'],
                                   locked_sphere_plane_source=archived['source_face'])
        self.assertEqual(pinned['source_face'],archived['source_face'])
        self.assertEqual(pinned['section_roles'],archived['section_roles'])
        group_fixture.assert_same_named_geometry(geometry.edges,pinned_geo.edges)

    def test_archive_preserves_branch_ownership_and_last_live_curves_after_loss(self):
        graph,source,plate,sketch=fixture()
        link,geometry=link_for(graph,source,plate)
        self.assertEqual(GroupSurfaceRepairPlan(link).settings,(SPHERE_BAND_ARCS_SECTION,None))
        self.assertEqual(live_spherical_section_source(graph,link),selection(graph,source)[3])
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
            filename=Path(folder,'Latitude-owned arcs.fcad')
            save_snapshot(filename,graph.latest_solid,[],[],feature_graph=graph)
            opened=load_snapshot(filename,include_feature_graph=True)[-1]
            self.assertEqual(opened.to_data(),graph.to_data())
            with ZipFile(filename) as saved:
                entries={name:saved.read(name) for name in saved.namelist()}
            meta=json.loads(entries['manifest.json'])
            self.assertEqual(meta['version'],SPHERE_BAND_ARCS_ARCHIVE)
            entries['manifest.json']=json.dumps({**meta,'version':SPHERE_SECTOR_ARCS_ARCHIVE})
            with ZipFile(filename,'w') as saved:
                for name,data in entries.items():
                    saved.writestr(name,data)
            with self.assertRaisesRegex(ValueError,'projection archive data'):
                load_snapshot(filename,include_feature_graph=True)
        opened.set_parameters({'shift':'0 mm'})
        self.assertFalse(lost_projections(opened,sketch.id))
        group_fixture.assert_same_named_geometry(geometry.edges,opened.results[sketch.id].linked_edges)

    def test_native_preview_names_both_latitudes_and_apply_is_one_undo(self):
        self.app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph,source,plate,sketch=fixture()
        editor,_hover=viewport_fixture.SketchSceneConstraintsTest.viewport(self,sketch,graph)
        owner,statuses=group_fixture.SectionReviewControlsTest.owner(self,editor)
        group_fixture.SectionReviewControlsTest.choose(self,owner,source,plate,second_title='Choose the Second Solid')
        before=graph.to_data()
        self.assertTrue(owner.start_sketch_surface_projection(face_pair=True))
        panel=owner.sketch_modifier_panel
        arcs=panel.findChild(QtWidgets.QCheckBox,'sketchFacePairExactSphereBandArcs')
        sector=panel.findChild(QtWidgets.QCheckBox,'sketchFacePairExactSphereSectorArcs')
        self.assertTrue(sector.isEnabled())
        arcs.setChecked(True)
        self.assertFalse(sector.isEnabled())
        session=editor.sketch_modifier
        session._picked_source=lambda:selection(graph,source)[3]
        session._picked_target=lambda:selection(graph,plate,planar=True)[3]
        editor._on_click()
        editor._on_click()
        self.assertTrue(panel.apply_button.isEnabled())
        self.assertEqual(session.preview_link['direction_mode'],SPHERE_BAND_ARCS_SECTION)
        review=panel.findChild(SketchIntersectionReview)
        self.assertEqual([review.rows.topLevelItem(i).text(0) for i in range(2)],
                         ['Spherical band arc 2: Plate edge → Upper latitude',
                          'Spherical band arc 7: Plate edge → Lower latitude'])
        self.assertEqual(graph.to_data(),before)
        panel.apply_button.click()
        panel.done_button.click()
        self.assertFalse(statuses)
        self.assertEqual(len(editor.history_edit_graph.results[sketch.id].linked_edges),2)
        self.assertTrue(editor.undo_solid())
        self.assertEqual(editor.history_edit_graph.to_data(),before)
