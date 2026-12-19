"""Non-destructive exact partitions of planar and curved faces by closed solids."""
from dataclasses import replace
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import build123d as cad
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
from OCP.gp import gp_Ax3, gp_Cylinder, gp_Dir, gp_Pnt

from test_planar_patch_surface import _brep
from test_sheet_base_flange import archive_version
from test_trim_surface import model
from UI.model.feature_graph import Feature, feature_dependencies
from UI.model.legacy_conversion import encode_body
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.solid_surface_trim import trim_surface_with_solid
from UI.model.surface_body import SOLID_TRIM_SURFACE_KIND, SurfaceBody


def arguments(tool_id, body_id, operation):
    return {'tool': {'feature_id': tool_id, 'body_id': body_id}, 'operation': operation}


class SolidSurfaceTrimTest(unittest.TestCase):
    def test_curved_cylindrical_sector_is_partitioned_into_exact_complementary_faces(self):
        cylinder = gp_Cylinder(gp_Ax3(gp_Pnt(), gp_Dir(0., 0., 1.), gp_Dir(1., 0., 0.)), 4.)
        raw = cad.Face(BRepBuilderAPI_MakeFace(cylinder, .2, 1.3, 0., 5.).Face())
        tool = cad.Solid.make_box(15., 10., 9.).translate((-5., 2., -2.))
        for face in (raw, -raw):
            source = SurfaceBody(face)
            evidence = (_brep(face), _brep(tool))
            kept, removed = (trim_surface_with_solid(source, tool, ('body',), arguments('tool', 'body', mode)).face
                             for mode in ('keep', 'remove'))
            self.assertAlmostEqual(kept.area, 20. * (1.3 - math.pi / 6.), places=6)
            self.assertAlmostEqual(removed.area, 20. * (math.pi / 6. - .2), places=6)
            for region in (kept, removed):
                self.assertEqual(region.geom_type, cad.GeomType.CYLINDER)
                self.assertEqual(region.wrapped.Orientation(), face.wrapped.Orientation())
            self.assertEqual(evidence, (_brep(face), _brep(tool)))
        with self.assertRaisesRegex(ValueError, 'complementary'):
            trim_surface_with_solid(source, tool.translate((0., 0., 20.)), ('body',),
                                    arguments('tool', 'body', 'keep'))

    def test_graph_keeps_both_inputs_and_suppression_and_archive_are_dependency_aware(self):
        graph, surface, *_ = model()
        cutter = cad.Solid.make_cylinder(.5, 6.).translate((3., 0., 0.))
        tool = Feature.create('Trim solid', 'frozen_body', {'brep': encode_body(cutter)})
        prefix = graph.inserting(len(graph.features), [tool])
        body, = prefix.body_names[tool.id]
        trim = Feature.create('Remove', SOLID_TRIM_SURFACE_KIND, arguments(tool.id, body, 'remove'), surface.id)
        draft = prefix.inserting(len(prefix.features), [trim])
        self.assertEqual(feature_dependencies(trim), {tool.id, surface.id})
        self.assertIs(draft.latest_solid, prefix.latest_solid)
        self.assertIs(draft.results[surface.id], prefix.results[surface.id])
        face = draft.results[trim.id].face
        self.assertEqual(len(face.inner_wires()), 2)
        self.assertAlmostEqual(face.area, 23.75 * math.pi)
        without_tool = draft.replacing(replace(tool, suppressed=True))
        self.assertNotIn(trim.id, without_tool.results)
        self.assertIn('suppressed', without_tool.blocked[trim.id])
        with TemporaryDirectory() as loc:
            path = Path(loc, 'trim-solid.fcad')
            save_snapshot(path, draft.latest_solid, [], [], feature_graph=draft)
            self.assertEqual(archive_version(path), 212)
            reopened = load_snapshot(path, include_feature_graph=True)[-1]
        self.assertEqual(reopened.to_data(), draft.to_data())
        self.assertAlmostEqual(reopened.results[trim.id].face.area, face.area)
        keep = reopened.replacing(replace(trim, parameters=arguments(tool.id, body, 'keep')))
        self.assertAlmostEqual(keep.results[trim.id].face.area, .25 * math.pi)

    def test_surface_and_assembly_versions_compose_with_undo_and_redo(self):
        import json
        from zipfile import ZipFile
        from test_component_contact import assembly, with_policy
        from UI.model.extract_solid_face import solid_face_extraction_reference
        from UI.model.surface_body import EXTRACT_SOLID_FACE_KIND

        base, _ = assembly()
        policy, _ = with_policy(base, 'all', ())
        stock_id = policy.latest_solid_id
        reference = solid_face_extraction_reference(policy, 0)
        extraction = Feature.create('Surface copy', EXTRACT_SOLID_FACE_KIND, {'face': reference}, stock_id)
        mixed = policy.inserting(len(policy.features), [extraction])
        scratch = base.inserting(len(base.features), [extraction])
        self.assertIs(mixed.latest_solid, policy.latest_solid)
        with TemporaryDirectory() as loc:
            path = Path(loc, 'mixed.fcad')
            forged = Path(loc, 'older.fcad')
            for location in ('live', 'undo', 'redo'):
                with self.subTest(location=location):
                    active = mixed if location == 'live' else scratch
                    history = {key: [mixed.to_data()] if key == location else [] for key in ('undo', 'redo')}
                    save_snapshot(path, active.latest_solid, [], [], feature_graph=active, graph_history=history)
                    self.assertEqual(archive_version(path), 215)
                    load_snapshot(path, include_feature_graph=True, include_graph_history=True)
                    with ZipFile(path) as source, ZipFile(forged, 'w') as destination:
                        for name in source.namelist():
                            contents = source.read(name)
                            if name == 'manifest.json':
                                manifest = json.loads(contents)
                                manifest['version'] = 209
                                contents = json.dumps(manifest)
                            destination.writestr(name, contents)
                    with self.assertRaisesRegex(ValueError, 'extended assembly'):
                        load_snapshot(forged)
