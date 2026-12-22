"""Reviewed straight-path translation of nonconvex native tools.

For a bounded closed solid S and travel v, S+[0,v] equals S together
with the prisms swept from its forward-facing boundary faces. This holds
for nonconvex polyhedral stock as well as convex stock: for any translated
point outside S, tracing backwards towards its source crosses a forward
boundary first. The face prisms are exact; overlaps are removed by a native
non-destructive union, not by adding their individual volumes.

A separate axial mode recognizes a constant-section prism by reconstructing
it from a paired planar cap and verifying the source by native Boolean
difference. This permits curved planar sections and holes when the direction
is the proven extrusion axis. No sampled swept geometry is accepted.
"""
from dataclasses import dataclass
import math

import build123d as cad
from OCP.BOPAlgo import BOPAlgo_ArgumentAnalyzer
from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut, BRepAlgoAPI_Fuse
from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy
from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.Standard import Standard_Failure
from OCP.TopTools import TopTools_ListOfShape
from OCP.TopoDS import TopoDS


TRANSLATION_MODE = 'translation_mode'
TRANSLATION_MODES = ('polyhedral', 'axial_prism', 'transverse_round')
TRANSLATION_ARCHIVE = 331
_MAX_FACES = 48
_MAX_EDGES = 192
_MAX_TRAVEL = 1.e6
_TOL = 1.e-7
_POLY_ERROR = 'Reviewed polyhedral Solid Sweep needs one closed straight-edged planar solid.'
_PRISM_ERROR = 'Reviewed axial Solid Sweep needs a constant-section prism and travel along its extrusion axis.'
_ENVELOPE_ERROR = 'Could not verify the exact nonconvex translation envelope.'


def _copy_native(shape):
    maker = BRepBuilderAPI_Copy(shape.wrapped, True, False)
    if not maker.IsDone():
        raise ValueError(_ENVELOPE_ERROR)
    return maker.Shape()


def _native_boolean(first, others, builder_type):
    """Independent, bounded non-destructive native set operation."""
    if not others:
        raise ValueError(_ENVELOPE_ERROR)
    try:
        args, tools = TopTools_ListOfShape(), TopTools_ListOfShape()
        args.Append(_copy_native(first))
        for tool in others:
            tools.Append(_copy_native(tool))
        op = builder_type()
        op.SetNonDestructive(True)
        op.SetRunParallel(False)
        op.SetArguments(args)
        op.SetTools(tools)
        op.Build()
        if not op.IsDone() or op.Shape().IsNull():
            # A null common/difference is not a verified empty compound.
            raise ValueError(_ENVELOPE_ERROR)
        return cad.Compound(op.Shape())
    except Standard_Failure as error:
        raise ValueError(_ENVELOPE_ERROR) from error


def _volume(shape):
    volumes = [solid.volume for solid in shape.solids()]
    if any(not isfinite_positive(value) for value in volumes):
        raise ValueError(_ENVELOPE_ERROR)
    return math.fsum(volumes)


def isfinite_positive(value):
    return math.isfinite(value) and value > 0.


def _volume_tol(*shapes):
    size = max((_volume(shape) for shape in shapes), default=0.)
    return max(1.e-9, size*1.e-9, math.ulp(size)*128.)


def _closed_manifold(solid, error, *, planar=False):
    if (not isinstance(solid, cad.Solid) or not solid.is_valid or not isfinite_positive(solid.volume)
            or len(solid.shells()) != 1 or not solid.shells()[0].wrapped.Closed()
            or not (4 if planar else 3) <= len(solid.faces()) <= _MAX_FACES or len(solid.edges()) > _MAX_EDGES):
        raise ValueError(error)
    faces = tuple(solid.faces())
    if planar and any(face.geom_type != cad.GeomType.PLANE or not face.outer_wire().is_closed
                      or any(not wire.is_closed for wire in face.inner_wires())
                      or any(edge.geom_type != cad.GeomType.LINE or edge.length <= 1.e-6 for edge in face.edges())
                      for face in faces):
        raise ValueError(error)
    if any(sum(any(e.is_same(edge) for e in face.edges()) for face in faces) != 2 for edge in solid.edges()):
        # Periodic extruded curved sections may have a seam used twice by
        # one face. For them let the exact kernel validator handle seams.
        if planar:
            raise ValueError(error)
    try:
        analyzer = BOPAlgo_ArgumentAnalyzer()
        analyzer.SetShape1(solid.wrapped)
        analyzer.SelfInterMode = True
        analyzer.StopOnFirstFaulty = True
        analyzer.SetRunParallel(False)
        analyzer.Perform()
        if analyzer.HasFaulty() or not BRepCheck_Analyzer(solid.wrapped, True, False, True).IsValid():
            raise ValueError(error)
    except Standard_Failure as exc:
        raise ValueError(error) from exc


