"""Bounded acceleration for CPU cell picks on displayed CAD meshes."""
from collections import OrderedDict

from vtkmodules.vtkCommonDataModel import vtkPolyData, vtkStaticCellLocator


# Above this scale a full vtkCellPicker pass can cost an entire frame even
# on a miss. Prepare this index at mesh installation, before pointer input.
DENSE_CELLS = 100_000


def dense_mesh(actor):
    mapper = actor.GetMapper()
    mesh = mapper.GetInputDataObject(0, 0) if mapper is not None else None
    if isinstance(mesh, vtkPolyData) and mesh.GetNumberOfCells() >= DENSE_CELLS:
        return mesh
    return None


class CADPickLocators:
    def __init__(self, *, capacity=3, minimum_cells=4096):
        self.capacity = capacity
        self.minimum_cells = minimum_cells
        self._data = OrderedDict()

    def locator(self, mesh):
        if not isinstance(mesh, vtkPolyData) or mesh.GetNumberOfCells() < self.minimum_cells:
            return None
        address = mesh.GetAddressAsString('')
        stamp = mesh.GetMeshMTime()
        previous = self._data.pop(address, None)
        if previous is not None and previous[0] == stamp:
            record = previous
        else:
            locator = vtkStaticCellLocator()
            locator.SetDataSet(mesh)
            if mesh.GetNumberOfCells() >= DENSE_CELLS:
                # Fewer duplicate cell references on fine tessellations.
                locator.SetNumberOfCellsPerNode(96)
            locator.BuildLocator()
            # We check the mesh MTime at every bind. Changing only display
            # arrays must not make VTK rebuild a million-cell index in Pick.
            locator.UseExistingSearchStructureOn()
            # Hold the dataset: the address alone cannot identify a deleted object.
            record = stamp, mesh, locator
        self._data[address] = record
        while len(self._data) > self.capacity:
            self._data.popitem(last=False)
        return record[2]

    def bind(self, picker, meshes):
        """Clear old mesh locators and bind at most one per current dataset."""
        picker.RemoveAllLocators()
        seen = set()
        for mesh in meshes:
            if mesh is None:
                continue
            address = mesh.GetAddressAsString('')
            if address not in seen:
                seen.add(address)
                if locator := self.locator(mesh):
                    picker.AddLocator(locator)

    def clear(self):
        self._data.clear()

    def discard(self, mesh):
        """Release a superseded subset without evicting the full CAD index."""
        self._data.pop(mesh.GetAddressAsString(''), None)

    def pick(self, picker, pixel, renderer, actors):
        """Use the caller's picker, tolerance, actor transform and clipping.

        Bind only for this call. Navigation, hover and modeling keep separate
        picker results but share the same index on the actual displayed mesh.
        """
        meshes = [mesh for actor in actors if (mesh := dense_mesh(actor)) is not None]
        if not meshes:
            return picker.Pick(*pixel, 0., renderer)
        self.bind(picker, meshes)
        try:
            return picker.Pick(*pixel, 0., renderer)
        finally:
            picker.RemoveAllLocators()
