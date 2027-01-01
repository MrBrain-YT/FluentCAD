"""Exact STEP body descriptions, isolated from the viewport's Python lock."""
import json
import sys

from OCP.BinTools import BinTools
from OCP.Bnd import Bnd_Box
from OCP.BRep import BRep_Tool
from OCP.BRepBndLib import BRepBndLib
from OCP.BRepGProp import BRepGProp
from OCP.GProp import GProp_GProps
from OCP.Geom import Geom_ToroidalSurface
from OCP.Precision import Precision
from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE, TopAbs_SOLID, TopAbs_VERTEX
from OCP.TopExp import TopExp, TopExp_Explorer
from OCP.TopLoc import TopLoc_Location
from OCP.TopTools import TopTools_IndexedMapOfShape
from OCP.TopoDS import TopoDS, TopoDS_Shape


def _entities(shape, kind):
    entities = TopTools_IndexedMapOfShape()
    TopExp.MapShapes_s(shape, kind, entities)
    return entities


def solid_bounds(shape):
    # build123d cleans the entire triangulation before AddOptimal. Request
    # geometry alone instead, leaving the stock's display available for reuse.
    box = Bnd_Box()
    if (TopExp_Explorer(shape, TopAbs_EDGE, TopAbs_FACE).More()
            or TopExp_Explorer(shape, TopAbs_VERTEX, TopAbs_EDGE).More()):
        BRepBndLib.AddOptimal_s(shape, box, False)
        return box

    # AddOptimal solves expensive extrema on trimmed toroidal fillets.
    # Defer them until the other faces establish the exact outer limits.
    fillets = []
    location = TopLoc_Location()
    faces = TopExp_Explorer(shape, TopAbs_FACE)
    while faces.More():
        face = TopoDS.Face_s(faces.Current())
        if isinstance(BRep_Tool.Surface_s(face, location), Geom_ToroidalSurface):
            fillets.append(face)
        else:
            BRepBndLib.AddOptimal_s(face, box, False)
        faces.Next()
    for face in fillets:
        outer = Bnd_Box()
        BRepBndLib.Add_s(face, outer, False)
        if not (box.IsVoid() or box.IsOpen() or outer.IsVoid() or outer.IsOpen()):
            limits, bounds = box.Get(), outer.Get()
            # Get() already includes the face tolerance. Ensure a clearance
            # of at least Confusion from the geometric envelope, counting
            # that gap only once. Never use the loose box as the frame.
            gap = max(0., Precision.Confusion_s() - outer.GetGap())
            if all(limits[i] + gap <= bounds[i] and bounds[i+3] <= limits[i+3] - gap for i in range(3)):
                continue
        BRepBndLib.AddOptimal_s(face, box, False)
    return box


def describe_solid(solid):
    # Same exact bounds and mass as build123d. Never clear a shared
    # triangulation just to compute a visibility reference.
    limits = solid_bounds(solid).Get()
    properties = GProp_GProps()
    BRepGProp.VolumeProperties_s(solid, properties)
    edges = _entities(solid, TopAbs_EDGE)
    poles = sum(BRep_Tool.Degenerated_s(TopoDS.Edge_s(edges.FindKey(i)))
                for i in range(1, edges.Extent() + 1))
    return dict(center=[(a + b) / 2 for a, b in zip(limits[:3], limits[3:])],
                size=[b - a for a, b in zip(limits[:3], limits[3:])],
                volume=properties.Mass(), faces=_entities(solid, TopAbs_FACE).Extent(),
                edges=edges.Extent() - poles)


def measure_step():
    # Only the private B-rep emitted by our STEP worker is used here.
    shape = TopoDS_Shape()
    if not BinTools.Read_s(shape, json.loads(sys.stdin.buffer.readline())) or shape.IsNull():
        return
    bodies = _entities(shape, TopAbs_SOLID)
    for i in range(1, bodies.Extent() + 1):
        record = describe_solid(bodies.FindKey(i))
        print(json.dumps(record, allow_nan=False), flush=True)
