"""OCCT solids to desktop ASM, with independent cadmpeg and STEP readback."""

from collections import Counter
import json
import os
from pathlib import Path
from struct import unpack, unpack_from
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

import build123d as cad
from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepBuilderAPI import BRepBuilderAPI_NurbsConvert
from OCP.GeomAbs import GeomAbs_Cylinder
from OCP.TopAbs import TopAbs_FACE
from OCP.TopExp import TopExp
from OCP.TopTools import TopTools_IndexedMapOfShape
from OCP.TopoDS import TopoDS

from UI.model.f3d_asm import UnsupportedGeometry, _REF, _name, _number
from UI.model.f3d_kernel import encode, records
from UI.model.fusion_f3d import _check_bodies, _convert, _executable


def _arch():
    curve = cad.Edge.make_bezier((0, 0), (2, 5), (5, 5), (8, 0), weights=[1., .72, .82, 1.])
    profile = cad.Face(cad.Wire([curve, cad.Edge.make_line((8, 0), (0, 0))]))
    return cad.Solid.extrude(profile, (1, 2, -3))


def _interpolated():
    spline = cad.Edge.make_spline([(0, 0), (2, -3), (5, -1), (7, -4), (11, 0)])
    profile = cad.Face(cad.Wire([spline, cad.Edge.make_line((11, 0), (0, 0))]))
    return cad.Solid.extrude(profile, (0, 0, 9)), spline


def _counts(solids):
    return tuple(sum(len(getattr(body, kind)()) for body in solids)
                 for kind in ('faces', 'edges', 'vertices'))


class SnapshotTest(unittest.TestCase):
    def test_occurrences_have_disjoint_graphs_and_stable_slots(self):
        body = cad.Solid.make_box(2, 3, 5)
        other = body.moved(cad.Location((20, 0, 0)))
        data = encode([body, body, other])
        self.assertEqual(data, encode(s.wrapped for s in (body, body, other)))
        self.assertEqual(data[:15], b'ASM BinaryFile4')
        self.assertEqual(unpack_from('<4I', data, 15), (23100, 0, 4, 2))
        self.assertTrue(data.endswith(_name('End-of-ASM-data')))
        self.assertNotIn(b'delta_state', data)
        model = records([body, body, other])
        self.assertEqual([row[0] for row in model[:4]], ['asmheader', 'body', 'body', 'body'])
        seen = {0}
        for root in (1, 2, 3):
            ids = set()
            stack = [root]
            while stack:
                obj = stack.pop()
                if obj in ids:
                    continue
                self.assertNotIn(obj, seen)
                self.assertGreater(obj, 0)
                ids.add(obj)
                name, fields = model[obj]
                self.assertEqual(_number(fields[0]), -1)
                stack.extend(_number(f) for f in fields if f[0] == _REF and _number(f) != -1)
            seen.update(ids)
            counts = Counter(model[i][0] for i in ids)
            self.assertEqual((counts['face'], counts['edge'], counts['vertex']), (6, 12, 8))
            xs = [unpack('<3d', model[i][1][3][1])[0] for i in ids if model[i][0] == 'point']
            self.assertAlmostEqual(min(xs), 2. if root == 3 else 0.)
            self.assertAlmostEqual(max(xs) - min(xs), .2)
        self.assertEqual(seen, set(range(len(model))))

    def test_face_order_and_periodic_seam_uses(self):
        body = cad.Solid.make_cylinder(4, 10)
        index = TopTools_IndexedMapOfShape()
        TopExp.MapShapes_s(body.wrapped, TopAbs_FACE, index)
        model = records([body])
        supports = [model[_number(fields[7])][0] for name, fields in model if name == 'face']
        expected = []
        for i in range(1, index.Extent() + 1):
            adaptor = BRepAdaptor_Surface(TopoDS.Face_s(index.FindKey(i)))
            expected.append('cone-surface' if adaptor.GetType() == GeomAbs_Cylinder else 'plane-surface')
        self.assertEqual(supports, expected)
        seams = 0
        for i, (name, fields) in enumerate(model):
            if name != 'coedge':
                continue
            partner = model[_number(fields[5])][1]
            self.assertEqual(_number(partner[5]), i)
            self.assertEqual(partner[6], fields[6])
            self.assertNotEqual(partner[7], fields[7])
            self.assertEqual(_number(model[_number(fields[3])][1][4]), i)
            self.assertEqual(_number(model[_number(fields[4])][1][3]), i)
            seams += partner[8] == fields[8]
        self.assertEqual(seams, 2)

    def test_trims_of_the_same_bspline_keep_the_original_basis(self):
        stock, spline = _interpolated()
        slot = cad.Solid.make_box(2, 8, 11).moved(cad.Location((4, -5, -1)))
        parts = stock.cut(slot).solids()
        self.assertGreater(len(parts), 1)
        basis = BRep_Tool.Curve_s(spline.wrapped, 0., 0.)
        before = (basis.FirstParameter(), basis.LastParameter(), basis.NbPoles())
        data = encode(parts)
        self.assertEqual((basis.FirstParameter(), basis.LastParameter(), basis.NbPoles()), before)
        self.assertEqual(encode(parts), data)
        self.assertTrue(all(b.is_valid for b in parts))

    def test_refuses_empty_or_partial_solids(self):
        for shapes in ([], [cad.Solid.make_box(1, 1, 1), cad.Face.make_rect(2, 3)]):
            with self.assertRaises(UnsupportedGeometry):
                encode(shapes)


