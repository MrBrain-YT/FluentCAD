"""Typed native curved-face modes for exact dependent point geometry."""
from dataclasses import dataclass
from types import MappingProxyType
from typing import Callable

import build123d as cad

from UI.model.sketch_bezier_point_projection import (
    BEZIER_DATUM_POINT_CLOSEST, BEZIER_NAMED_POINT_CLOSEST, closest_bezier_point,
    RECTANGULAR_BEZIER_DATUM_POINT_CLOSEST, RECTANGULAR_BEZIER_NAMED_POINT_CLOSEST, closest_rectangular_bezier_point,
)
from UI.model.sketch_conical_opening_point import (
    CONICAL_OPENING_DATUM_CLOSEST, CONICAL_OPENING_NAMED_CLOSEST, closest_conical_opening_point,
    CONICAL_TWO_OPENING_DATUM_CLOSEST, CONICAL_TWO_OPENING_NAMED_CLOSEST, closest_conical_two_opening_point,
)
from UI.model.sketch_conical_point_projection import (
    CONICAL_DATUM_POINT_CLOSEST, CONICAL_NAMED_POINT_CLOSEST, closest_conical_point,
)
from UI.model.sketch_cylindrical_opening_point import (
    CYLINDRICAL_OPENING_DATUM_CLOSEST, CYLINDRICAL_OPENING_NAMED_CLOSEST, closest_cylindrical_opening_point,
)
from UI.model.sketch_cylindrical_point_projection import (
    CYLINDRICAL_DATUM_POINT_CLOSEST, CYLINDRICAL_NAMED_POINT_CLOSEST, closest_cylindrical_point,
)
from UI.model.sketch_planar_point_projection import DATUM_POINT_KIND, POINT_KIND
from UI.model.sketch_spherical_point_projection import (
    SPHERICAL_DATUM_POINT_CLOSEST, SPHERICAL_NAMED_POINT_CLOSEST, closest_spherical_point,
)

from UI.model.sketch_spherical_patch_point import (
    SPHERICAL_PATCH_DATUM_POINT_CLOSEST, SPHERICAL_PATCH_NAMED_POINT_CLOSEST, closest_spherical_patch_point,
)
from UI.model.sketch_spherical_polar_patch_point import (
    SPHERICAL_POLAR_PATCH_DATUM_POINT_CLOSEST, SPHERICAL_POLAR_PATCH_NAMED_POINT_CLOSEST,
    closest_spherical_polar_patch_point,
)
from UI.model.sketch_spherical_sector_point import (
    SPHERICAL_SECTOR_DATUM_POINT_CLOSEST, SPHERICAL_SECTOR_NAMED_POINT_CLOSEST, closest_spherical_sector_point,
)

