"""Form a solid from one closed, verified native surface shell without gap repair."""

from collections import defaultdict, deque
from dataclasses import dataclass
from math import isclose, isfinite, prod

import build123d as cad
from OCP.BOPAlgo import BOPAlgo_ArgumentAnalyzer
from OCP.BRep import BRep_Tool
from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy, BRepBuilderAPI_MakeSolid, BRepBuilderAPI_Sewing
from OCP.BRepGProp import BRepGProp
from OCP.BRepLib import BRepLib
from OCP.GProp import GProp_GProps
from OCP.Standard import Standard_Failure
from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE, TopAbs_FORWARD, TopAbs_REVERSED, TopAbs_SHELL, TopAbs_VERTEX, TopAbs_WIRE
from OCP.TopExp import TopExp_Explorer
from OCP.TopLoc import TopLoc_Location
from OCP.TopoDS import TopoDS

from UI.model.surface_body import SewnSurfaceBody, SurfaceBody


MANIFOLD_STITCH_MODE = 'native_manifold'
MANIFOLD_STITCH_ARCHIVE_VERSION = 314
MIN_MANIFOLD_SOURCES = 2
MAX_MANIFOLD_SOURCES = 24
MAX_MANIFOLD_FACES = 48
_MAX_EDGE_USES = 384
_SEW_TOLERANCE = 1.e-7
_MAX_OUTPUT_TOLERANCE = 2.e-6
_BOUNDARY_ERROR = 'The surfaces must join as one closed manifold shell without gaps.'
_INPUT_ERROR = 'Choose valid native surface bodies with finite, complete boundaries.'


def _walk(shape, kind):
    explorer = TopExp_Explorer(shape, kind)
    while explorer.More():
        yield explorer.Current()
        explorer.Next()


def _bounded_tolerances(face):
    shapes = [(face, BRep_Tool.Tolerance_s)]
    shapes.extend((TopoDS.Edge_s(edge), BRep_Tool.Tolerance_s) for edge in _walk(face, TopAbs_EDGE))
    shapes.extend((TopoDS.Vertex_s(point), BRep_Tool.Tolerance_s) for point in _walk(face, TopAbs_VERTEX))
    return all(isfinite(tolerance := measure(shape)) and 0. <= tolerance <= _MAX_OUTPUT_TOLERANCE
               for shape, measure in shapes)


def manifold_source_faces(body):
    if isinstance(body, SurfaceBody):
        faces = (body.face,)
    elif isinstance(body, SewnSurfaceBody):
        faces = tuple(body.shell.faces())
    else:
        raise ValueError(_INPUT_ERROR)
    if not 1 <= len(faces) <= MAX_MANIFOLD_FACES:
        raise ValueError(_INPUT_ERROR)
    for face in faces:
        if (not face.is_valid or not isfinite(face.area) or face.area <= 1.e-10
                or not BRep_Tool.IsGeometric_s(face.wrapped) or not _bounded_tolerances(face.wrapped)):
            raise ValueError(_INPUT_ERROR)
        bounds = face.bounding_box()
        if not all(isfinite(value) for value in (*bounds.min, *bounds.max)):
            raise ValueError(_INPUT_ERROR)
    return faces


def _wire_cardinalities(face):
    # Use raw oriented uses, not ShapeList.edges(): a periodic seam may
    # occur twice in one wire with opposite orientations.
    records = []
    for wire in _walk(face, TopAbs_WIRE):
        edges = tuple(TopoDS.Edge_s(edge) for edge in _walk(wire, TopAbs_EDGE))
        records.append((len(edges), sum(BRep_Tool.Degenerated_s(edge) for edge in edges)))
    return tuple(sorted(records))


@dataclass(frozen=True)
class _CopiedFace:
    topology: object
    area: float
    loops: tuple


def _copy_sources(faces, sewing):
    copied = []
    for face in faces:
        builder = BRepBuilderAPI_Copy(face.wrapped, True, False)
        if not builder.IsDone():
            raise ValueError('Could not copy the exact source surface boundary.')
        native = TopoDS.Face_s(builder.Shape())
        copied.append(_CopiedFace(native, face.area, _wire_cardinalities(native)))
        sewing.Add(native)
    return copied


def _preserved_support(source, result):
    original_location, result_location = TopLoc_Location(), TopLoc_Location()
    original_surface = BRep_Tool.Surface_s(source.topology, original_location)
    result_surface = BRep_Tool.Surface_s(result.wrapped, result_location)
    # OCCT's copy isolated the inputs before sewing. The sewn face must
    # still refer to that very support at the same native location.
    return original_surface == result_surface and original_location.IsEqual(result_location)


def _verify_face_map(sewing, copied, output):
    if len(copied) != len(output):
        raise ValueError('Sewing changed the number of selected source faces.')
    used = set()
    correspondence = []
    for entry in copied:
        native = entry.topology
        remapped = [native]
        if sewing.IsModified(native):
            remapped.append(sewing.Modified(native))
        if sewing.IsModifiedSubShape(native):
            remapped.append(sewing.ModifiedSubShape(native))
        matches = [i for i, face in enumerate(output) if any(face.wrapped.IsSame(shape) for shape in remapped)]
        if len(matches) != 1 or matches[0] in used:
            raise ValueError('Sewing did not preserve a unique result for every selected source face.')
        index, = matches
        face = output[index]
        if (not _preserved_support(entry, face) or _wire_cardinalities(face.wrapped) != entry.loops
                or not isclose(face.area, entry.area, rel_tol=1.e-9, abs_tol=1.e-8)
                or not _bounded_tolerances(face.wrapped)):
            raise ValueError('Sewing changed an exact support, trim loop, or boundary tolerance.')
        used.add(index)
        correspondence.append(index)
    return tuple(correspondence)


