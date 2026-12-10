"""Exact volume, centroid and central inertia of solid bodies (model units: mm)."""
from dataclasses import dataclass
from math import fsum, isfinite
import numpy as np
from OCP.BRepGProp import BRepGProp
from OCP.GProp import GProp_GProps
from OCP.Standard import Standard_Failure


@dataclass(frozen=True)
class SolidIntegrals:
    volume_mm3: float
    center_mm: tuple[float, float, float]
    inertia_mm5: tuple[tuple[float, ...], ...]


@dataclass(frozen=True)
class MassInput:
    geometry: SolidIntegrals
    density_kg_m3: float | None = None

    def __post_init__(self):
        if self.density_kg_m3 is not None:
            validated_density(self.density_kg_m3)


@dataclass(frozen=True)
class MassResult:
    volume_mm3: float
    center_mm: tuple[float, float, float]
    mass_kg: float | None
    inertia: tuple[tuple[float, ...], ...]
    inertia_units: str


def validated_density(value):
    if type(value) not in (int, float) or not 1e-12 <= value <= 1e12:
        raise ValueError('Enter a positive finite density in kg/m³.')
    return float(value)


def solid_integrals(solid):
    """Integrate the BREP once; never infer mass from a bounding box or mesh."""
    if solid is None or getattr(solid, 'wrapped', None) is None or solid.wrapped.IsNull():
        raise ValueError('Select a closed solid body.')
    if len(parts := solid.solids()) != 1 or not parts[0].is_same(solid):
        raise ValueError('Select a closed solid body.')
    properties = GProp_GProps()
    try:
        BRepGProp.VolumeProperties_s(solid.wrapped, properties, True, False, False)
        volume = properties.Mass()
        point = properties.CentreOfMass()
        matrix = properties.MatrixOfInertia()
        center = (point.X(), point.Y(), point.Z())
        tensor = tuple(tuple(matrix.Value(r, c) for c in (1, 2, 3)) for r in (1, 2, 3))
    except Standard_Failure as error:
        raise ValueError('Could not integrate the selected solid.') from error
    if (not isfinite(volume) or volume <= 0 or not all(map(isfinite, center))
            or not all(isfinite(x) for row in tensor for x in row)):
        raise ValueError('The selected body has no valid solid volume.')
    return SolidIntegrals(volume, center, tensor)


def combined_mass(inputs):
    """Combine exact body properties, shifting each tensor to the common center."""
    inputs = tuple(inputs)
    if not inputs:
        raise ValueError('Select at least one solid body.')
    known = tuple(entry.density_kg_m3 is not None for entry in inputs)
    if any(known) and not all(known):
        raise ValueError('Enter a density for every selected body, or leave all unspecified.')
    physical = all(known)
    scale = [entry.density_kg_m3 * 1e-9 if physical else 1. for entry in inputs]
    volumes = [entry.geometry.volume_mm3 for entry in inputs]
    weights = [volume * factor for volume, factor in zip(volumes, scale)]
    total = fsum(weights)
    if not isfinite(total) or total <= 0:
        raise ValueError('The selection has no valid solid volume.')
    anchor = np.asarray(inputs[0].geometry.center_mm)
    relative = [np.asarray(entry.geometry.center_mm) - anchor for entry in inputs]
    offset = np.array([fsum(delta[i] * (weight / total) for delta, weight in zip(relative, weights))
                       for i in range(3)])
    identity = np.eye(3)
    tensors = []
    for entry, factor, weight, delta in zip(inputs, scale, weights, relative):
        delta = delta - offset
        tensors.append(np.asarray(entry.geometry.inertia_mm5) * factor
                       + weight * (np.dot(delta, delta) * identity - np.outer(delta, delta)))
    tensor = tuple(tuple(fsum(matrix[i, j] for matrix in tensors) for j in range(3)) for i in range(3))
    center = tuple(float(value) for value in (anchor + offset))
    if not all(map(isfinite, center)) or not all(isfinite(x) for row in tensor for x in row):
        raise ValueError('The selection has out-of-range mass properties.')
    return MassResult(fsum(volumes), center, total if physical else None,
                      tensor, 'kg·mm²' if physical else 'mm⁵')
