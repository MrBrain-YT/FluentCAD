"""Edge incidence checks for native solid edits."""
from OCP.BRep import BRep_Tool
from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE
from OCP.TopExp import TopExp
from OCP.TopTools import TopTools_IndexedDataMapOfShapeListOfShape
from OCP.TopoDS import TopoDS


def valid_assembly(shape, body_count):
    """Run the same geometrical checks in parallel from analyzer construction."""
    if body_count < 8:
        return shape.is_valid
    # Setting parallelism after construction misses OCCT's initial checks.
    return BRepCheck_Analyzer(shape.wrapped, True, True).IsValid()


def has_closed_edges(shape):
    """Require two uses per edge, allowing a collapsed edge at a surface pole."""
    uses = TopTools_IndexedDataMapOfShapeListOfShape()
    TopExp.MapShapesAndAncestors_s(shape.wrapped, TopAbs_EDGE, TopAbs_FACE, uses)
    if not uses.Extent():
        return False
    for i in range(1, uses.Extent() + 1):
        count = uses.FindFromIndex(i).Extent()
        if count == 2:
            continue
        # A spherical pole or cone apex can have a vertex and just one
        # incident face. Its native flag distinguishes it from a free edge.
        if count != 1 or not BRep_Tool.Degenerated_s(TopoDS.Edge_s(uses.FindKey(i))):
            return False
    return True