def _require_travel(travel):
    if not all(math.isfinite(x) for x in travel) or not 1.e-6 <= travel.length <= _MAX_TRAVEL:
        raise ValueError('Solid Sweep distance must be between 0.000001 and 1000000 mm.')


def _same_volume_set(a, b, error):
    """Certify equivalent native solids, not just comparable volume."""
    tol = _volume_tol(a, b)
    if abs(a.volume-b.volume) > tol:
        raise ValueError(error)
    if (_volume(_native_boolean(a, (b,), BRepAlgoAPI_Cut)) > tol
            or _volume(_native_boolean(b, (a,), BRepAlgoAPI_Cut)) > tol):
        raise ValueError(error)


def _contains(outer, inner, error):
    tolerance = _volume_tol(outer, inner)
    if _volume(_native_boolean(inner, (outer,), BRepAlgoAPI_Cut)) > tolerance:
        raise ValueError(error)


def _one_solid(shape, error):
    parts = shape.solids()
    if len(parts) != 1 or not parts[0].is_valid or not isfinite_positive(parts[0].volume):
        raise ValueError(error)
    return parts[0]


def independent_tool(body):
    if not isinstance(body,cad.Solid):
        raise ValueError(_ENVELOPE_ERROR)
    return cad.Solid(TopoDS.Solid_s(_copy_native(body)))


def polyhedral_translation(body, travel):
    _require_travel(travel)
    # Constructing new face/edge representations can update shared
    # native TShapes. Isolate the complete stock before inspecting it.
    body = independent_tool(body)
    _closed_manifold(body, _POLY_ERROR, planar=True)
    faces = tuple(body.faces())
    components = [body]
    bound = body.volume
    # Positive projection of each outward normal determines the front
    # boundary. Internal cavities contribute their forward-facing walls;
    # overlaps between distinct swept prisms are intentionally NOT summed
    # into the output volume, only into a conservative upper bound.
    for face in faces:
        advance = face.normal_at().normalized().dot(travel)
        if advance > 1.e-8:
            try:
                prism = cad.Solid.extrude(face, travel)
            except (ValueError, RuntimeError, Standard_Failure) as error:
                raise ValueError(_ENVELOPE_ERROR) from error
            expected = face.area*advance
            if (not prism.is_valid or not isfinite_positive(prism.volume)
                    or not math.isclose(prism.volume, expected, rel_tol=1.e-8, abs_tol=1.e-9)):
                raise ValueError(_ENVELOPE_ERROR)
            components.append(prism)
            bound += expected
    if len(components) < 2:
        raise ValueError(_ENVELOPE_ERROR)
    native = _one_solid(_native_boolean(components[0], components[1:], BRepAlgoAPI_Fuse), _ENVELOPE_ERROR)
    # Exact output may have coplanar split faces; clean only the derived
    # envelope, never the authored source. Output has its own topology.
    cleaned = native.clean()
    if isinstance(cleaned, cad.Solid):
        native = cleaned
    _closed_manifold(native, _ENVELOPE_ERROR, planar=True)
    tolerance = _volume_tol(native, body)
    if not body.volume+tolerance < native.volume <= bound+tolerance:
        raise ValueError(_ENVELOPE_ERROR)
    # Check every operand is contained, and independently subtract the
    # entire set of operands from the result. This rejects dropped lobes,
    # unintended closure, and unexpected added positive-volume material.
    for operand in (*components, body.translate(travel)):
        _contains(native, operand, _ENVELOPE_ERROR)
    residual = _native_boolean(native, tuple(components), BRepAlgoAPI_Cut)
    if _volume(residual) > tolerance:
        raise ValueError(_ENVELOPE_ERROR)
    return native


@dataclass(frozen=True)
class PrismProof:
    cap: cad.Face
    direction: cad.Vector
    height: float


