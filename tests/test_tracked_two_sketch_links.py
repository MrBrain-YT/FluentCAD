"""Explicit fitted branch tracking stores authored boundary pairs through replay."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

from UI.model.project_to_surface import (
    SKETCH_PAIR_GROUP, make_sketch_curve_intersection, named_surface_projection_curves,
    same_surface_projection, validate_surface_projection,
)
from UI.model.sketch_lost_projections import lost_projections
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.tracked_two_sketch_sections import TRACKED_TWO_SKETCH_SECTION, TRACKED_TWO_SKETCH_SECTION_ARCHIVE
from test_exact_closed_conic_sketch_section import linked_fixture
from test_exact_open_conic_sketch_rail_links import set_arc


def design():
    graph, first, second, receiver = linked_fixture(lo=-1.,hi=3.5)
    set_arc(graph,first,12.,345.)
    return graph,first,second,receiver


def link_pair(graph, first, second, **options):
    source,target=graph.results[first.id],graph.results[second.id]
    (start,_),=named_surface_projection_curves(source)
    (end,_),=named_surface_projection_curves(target)
    return make_sketch_curve_intersection(first.id,source,start,second.id,target,end,all_pieces=True,**options)


class TrackedTwoSketchLinkTest(TestCase):
    def test_opt_in_has_ordered_roles_and_a_legacy_group_never_upgrades_automatically(self):
        graph,first,second,receiver=design()
        old,_=link_pair(graph,first,second)
        self.assertEqual(old['direction_mode'],SKETCH_PAIR_GROUP)
        self.assertNotIn('section_roles',old)
        new,geometry=link_pair(graph,first,second,tracked_boundaries=True)
        self.assertEqual(new['direction_mode'],TRACKED_TWO_SKETCH_SECTION)
        self.assertEqual(new['section_roles'],['first-start>second-start','first-end>second-start'])
        self.assertTrue(same_surface_projection(old,new))
        with self.assertRaisesRegex(ValueError,'ordered authored'):
            validate_surface_projection({**new,'section_roles':new['section_roles'][::-1]})
        with self.assertRaisesRegex(ValueError,'fitted multi-branch'):
            link_pair(graph,first,second,tracked_boundaries=True,exact_affine=True)
        graph.edit(receiver.id,parameters={'entities':[],'links':[new]})
        graph.set_parameters({'radius_control':'3.2 mm'})
        self.assertFalse(lost_projections(graph,receiver.id))
        current=graph.results[receiver.id].linked_edges
        self.assertEqual([n for n,_ in current],[n for n,_ in geometry.edges])
        self.assertGreater(current[0][1].position_at(0.).Y,0.)
        self.assertLess(current[1][1].position_at(0.).Y,0.)
        before=graph.feature_step(second.id)
        graph.edit(second.id,parameters={**before.parameters,'points':{'a':[-1.,7.5],'b':[1.2,8.6]}})
        self.assertTrue(lost_projections(graph,receiver.id))
        self.assertEqual(len(graph.results[receiver.id].linked_edges),2)

    def test_archive_protects_role_order_and_requires_v794(self):
        graph,first,second,receiver=design()
        link,_=link_pair(graph,first,second,tracked_boundaries=True)
        graph.edit(receiver.id,parameters={'entities':[],'links':[link]})
        with TemporaryDirectory() as work:
            path,old=(Path(work)/name for name in ('Границы пересечения.fcad','Не v793.fcad'))
            save_snapshot(path,None,[],[],feature_graph=graph)
            restored=load_snapshot(path,include_feature_graph=True)[-1]
            self.assertEqual(restored.to_data(),graph.to_data())
            self.assertFalse(lost_projections(restored,receiver.id))
            with ZipFile(path) as src,ZipFile(old,'w') as dst:
                for name in src.namelist():
                    data=src.read(name)
                    if name=='manifest.json':
                        manifest=json.loads(data)
                        self.assertEqual(manifest['version'],TRACKED_TWO_SKETCH_SECTION_ARCHIVE)
                        manifest['version']=TRACKED_TWO_SKETCH_SECTION_ARCHIVE-1
                        data=json.dumps(manifest)
                    dst.writestr(name,data)
            with self.assertRaisesRegex(ValueError,'projection archive'):
                load_snapshot(old)