def _verify_oriented_edges(faces):
    uses = defaultdict(list)
    for index, face in enumerate(faces):
        for occurrence in _walk(face.wrapped, TopAbs_EDGE):
            edge = TopoDS.Edge_s(occurrence)
            if not BRep_Tool.Degenerated_s(edge):
                uses[cad.Edge(edge)].append((index, edge))
    if not uses:
        raise ValueError(_BOUNDARY_ERROR)
    neighbors = [set() for _ in faces]
    for incidence in uses.values():
        if len(incidence) != 2:
            raise ValueError(_BOUNDARY_ERROR)
        (left, first), (right, second) = incidence
        if {first.Orientation(), second.Orientation()} != {TopAbs_FORWARD, TopAbs_REVERSED}:
            raise ValueError('A sewn edge is not oriented consistently across the shell.')
        if left == right:
            if not BRep_Tool.IsClosed_s(first, faces[left].wrapped):
                raise ValueError('A repeated edge is not a certified seam on its face.')
        else:
            neighbors[left].add(right)
            neighbors[right].add(left)
    reached, pending = {0}, deque([0])
    while pending:
        for index in neighbors[pending.popleft()] - reached:
            reached.add(index)
            pending.append(index)
    if len(reached) != len(faces):
        raise ValueError('The selected faces enclose more than one disconnected shell.')


def _verify_solid(solid):
    if not solid.is_valid or len(solid.shells()) != 1 or not solid.shells()[0].wrapped.Closed():
        raise ValueError(_BOUNDARY_ERROR)
    native = solid.wrapped
    analyzer = BOPAlgo_ArgumentAnalyzer()
    analyzer.SetShape1(native)
    analyzer.SelfInterMode = True
    analyzer.StopOnFirstFaulty = True
    analyzer.SetUseOBB(True)
    analyzer.SetRunParallel(False)
    analyzer.Perform()
    if analyzer.HasFaulty():
        raise ValueError('The closed shell self-intersects or has inconsistent native topology.')
    properties = GProp_GProps()
    BRepGProp.VolumeProperties_s(native, properties, True, False, False)
    volume = properties.Mass()
    envelope = prod(solid.bounding_box(optimal=True).size)
    if (not isfinite(envelope) or not isfinite(volume) or volume <= 1.e-9
            or volume > envelope * (1. + 1.e-9) + 1.e-9):
        raise ValueError('The closed shell did not enclose one valid positive volume.')


def stitch_native_manifold_solid(surfaces):
    """Sew 2–24 native surfaces/shells into one checked solid, or fail closed."""
    if not MIN_MANIFOLD_SOURCES <= len(surfaces) <= MAX_MANIFOLD_SOURCES:
        raise ValueError('Closed Manifold Stitch requires 2 to 24 distinct surface bodies.')
    try:
        faces = tuple(face for surface in surfaces for face in manifold_source_faces(surface))
        if (len(faces) > MAX_MANIFOLD_FACES or len(set(faces)) != len(faces)
                or sum(sum(count for count, _ in _wire_cardinalities(face.wrapped)) for face in faces) > _MAX_EDGE_USES):
            raise ValueError('Select distinct surfaces within the closed Stitch topology limits.')
        sewing = BRepBuilderAPI_Sewing(_SEW_TOLERANCE, True, True, False, False)
        sewing.SetLocalTolerancesMode(False)
        sewing.SetMinTolerance(_SEW_TOLERANCE)
        sewing.SetMaxTolerance(_SEW_TOLERANCE)
        copied = _copy_sources(faces, sewing)
        sewing.Perform()
        sewn = sewing.SewedShape()
        if (sewn.IsNull() or sewn.ShapeType() != TopAbs_SHELL or not sewn.Closed()
                or sewing.NbFreeEdges() or sewing.NbMultipleEdges() or sewing.NbDeletedFaces()):
            raise ValueError(_BOUNDARY_ERROR)
        shell = cad.Shell(TopoDS.Shell_s(sewn))
        if not shell.is_valid:
            raise ValueError(_BOUNDARY_ERROR)
        builder = BRepBuilderAPI_MakeSolid(shell.wrapped)
        if not builder.IsDone():
            raise ValueError('Could not form a solid from the verified closed shell.')
        native = builder.Solid()
        if not BRepLib.OrientClosedSolid_s(native):
            raise ValueError('Could not orient the closed shell outward.')
        solid = cad.Solid(native)
        output = tuple(solid.faces())
        _verify_face_map(sewing, copied, output)
        _verify_oriented_edges(output)
        _verify_solid(solid)
        return solid
    except Standard_Failure as error:
        raise ValueError('Could not verify the selected native shell.') from error