from UI.model.sketch_rational_bspline_point_projection import (
    RATIONAL_BSPLINE_NAMED_POINT_CLOSEST, RATIONAL_BSPLINE_DATUM_POINT_CLOSEST, closest_rational_bspline_point,
    RECTANGULAR_RATIONAL_BSPLINE_NAMED_POINT_CLOSEST, RECTANGULAR_RATIONAL_BSPLINE_DATUM_POINT_CLOSEST,
    closest_rectangular_rational_bspline_point,
    OPENED_RATIONAL_BSPLINE_NAMED_POINT_CLOSEST, OPENED_RATIONAL_BSPLINE_DATUM_POINT_CLOSEST,
    closest_opened_rational_bspline_point,
    DOUBLE_OPENED_RATIONAL_BSPLINE_NAMED_POINT_CLOSEST, DOUBLE_OPENED_RATIONAL_BSPLINE_DATUM_POINT_CLOSEST,
    closest_double_opened_rational_bspline_point,
    MULTI_OPENED_RATIONAL_BSPLINE_NAMED_POINT_CLOSEST, MULTI_OPENED_RATIONAL_BSPLINE_DATUM_POINT_CLOSEST,
    closest_multi_opened_rational_bspline_point,
    OPENED_RECTANGULAR_RATIONAL_BSPLINE_NAMED_POINT_CLOSEST, OPENED_RECTANGULAR_RATIONAL_BSPLINE_DATUM_POINT_CLOSEST,
    closest_opened_rectangular_rational_bspline_point,
    MULTI_OPENED_RECTANGULAR_RATIONAL_BSPLINE_NAMED_POINT_CLOSEST,
    MULTI_OPENED_RECTANGULAR_RATIONAL_BSPLINE_DATUM_POINT_CLOSEST,
    closest_multi_opened_rectangular_rational_bspline_point,
)
from UI.model.sketch_rational_bezier_point_projection import (
    RATIONAL_BEZIER_NAMED_POINT_CLOSEST, RATIONAL_BEZIER_DATUM_POINT_CLOSEST, closest_rational_bezier_point,
    RECTANGULAR_RATIONAL_BEZIER_NAMED_POINT_CLOSEST, RECTANGULAR_RATIONAL_BEZIER_DATUM_POINT_CLOSEST,
    closest_rectangular_rational_bezier_point,
)
from UI.model.sketch_chamfered_bspline_point_projection import (
    CHAMFERED_RATIONAL_BSPLINE_NAMED_POINT_CLOSEST, CHAMFERED_RATIONAL_BSPLINE_DATUM_POINT_CLOSEST,
    closest_chamfered_rational_bspline_point,
    OPENED_CHAMFERED_BSPLINE_NAMED_POINT_CLOSEST, OPENED_CHAMFERED_BSPLINE_DATUM_POINT_CLOSEST,
    closest_opened_chamfered_bspline_point,
)
from UI.model.sketch_toroidal_point_projection import (
    TOROIDAL_DATUM_POINT_CLOSEST, TOROIDAL_NAMED_POINT_CLOSEST, closest_toroidal_point,
)


@dataclass(frozen=True)
class RoundPointRecipe:
    face_kind: cad.GeomType
    named_mode: str
    datum_mode: str
    foot: Callable

    def source_kind(self, mode):
        if mode == self.named_mode:
            return POINT_KIND
        if mode == self.datum_mode:
            return DATUM_POINT_KIND
        raise ValueError('Unknown curved closest-point projection mode.')

    def mode_for_name(self, point_name):
        return self.datum_mode if point_name is None else self.named_mode


CYLINDRICAL_POINT_RECIPE = RoundPointRecipe(
    cad.GeomType.CYLINDER, CYLINDRICAL_NAMED_POINT_CLOSEST, CYLINDRICAL_DATUM_POINT_CLOSEST, closest_cylindrical_point)
CYLINDRICAL_OPENING_POINT_RECIPE = RoundPointRecipe(
    cad.GeomType.CYLINDER, CYLINDRICAL_OPENING_NAMED_CLOSEST, CYLINDRICAL_OPENING_DATUM_CLOSEST,
    closest_cylindrical_opening_point)
CONICAL_POINT_RECIPE = RoundPointRecipe(
    cad.GeomType.CONE, CONICAL_NAMED_POINT_CLOSEST, CONICAL_DATUM_POINT_CLOSEST, closest_conical_point)
CONICAL_OPENING_POINT_RECIPE = RoundPointRecipe(
    cad.GeomType.CONE, CONICAL_OPENING_NAMED_CLOSEST, CONICAL_OPENING_DATUM_CLOSEST,
    closest_conical_opening_point)
CONICAL_TWO_OPENING_POINT_RECIPE = RoundPointRecipe(
    cad.GeomType.CONE, CONICAL_TWO_OPENING_NAMED_CLOSEST, CONICAL_TWO_OPENING_DATUM_CLOSEST,
    closest_conical_two_opening_point)
SPHERICAL_POINT_RECIPE = RoundPointRecipe(
    cad.GeomType.SPHERE, SPHERICAL_NAMED_POINT_CLOSEST, SPHERICAL_DATUM_POINT_CLOSEST, closest_spherical_point)
