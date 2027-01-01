"""Use OCCT's Delabella backend on regular fillets and planar profiles.

OCCT still samples the surface and its edges. On a regular grid the two
Delaunay algorithms may choose different diagonals and node ordering, so
the display must always read the triangulations attached to this shape.
"""
from math import pi

from OCP import BRepMesh
from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Curve, BRepAdaptor_Curve2d
from OCP.BRepTools import BRepTools
from OCP.Geom import Geom_Plane, Geom_ToroidalSurface
from OCP.GeomAbs import GeomAbs_Circle, GeomAbs_Line, GeomAbs_Plane, GeomAbs_Torus
from OCP.IMeshData import IMeshData_Reused
from OCP.IMeshTools import IMeshTools_Context
from OCP.Message import Message_ProgressRange
from OCP.Precision import Precision
from OCP.Standard import Standard_Failure
from OCP.TopAbs import TopAbs_COMPOUND, TopAbs_FORWARD, TopAbs_REVERSED
from OCP.TopLoc import TopLoc_Location
from OCP.TopoDS import TopoDS


_PLANAR_LIMIT = 2048
_SEGMENTED_WIRE_LIMIT = 4096


def _regular_fillet(item):
    """One rectangular UV patch, with at most one side split in two."""
    surface = item.GetSurface()
    if surface.GetType() != GeomAbs_Torus or item.WiresNb() != 1:
        return False
    face = item.GetFace()
    wire = item.GetWire(0)
    if face.NbChildren() != 1 or wire.EdgesNb() not in (4, 5):
        return False
    torus = surface.Torus()
    _, _, v0, v1 = BRepTools.UVBounds_s(face)
    if torus.MinorRadius() >= torus.MajorRadius() or v1 - v0 > pi / 2 + Precision.PConfusion_s():
        return False
    # Oblique cuts, spline trims and holes can change the interior sampling
    # with a different triangulator. Leave them to the default algorithm.
    for index in range(wire.EdgesNb()):
        if wire.GetEdgeOrientation(index) not in (TopAbs_FORWARD, TopAbs_REVERSED):
            return False
        boundary = wire.GetEdge(index)
        if not boundary.GetSameParam() or not boundary.GetSameRange():
            return False
        edge = boundary.GetEdge()
        if edge.NbChildren() != 2 or BRep_Tool.Degenerated_s(edge):
            return False
        curve = BRepAdaptor_Curve2d(edge, face)
        if curve.GetType() != GeomAbs_Line:
            return False
        direction = curve.Line().Direction()
        if min(abs(direction.X()), abs(direction.Y())) > Precision.Angular_s():
            return False
    return True


def _planar_counts(item):
    """Expected mesh size for a plane bounded by sampled lines and arcs."""
    wires = item.WiresNb()
    # Many simultaneous circular constraints can stall Delabella. Keep
    # complex profiles and faces with internal vertices on the default path.
    if not 1 <= wires <= 8 or item.GetFace().NbChildren() != wires:
        return None
    nodes = segmented_nodes = 0
    for i in range(wires):
        wire = item.GetWire(i)
        wire_nodes = 0
        arcs = []
        for j in range(wire.EdgesNb()):
            edge = wire.GetEdge(j)
            if (wire.GetEdgeOrientation(j) not in (TopAbs_FORWARD, TopAbs_REVERSED)
                    or not edge.GetSameRange() or not edge.GetSameParam() or edge.GetDegenerated()):
                return None
            shape = edge.GetEdge()
            if shape.NbChildren() != 2:
                return None
            kind = BRepAdaptor_Curve(shape).GetType()
            if kind not in (GeomAbs_Line, GeomAbs_Circle):
                return None
            # Each interval contributes one node on a closed wire.
            samples = edge.GetCurve().ParametersNb() - 1
            wire_nodes += samples
            arcs.append(samples if kind == GeomAbs_Circle else 0)
        nodes += wire_nodes
        # A long profile of short, isolated rounds is inexpensive for
        # Delabella. Keep the old budget for every other wire combined.
        # In particular, consecutive arcs (including across the closing
        # vertex) can both stall and lose triangles after a B-rep round trip.
        if wire_nodes > _PLANAR_LIMIT:
            if segmented_nodes or wire_nodes > _SEGMENTED_WIRE_LIMIT:
                return None
            # At the display angle of .05 a semicircle has 126 intervals.
            if not 0 < max(arcs) <= 128 or any(arc and arcs[j - 1] for j, arc in enumerate(arcs)):
                return None
            segmented_nodes = wire_nodes
    if nodes < 128 or nodes - segmented_nodes > _PLANAR_LIMIT:
        return None
    # A triangulated polygon without interior nodes has n - 2 triangles
    # plus two per hole. Reject any dropped samples or incomplete fill.
    return nodes, nodes - 2 + 2 * (wires - 1)


