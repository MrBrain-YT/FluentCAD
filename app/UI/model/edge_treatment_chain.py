"""Read the exact native fillet/chamfer contour without building any geometry."""
from OCP.BRepFilletAPI import BRepFilletAPI_MakeChamfer, BRepFilletAPI_MakeFillet


class EdgeTreatmentChains:
    """One cache per immutable input shape and command.

    Positional endpoint agreement alone can connect different solids, skip
    nearby seams, or continue through a sharp change in either support face.
    Ask the same kernel builder that will make the feature, then index its
    result back to the untouched source by TopoDS identity.
    """
    def __init__(self, shape, *, chamfer=False):
        self._builder_type = BRepFilletAPI_MakeChamfer if chamfer else BRepFilletAPI_MakeFillet
        self._edges = tuple(shape.edges()) if shape is not None else ()
        self._source = {}
        self._owners = {}
        self._cache = {}
        for index, edge in enumerate(self._edges):
            self._source.setdefault(hash(edge.wrapped), []).append(index)
        for solid in shape.solids() if shape is not None else ():
            for edge in solid.edges():
                index = self._find_index(edge.wrapped)
                if index is not None:
                    self._owners.setdefault(index, []).append(solid)

    def _find_index(self, native):
        matches = [i for i in self._source.get(hash(native), ()) if native.IsSame(self._edges[i].wrapped)]
        return matches[0] if len(matches) == 1 else None

    def chain(self, index):
        if type(index) is not int or not 0 <= index < len(self._edges):
            raise ValueError('The selected edge no longer exists.')
        if index in self._cache:
            return self._cache[index]
        solids = self._owners.get(index, ())
        if len(solids) != 1:
            raise ValueError('A tangent chain must belong to one unambiguous solid.')
        native = self._edges[index].wrapped
        try:
            builder = self._builder_type(solids[0].wrapped)
            builder.Add(native)
            contour = builder.Contour(native)
            if not contour:
                raise ValueError('The selected edge does not support this operation.')
            members = tuple(self._find_index(builder.Edge(contour, i))
                            for i in range(1, builder.NbEdges(contour) + 1))
        except RuntimeError as exc:
            raise ValueError('The selected edge has no usable tangent chain.') from exc
        if None in members or index not in members or any(len(self._owners.get(i, ())) != 1 for i in members):
            raise ValueError('The complete tangent chain could not be matched to the input.')
        result = tuple(sorted(set(members)))
        # Cache by seed, not all members: the OCC backend is the source of
        # truth even if an unusual contour is not symmetric from every edge.
        self._cache[index] = result
        return result