SPHERICAL_SECTOR_POINT_RECIPE = RoundPointRecipe(
    cad.GeomType.SPHERE, SPHERICAL_SECTOR_NAMED_POINT_CLOSEST, SPHERICAL_SECTOR_DATUM_POINT_CLOSEST,
    closest_spherical_sector_point)
SPHERICAL_PATCH_POINT_RECIPE = RoundPointRecipe(
    cad.GeomType.SPHERE, SPHERICAL_PATCH_NAMED_POINT_CLOSEST, SPHERICAL_PATCH_DATUM_POINT_CLOSEST,
    closest_spherical_patch_point)
SPHERICAL_POLAR_PATCH_POINT_RECIPE = RoundPointRecipe(
    cad.GeomType.SPHERE, SPHERICAL_POLAR_PATCH_NAMED_POINT_CLOSEST, SPHERICAL_POLAR_PATCH_DATUM_POINT_CLOSEST,
    closest_spherical_polar_patch_point)
TOROIDAL_POINT_RECIPE = RoundPointRecipe(
    cad.GeomType.TORUS, TOROIDAL_NAMED_POINT_CLOSEST, TOROIDAL_DATUM_POINT_CLOSEST, closest_toroidal_point)
BEZIER_POINT_RECIPE = RoundPointRecipe(
    cad.GeomType.BEZIER, BEZIER_NAMED_POINT_CLOSEST, BEZIER_DATUM_POINT_CLOSEST, closest_bezier_point)
RECTANGULAR_BEZIER_POINT_RECIPE = RoundPointRecipe(
    cad.GeomType.BEZIER, RECTANGULAR_BEZIER_NAMED_POINT_CLOSEST, RECTANGULAR_BEZIER_DATUM_POINT_CLOSEST,
    closest_rectangular_bezier_point)
RATIONAL_BEZIER_POINT_RECIPE = RoundPointRecipe(
    cad.GeomType.BEZIER, RATIONAL_BEZIER_NAMED_POINT_CLOSEST, RATIONAL_BEZIER_DATUM_POINT_CLOSEST,
    closest_rational_bezier_point)
RECTANGULAR_RATIONAL_BEZIER_POINT_RECIPE = RoundPointRecipe(
    cad.GeomType.BEZIER, RECTANGULAR_RATIONAL_BEZIER_NAMED_POINT_CLOSEST, RECTANGULAR_RATIONAL_BEZIER_DATUM_POINT_CLOSEST,
    closest_rectangular_rational_bezier_point)
RATIONAL_BSPLINE_POINT_RECIPE = RoundPointRecipe(
    cad.GeomType.BSPLINE, RATIONAL_BSPLINE_NAMED_POINT_CLOSEST, RATIONAL_BSPLINE_DATUM_POINT_CLOSEST,
    closest_rational_bspline_point)
RECTANGULAR_RATIONAL_BSPLINE_POINT_RECIPE = RoundPointRecipe(
    cad.GeomType.BSPLINE, RECTANGULAR_RATIONAL_BSPLINE_NAMED_POINT_CLOSEST,
    RECTANGULAR_RATIONAL_BSPLINE_DATUM_POINT_CLOSEST, closest_rectangular_rational_bspline_point)
OPENED_RATIONAL_BSPLINE_POINT_RECIPE = RoundPointRecipe(
    cad.GeomType.BSPLINE, OPENED_RATIONAL_BSPLINE_NAMED_POINT_CLOSEST, OPENED_RATIONAL_BSPLINE_DATUM_POINT_CLOSEST,
    closest_opened_rational_bspline_point)
DOUBLE_OPENED_RATIONAL_BSPLINE_POINT_RECIPE = RoundPointRecipe(
    cad.GeomType.BSPLINE, DOUBLE_OPENED_RATIONAL_BSPLINE_NAMED_POINT_CLOSEST,
    DOUBLE_OPENED_RATIONAL_BSPLINE_DATUM_POINT_CLOSEST, closest_double_opened_rational_bspline_point)
