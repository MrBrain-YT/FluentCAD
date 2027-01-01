"""Index dense viewport topology without constructing thousands of unused wrappers."""
from collections.abc import Mapping, Sequence
from operator import index

import build123d as cad
from OCP.BRep import BRep_Tool
from OCP.TopoDS import TopoDS
from OCP.TopTools import TopTools_IndexedMapOfShape


class IndexedElements(Sequence):
    def __init__(self, part, shapes):
        self.parent = part if part.topo_parent is None else part.topo_parent
        self.shapes = shapes
        self.items = {}

    def __len__(self):
        return len(self.shapes)

    def __getitem__(self, key):
        if isinstance(key, slice):
            return [self[i] for i in range(*key.indices(len(self)))]
        i = index(key)
        if i < 0:
            i += len(self)
            if i < 0:
                raise IndexError(key)
        if i not in self.items:
            element = cad.Compound.cast(self.shapes[i])
            element.topo_parent = self.parent
            self.items[i] = element
        return self.items[i]


class _EdgeIds(Mapping):
    def __init__(self, edges):
        self.edges = edges
        self.lookup = TopTools_IndexedMapOfShape()
        for edge in edges.shapes:
            self.lookup.Add(edge)

    def __len__(self):
        return len(self.edges)

    def __iter__(self):
        return iter(self.edges)

    def __getitem__(self, edge):
        if isinstance(edge, cad.Edge) and edge.wrapped is not None:
            pos = self.lookup.FindIndex(edge.wrapped)
            if pos:
                return pos - 1
        raise KeyError(edge)


def indexed_faces(part):
    return IndexedElements(part, part.entities('Face'))


def index_topology(part):
    # The CAD converter and the saved edge references both follow entities()
    # order. Shape.edges() omits the degenerate edges at surface poles.
    faces = indexed_faces(part)
    edges = IndexedElements(part, [e for e in part.entities('Edge')
                                   if not BRep_Tool.Degenerated_s(TopoDS.Edge_s(e))])
    return faces, edges, _EdgeIds(edges)
