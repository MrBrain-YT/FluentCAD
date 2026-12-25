"""Read-only BREP volume, centroid and central inertia (model units: mm)."""
from dataclasses import dataclass
from math import fsum, isfinite

import build123d as cad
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



_SPLINE_GEOMETRY = (cad.GeomType.BEZIER, cad.GeomType.BSPLINE)
_INTEGRATION_TARGET = 1.e-10
_MAX_REPORTED_ERROR = 1.e-8


def _needs_span_integration(solid):
    # A trimmed planar cap can depend on a rational spline edge even
    # when its support is an analytic plane. Inspect both kinds.
    return (any(face.geom_type in _SPLINE_GEOMETRY for face in solid.faces())
            or any(edge.geom_type in _SPLINE_GEOMETRY for edge in solid.edges()))


def _reporting_integral(solid, *, moments):
    if solid is None or getattr(solid, 'wrapped', None) is None or solid.wrapped.IsNull():
        raise ValueError('Select a closed solid body.')
    if len(parts := solid.solids()) != 1 or not parts[0].is_same(solid):
        raise ValueError('Select a closed solid body.')
    properties = GProp_GProps()
    origin = cad.Vector(0., 0., 0.)
    try:
        if _needs_span_integration(solid):
            # Move only this temporary measurement copy to a nearby origin
            # to avoid loss of precision in integrals far from model zero.
            origin = solid.bounding_box().center()
            if not all(map(isfinite, origin)):
                raise ValueError('The selected body has no finite measurement frame.')
            local = solid.translate(-origin)
            error = BRepGProp.VolumePropertiesGK_s(local.wrapped, properties, _INTEGRATION_TARGET,
                                                    True, True, moments, moments)
            if not isfinite(error) or not 0. <= error <= _MAX_REPORTED_ERROR:
                raise ValueError('Could not measure the spline-bounded solid to the required accuracy.')
        else:
            BRepGProp.VolumeProperties_s(solid.wrapped, properties, True, False, False)
        volume = properties.Mass()
        if not isfinite(volume) or volume <= 0.:
            raise ValueError('The selected body has no valid solid volume.')
        if not moments:
            return volume
        center = tuple(cad.Vector(properties.CentreOfMass()) + origin)
        matrix = properties.MatrixOfInertia()
        tensor = tuple(tuple(matrix.Value(r, c) for c in (1, 2, 3)) for r in (1, 2, 3))
    except (Standard_Failure, RuntimeError) as error:
        raise ValueError('Could not integrate the selected solid.') from error
    if not all(map(isfinite, center)) or not all(isfinite(x) for row in tensor for x in row):
        raise ValueError('The selected body has no valid solid moments.')
    return SolidIntegrals(volume, center, tensor)


def solid_integrals(solid):
    """Report BREP mass properties without changing geometry or body identity."""
    return _reporting_integral(solid, moments=True)


def reported_solid_volume(solid):
    """Use the same volume integration without computing central moments."""
    return _reporting_integral(solid, moments=False)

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
