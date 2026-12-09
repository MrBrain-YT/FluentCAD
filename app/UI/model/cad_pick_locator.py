"""Bounded acceleration for CPU cell picks on displayed CAD meshes."""
from collections import OrderedDict

from vtkmodules.vtkCommonDataModel import vtkPolyData, vtkStaticCellLocator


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
            locator.BuildLocator()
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