@unittest.skipUnless(_executable().is_file(), 'prepare the bundled cadmpeg codec')
class KernelRoundTripTest(unittest.TestCase):
    def roundtrip(self, *solids):
        data = encode(solids)
        self.assertEqual(data, encode(solids))
        with TemporaryDirectory() as folder:
            root = Path(folder)
            (root / 'snapshot.smb').write_bytes(data)
            _convert(root, 'snapshot.smb', 'decoded.cadir', False)
            model = json.loads((root / 'decoded.cadir').read_text(encoding='utf-8'))['geometry']
            self.assertEqual(len(model['bodies']), len(solids))
            self.assertEqual(len(model['surfaces']), len(model['faces']))
            self.assertEqual(len(model['faces']), _counts(solids)[0])
            self.assertEqual({f['surface'] for f in model['faces']}, {s['id'] for s in model['surfaces']})
            _convert(root, 'snapshot.smb', 'output.step', False)
            restored = cad.import_step(root / 'output.step').solids()
            self.assertEqual(_counts(solids), _counts(restored))
            _check_bodies(solids, restored, False)
            return model

    @unittest.skipUnless(os.environ.get('FLUENTCAD_KERNEL_INPUT'), 'set FLUENTCAD_KERNEL_INPUT to a local FCAD')
    def test_every_evaluated_state_in_external_document(self):
        from UI.model.f3d_steps import design_steps
        from UI.model.feature_graph import FeatureGraph

        with ZipFile(os.environ['FLUENTCAD_KERNEL_INPUT']) as archive:
            data = json.loads(archive.read('manifest.json'))['feature_graph']
        graph = FeatureGraph.from_data(data)
        states = [(i, s) for i, s in enumerate(design_steps(graph), 1) if s.solids]
        self.assertTrue(states)
        for i, step in states:
            with self.subTest(stage=i, operation=step.kind):
                self.roundtrip(*step.solids)

    def test_trimmed_rational_extrusion_and_uv_curves(self):
        arch = _arch()
        box = cad.Solid.make_box(5, 5, 4).moved(cad.Location((3, 0, -1)))
        cut, = arch.cut(box).solids()
        placed = cut.moved(cad.Location((20, -8, 5), (24, 17, 96)))
        model = self.roundtrip(placed)
        surfaces = [s['geometry']['value'] for s in model['surfaces']]
        spline, = [s for s in surfaces if s['kind'] == 'nurbs']
        self.assertEqual(spline['poles']['kind'], 'rational')
        self.assertTrue(model['pcurves'])
        self.assertTrue(any(c['geometry']['value']['kind'] == 'nurbs' for c in model['curves']))

    def test_oblique_elliptical_cylinder_and_another_body(self):
        oval = cad.Solid.extrude(cad.Face(cad.Wire.make_ellipse(7, 3)), (2, 3, 9))
        cone = cad.Solid.make_cone(0, 5, 7).moved(cad.Location((30, 0, 0)))
        model = self.roundtrip(oval, cone)
        self.assertEqual(sum(c['geometry']['value']['kind'] == 'ellipse' for c in model['curves']), 2)

    def test_interpolated_spline_preserves_the_directrix(self):
        body, _ = _interpolated()
        model = self.roundtrip(body)
        construction, = model['procedural_surfaces']
        self.assertEqual(construction['definition']['kind'], 'extrusion')
        directrix = construction['definition']['directrix']
        profile, = [c for c in model['curves'] if c['id'] == directrix]
        self.assertEqual(profile['geometry']['value']['kind'], 'nurbs')

    def test_partial_spline_edges_on_disconnected_parts(self):
        body, _ = _interpolated()
        slot = cad.Solid.make_box(4, 8, 11).moved(cad.Location((6, -5, -1)))
        parts = body.cut(slot).solids()
        self.assertGreater(len(parts), 1)
        self.roundtrip(*parts)

    def test_cavity_poles_and_rounded_edges(self):
        box = cad.Solid.make_box(13, 17, 11)
        ball = cad.Solid.make_sphere(2).moved(cad.Location((6, 7, 5)))
        hollow, = box.fillet(.75, box.edges()).cut(ball).solids()
        torus = cad.Solid.make_torus(5, 2).moved(cad.Location((-10, 4, 2), (24, 17, 96)))
        model = self.roundtrip(hollow, torus)
        self.assertEqual(len(model['shells']), 3)

    def test_spline_carriers_on_all_faces(self):
        source = cad.Solid.make_box(4, 9, 3)
        converted = cad.Solid.cast(BRepBuilderAPI_NurbsConvert(source.wrapped).Shape())
        model = self.roundtrip(converted)
        self.assertEqual(len(model['procedural_surfaces']), 6)
        self.assertEqual(len(model['procedural_curves']), 12)
        self.assertEqual(len(model['pcurves']), 24)

    def test_loft_with_periodic_boundary(self):
        profiles = [
            cad.Wire.make_circle(3),
            cad.Wire.make_ellipse(5, 2).moved(cad.Location((0, 2, 5))),
            cad.Wire.make_circle(1).moved(cad.Location((0, 1, 7))),
        ]
        model = self.roundtrip(cad.Solid.make_loft(profiles))
        self.assertTrue(model['procedural_surfaces'])


if __name__ == '__main__':
    unittest.main()