def _run_faces(context, factory, skip):
    # The OCCT face dispatcher skips Reused items. Partition this one
    # discrete model only during face triangulation, restoring the flags
    # before OCCT attaches edge polygons and measures actual deflections.
    model = context.GetModel()
    context.SetFaceDiscret(BRepMesh.BRepMesh_FaceDiscret(factory()))
    for index in skip:
        model.GetFace(index).SetStatus(IMeshData_Reused)
    try:
        return context.DiscretizeFaces(Message_ProgressRange())
    finally:
        for index in skip:
            model.GetFace(index).UnsetStatus(IMeshData_Reused)


def _discretize(context, regular, other):
    if not _run_faces(context, BRepMesh.BRepMesh_DelabellaMeshAlgoFactory, other):
        return False
    # A missing triangle need not set OCCT's failure flag. Let the upcoming
    # standard pass replace just that face while all edge samples are still
    # available. The final checks apply to replacements as well.
    model = context.GetModel()
    keep = []
    for index, size in regular.items():
        if size is not None:
            face = model.GetFace(index).GetFace()
            poly = BRep_Tool.Triangulation_s(face, TopLoc_Location())
            if poly is None or (poly.NbNodes(), poly.NbTriangles()) != size:
                continue
        keep.append(index)
    return (_run_faces(context, BRepMesh.BRepMesh_MeshAlgoFactory, keep)
            and context.PostProcessModel())


def _mesh(context):
    if not context.BuildModel():
        return False
    model = context.GetModel()
    if not (context.DiscretizeEdges() and context.HealModel() and context.PreProcessModel()):
        return False
    # IMeshData faces depend on the model's allocator. Retain only indices.
    regular, other = {}, []
    for index in range(model.FacesNb()):
        item = model.GetFace(index)
        if item.GetStatusMask():
            return False
        if item.GetSurface().GetType() == GeomAbs_Plane and (size := _planar_counts(item)):
            regular[index] = size
        elif _regular_fillet(item):
            regular[index] = None
        else:
            other.append(index)
    if not regular:
        return False
    limits = {i: model.GetFace(i).GetDeflection() for i in regular}
    if not _discretize(context, regular, other):
        return False
    max_deflection = 0.
    for index in range(model.FacesNb()):
        if model.GetFace(index).GetStatusMask():
            return False
        face = model.GetFace(index).GetFace()
        poly = BRep_Tool.Triangulation_s(face, TopLoc_Location())
        if poly is None or not poly.NbTriangles() or not poly.HasUVNodes():
            return False
        if index in limits and not 0 <= poly.Deflection() <= limits[index]:
            return False
        if (size := regular.get(index)) and (poly.NbNodes(), poly.NbTriangles()) != size:
            return False
        max_deflection = max(max_deflection, poly.Deflection())
    # The input tolerance is relative. Check that OCCT has also linked
    # the edge polygons, using the actual maximum absolute deflection.
    return BRepTools.Triangulation_s(context.GetShape(), max_deflection + Precision.Confusion_s(), True)


def mesh_assembly(shape, faces, tol, ang):
    """Try a first full mesh. Leave pre-existing meshes to build123d."""
    if shape.ShapeType() != TopAbs_COMPOUND:
        return False
    location = TopLoc_Location()
    candidate = False
    for entity in faces:
        face = TopoDS.Face_s(entity)
        if not BRep_Tool.Triangulations_s(face, location).IsEmpty():
            return False
        if not candidate:
            surface = BRep_Tool.Surface_s(face, location)
            candidate = (isinstance(surface, Geom_ToroidalSurface)
                         or (isinstance(surface, Geom_Plane) and 2 <= face.NbChildren() <= 8))
    if not candidate:
        return False
    context = IMeshTools_Context()
    context.SetShape(shape)
    context.SetModelBuilder(BRepMesh.BRepMesh_ModelBuilder())
    context.SetEdgeDiscret(BRepMesh.BRepMesh_EdgeDiscret())
    context.SetModelHealer(BRepMesh.BRepMesh_ModelHealer())
    context.SetPreProcessor(BRepMesh.BRepMesh_ModelPreProcessor())
    context.SetPostProcessor(BRepMesh.BRepMesh_ModelPostProcessor())
    # Match BRepMesh_IncrementalMesh(shape, tol, True, ang, True),
    # including the interior and minimum sizes it normally initializes.
    params = context.ChangeParameters()
    params.Deflection = params.DeflectionInterior = tol
    params.Angle, params.AngleInterior = ang, 2 * ang
    params.MinSize = params.RelMinSize_s() * tol
    params.Relative = params.InParallel = True
    try:
        if _mesh(context):
            return True
    except (Standard_Failure, RuntimeError, ValueError):
        pass
    finally:
        context.Clean()
    # Never let an interrupted pass masquerade as a complete display mesh.
    if any(BRep_Tool.Triangulation_s(TopoDS.Face_s(f), location) is not None for f in faces):
        BRepTools.Clean_s(shape)
    return False
