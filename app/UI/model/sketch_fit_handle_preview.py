"""Validate the exact native profile before showing any speculative fit handle."""
from dataclasses import dataclass

import build123d as cad
import numpy as np
from scipy.interpolate import PPoly
from OCP.Standard import Standard_Failure

from UI.model.fit_profile_apertures import build_native_fit_region, named_fit_aperture_wires
from UI.model.sketch_fit_profile_tangent import (
    WORLD_TOL, _closing_edges, _closure_chain, _prove_simple_native_loop, prove_fit_chord_progress,
)
from UI.model.spline_tangent_basis import cubic_fit_edges
from UI.model.split_face_review import native_face_area


@dataclass(frozen=True)
class FitHandleProfilePreview:
    sketch: object
    index: int
    authored_knots: tuple[float, ...]
    periodic: bool
    closing: tuple[cad.Edge, ...]
    holes: tuple[cad.Wire, ...]

    @classmethod
    def prepare(cls, sketch, index, authored_knots, *, periodic):
        if not sketch.profiles:
            return None
        holes = named_fit_aperture_wires(sketch, sketch.entities)
        if len(sketch.profiles) != 1+len(holes) or sketch.linked_edges or sketch.detached_edges:
            raise ValueError('The handle preview needs one reviewed native fit profile.')
        if periodic:
            closing = ()
        else:
            closure = _closure_chain(sketch.entities, index)
            closing = tuple(_closing_edges(sketch, sketch.entities, closure))
        return cls(sketch, index, tuple(authored_knots), periodic, closing, holes)

    def native_edges(self, local_curve):
        """Move the cubic coefficients to model space without refitting samples."""
        plane = self.sketch.plane
        axes = np.asarray((tuple(plane.x_dir), tuple(plane.y_dir)))
        controls = np.asarray(local_curve.c) @ axes
        controls[-1] += np.asarray(tuple(plane.origin))
        world = PPoly(controls, local_curve.x, extrapolate=local_curve.extrapolate)
        return tuple(cubic_fit_edges(world, self.authored_knots))

    def check(self, local_curve):
        try:
            edges = self.native_edges(local_curve)
            source_points = self.sketch.tools[self.index].points
            if self.periodic:
                if len(edges) != len(source_points):
                    raise ValueError('The preview would change the authored periodic spans.')
            else:
                prove_fit_chord_progress(edges, source_points)
            complete = (*edges, *self.closing)
            if any((a.position_at(1.) - b.position_at(0.)).length > WORLD_TOL
                   for a, b in zip(complete, (*complete[1:], complete[0]), strict=True)):
                raise ValueError('The preview would leave the native fit profile open.')
            wire = cad.Wire(complete)
            if not wire.is_valid or not wire.is_closed or len(wire.edges()) != len(complete):
                raise ValueError('The preview would repartition the reviewed fit boundary.')
            face = cad.Face(wire)
            if not face.is_valid or native_face_area(face) <= WORLD_TOL**2:
                raise ValueError('The preview would collapse the reviewed fit profile.')
            _prove_simple_native_loop(face)
            return build_native_fit_region(face, self.holes)
        except Standard_Failure as error:
            raise ValueError('The drafted spline does not form a valid native fit profile.') from error