def _axial_candidates(body, travel):
    direction = travel.normalized()
    faces = tuple(body.faces())
    lower, upper = [], []
    for face in faces:
        if face.geom_type != cad.GeomType.PLANE:
            continue
        cosine = face.normal_at().normalized().dot(direction)
        if cosine < -1.+1.e-9:
            lower.append(face)
        elif cosine > 1.-1.e-9:
            upper.append(face)
    for a in lower:
        anchor = a.center(cad.CenterOf.MASS)
        for b in upper:
            other = b.center(cad.CenterOf.MASS)
            difference = other-anchor
            h = difference.dot(direction)
            if (not 1.e-6 <= h <= _MAX_TRAVEL
                    or (difference-direction*h).length > _TOL
                    or not math.isclose(a.area, b.area, rel_tol=1.e-9, abs_tol=1.e-9)
                    or len(a.wires()) != len(b.wires())
                    or len(a.edges()) != len(b.edges())
                    or not math.isclose(body.volume, a.area*h, rel_tol=1.e-9, abs_tol=1.e-9)):
                continue
            yield PrismProof(a, direction, h)


def certify_axial_prism(body, travel):
    _require_travel(travel)
    _closed_manifold(body, _PRISM_ERROR)
    verified = []
    for proof in _axial_candidates(body, travel):
        try:
            rebuilt = cad.Solid.extrude(proof.cap, proof.direction*proof.height)
            if not rebuilt.is_valid:
                continue
            _same_volume_set(body, rebuilt, _PRISM_ERROR)
            verified.append(proof)
        except (ValueError, RuntimeError, Standard_Failure):
            continue
    if len(verified) != 1:
        raise ValueError(_PRISM_ERROR)
    return verified[0]


def axial_prism_translation(body, travel, *, perpendicular_origin=None):
    body = independent_tool(body)
    proof = certify_axial_prism(body, travel)
    cap = proof.cap
    distance = proof.height+travel.length
    if perpendicular_origin is not None:
        # The two cap planes of a constant-section prism are already
        # perpendicular to the axial path. Reconstruct the clipped portion
        # directly instead of approximating curved rims via a Boolean slab.
        shift = (perpendicular_origin-cap.center(cad.CenterOf.MASS)).dot(proof.direction)
        if not -_TOL <= shift <= proof.height+_TOL:
            raise ValueError('The chosen path start must touch the swept body. Try reversing the path.')
        cap = cap.translate(proof.direction*shift)
        distance = travel.length
    if distance > 2.*_MAX_TRAVEL:
        raise ValueError(_PRISM_ERROR)
    try:
        output = cad.Solid.extrude(cap, proof.direction*distance)
    except (ValueError, RuntimeError, Standard_Failure) as error:
        raise ValueError(_PRISM_ERROR) from error
    _closed_manifold(output, _ENVELOPE_ERROR)
    expected = proof.cap.area*distance
    if not math.isclose(output.volume, expected, rel_tol=1.e-9, abs_tol=1.e-9):
        raise ValueError(_ENVELOPE_ERROR)
    # Native end caps preserve every profile loop, including holes and
    # curved trims, and the stationary/moved source configurations are
    # contained. The proof of the union is the constant section identity.
    end_caps = [face for face in output.faces() if face.geom_type == cad.GeomType.PLANE
                and abs(face.normal_at().dot(proof.direction)) >= 1.-1.e-9]
    if (len(end_caps) != 2 or any(len(face.wires()) != len(proof.cap.wires())
                                or len(face.edges()) != len(proof.cap.edges())
                                or not math.isclose(face.area, proof.cap.area, rel_tol=1.e-9, abs_tol=1.e-9)
                                for face in end_caps)):
        raise ValueError(_ENVELOPE_ERROR)
    if perpendicular_origin is None:
        _contains(output, body, _ENVELOPE_ERROR)
        _contains(output, body.translate(travel), _ENVELOPE_ERROR)
    else:
        stations = sorted((face.center()-perpendicular_origin).dot(proof.direction) for face in end_caps)
        if not (abs(stations[0]) <= _TOL and abs(stations[1]-distance) <= _TOL):
            raise ValueError(_ENVELOPE_ERROR)
    return output


def reviewed_translation_envelope(body, travel, mode, *, perpendicular_origin=None):
    if mode == 'polyhedral':
        return polyhedral_translation(body, travel)
    if mode == 'axial_prism':
        return axial_prism_translation(body, travel, perpendicular_origin=perpendicular_origin)
    if mode == 'transverse_round':
        from UI.model.solid_sweep_round_prism import transverse_round_translation

        return transverse_round_translation(body, travel)
    raise ValueError('Choose a supported Solid Sweep translation mode.')