MULTI_OPENED_RATIONAL_BSPLINE_POINT_RECIPE = RoundPointRecipe(
    cad.GeomType.BSPLINE, MULTI_OPENED_RATIONAL_BSPLINE_NAMED_POINT_CLOSEST,
    MULTI_OPENED_RATIONAL_BSPLINE_DATUM_POINT_CLOSEST, closest_multi_opened_rational_bspline_point)
OPENED_RECTANGULAR_RATIONAL_BSPLINE_POINT_RECIPE = RoundPointRecipe(
    cad.GeomType.BSPLINE, OPENED_RECTANGULAR_RATIONAL_BSPLINE_NAMED_POINT_CLOSEST,
    OPENED_RECTANGULAR_RATIONAL_BSPLINE_DATUM_POINT_CLOSEST, closest_opened_rectangular_rational_bspline_point)
MULTI_OPENED_RECTANGULAR_RATIONAL_BSPLINE_POINT_RECIPE = RoundPointRecipe(
    cad.GeomType.BSPLINE, MULTI_OPENED_RECTANGULAR_RATIONAL_BSPLINE_NAMED_POINT_CLOSEST,
    MULTI_OPENED_RECTANGULAR_RATIONAL_BSPLINE_DATUM_POINT_CLOSEST,
    closest_multi_opened_rectangular_rational_bspline_point)
CHAMFERED_RATIONAL_BSPLINE_POINT_RECIPE = RoundPointRecipe(
    cad.GeomType.BSPLINE, CHAMFERED_RATIONAL_BSPLINE_NAMED_POINT_CLOSEST,
    CHAMFERED_RATIONAL_BSPLINE_DATUM_POINT_CLOSEST, closest_chamfered_rational_bspline_point)
OPENED_CHAMFERED_BSPLINE_POINT_RECIPE = RoundPointRecipe(
    cad.GeomType.BSPLINE, OPENED_CHAMFERED_BSPLINE_NAMED_POINT_CLOSEST,
    OPENED_CHAMFERED_BSPLINE_DATUM_POINT_CLOSEST, closest_opened_chamfered_bspline_point)
ROUND_POINT_RECIPES = (
    CYLINDRICAL_POINT_RECIPE, CYLINDRICAL_OPENING_POINT_RECIPE, CONICAL_POINT_RECIPE, CONICAL_OPENING_POINT_RECIPE,
    CONICAL_TWO_OPENING_POINT_RECIPE, SPHERICAL_POINT_RECIPE, SPHERICAL_SECTOR_POINT_RECIPE,
    SPHERICAL_PATCH_POINT_RECIPE, SPHERICAL_POLAR_PATCH_POINT_RECIPE, TOROIDAL_POINT_RECIPE, BEZIER_POINT_RECIPE,
    RECTANGULAR_BEZIER_POINT_RECIPE, RATIONAL_BEZIER_POINT_RECIPE, RECTANGULAR_RATIONAL_BEZIER_POINT_RECIPE,
    RATIONAL_BSPLINE_POINT_RECIPE, RECTANGULAR_RATIONAL_BSPLINE_POINT_RECIPE, OPENED_RATIONAL_BSPLINE_POINT_RECIPE,
    DOUBLE_OPENED_RATIONAL_BSPLINE_POINT_RECIPE, MULTI_OPENED_RATIONAL_BSPLINE_POINT_RECIPE,
    OPENED_RECTANGULAR_RATIONAL_BSPLINE_POINT_RECIPE, MULTI_OPENED_RECTANGULAR_RATIONAL_BSPLINE_POINT_RECIPE,
    CHAMFERED_RATIONAL_BSPLINE_POINT_RECIPE, OPENED_CHAMFERED_BSPLINE_POINT_RECIPE,
)
ROUND_POINT_RECIPE_BY_MODE = MappingProxyType(
    {mode: recipe for recipe in ROUND_POINT_RECIPES for mode in (recipe.named_mode, recipe.datum_mode)})
ROUND_POINT_MODES = tuple(ROUND_POINT_RECIPE_BY_MODE)
ROUND_DATUM_POINT_MODES = tuple(recipe.datum_mode for recipe in ROUND_POINT_RECIPES)
