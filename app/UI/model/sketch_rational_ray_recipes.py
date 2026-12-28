"""Persistent mode traits for separate certified native surface ray families."""
from dataclasses import dataclass
from types import MappingProxyType
from typing import Callable

from UI.model.sketch_rational_bezier_ray import RATIONAL_BEZIER_RAY_MODES,forward_rational_bezier_point
from UI.model.sketch_rational_bspline_ray import (
    MULTI_RECTANGULAR_BSPLINE_RAY_MODES,RATIONAL_BSPLINE_RAY_MODES,
    forward_multi_opened_rectangular_rational_bspline_point,forward_rational_bspline_point,
)
from UI.model.sketch_chamfered_bspline_ray import (
    CHAMFERED_BSPLINE_RAY_MODES, forward_chamfered_rational_bspline_point,
    OPENED_CHAMFERED_BSPLINE_RAY_MODES, forward_opened_chamfered_bspline_point,
)
from UI.model.sketch_spherical_ray import SPHERICAL_RAY_MODES,forward_spherical_point
from UI.model.sketch_cylindrical_ray import (
    CYLINDRICAL_OPENING_RAY_MODES, CYLINDRICAL_RAY_MODES, forward_cylindrical_opening_point, forward_cylindrical_point,
)
from UI.model.sketch_conical_ray import (
    CONICAL_OPENING_RAY_MODES, CONICAL_RAY_MODES, forward_conical_opening_point, forward_conical_point,
    CONICAL_TWO_OPENING_RAY_MODES, forward_conical_two_opening_point,
)
from UI.model.sketch_toroidal_ray import TOROIDAL_RAY_MODES,forward_toroidal_point


@dataclass(frozen=True)
class SurfaceRayRecipe:
    modes: tuple[str,...]
    project: Callable
    family: str
    stores_opening_count: bool = False
    trim_only: bool = False

    def mode(self,*,trimmed,named,axis):
        if self.trim_only:
            if not trimmed:
                raise ValueError('This directed projection needs the reviewed trimmed face.')
            return self.modes[2*int(axis)+int(not named)]
        return self.modes[4*int(axis)+2*int(trimmed)+int(not named)]

    def is_named(self,mode):
        return mode in self.modes[::2]

    def is_trimmed(self,mode):
        index = self.modes.index(mode)
        return self.trim_only or index%4>=2

    def is_axis(self,mode):
        return mode in self.modes[2 if self.trim_only else 4:]


def _multi_rectangular_bspline_ray(source,direction,face,*,subtrim,expected_openings):
    if not subtrim:
        raise ValueError('This directed projection needs the reviewed trimmed face.')
    return forward_multi_opened_rectangular_rational_bspline_point(
        source,direction,face,expected_openings=expected_openings)


def _chamfered_bspline_ray(source,direction,face,*,subtrim,expected):
    if not subtrim:
        raise ValueError('This directed projection needs the reviewed chamfered B-spline face.')
    return forward_chamfered_rational_bspline_point(source,direction,face,expected=expected)


def _opened_chamfered_bspline_ray(source,direction,face,*,subtrim,expected):
    if not subtrim:
        raise ValueError('This directed projection needs the reviewed chamfer and opening.')
    return forward_opened_chamfered_bspline_point(source,direction,face,expected=expected)


def _spherical_ray(source,direction,face,*,subtrim):
    return forward_spherical_point(source,direction,face,sector=subtrim)


def _cylindrical_ray(source,direction,face,*,subtrim):
    return forward_cylindrical_point(source,direction,face,sector=subtrim)


def _cylindrical_opening_ray(source,direction,face,*,subtrim):
    return forward_cylindrical_opening_point(source,direction,face,sector=subtrim)


def _conical_ray(source,direction,face,*,subtrim):
    return forward_conical_point(source,direction,face,sector=subtrim)


def _conical_opening_ray(source,direction,face,*,subtrim):
    return forward_conical_opening_point(source,direction,face,sector=subtrim)


def _conical_two_opening_ray(source,direction,face,*,subtrim):
    return forward_conical_two_opening_point(source,direction,face,sector=subtrim)


def _toroidal_ray(source,direction,face,*,subtrim,region):
    # The directional mode is classified separately from the retained angular region.
    if subtrim == (region=='full-ring'):
        raise ValueError('The directed torus projection no longer matches the reviewed trim family.')
    return forward_toroidal_point(source,direction,face,expected=region)


BSPLINE_RAY_RECIPE=SurfaceRayRecipe(RATIONAL_BSPLINE_RAY_MODES,forward_rational_bspline_point,'bspline',True)
MULTI_RECTANGULAR_BSPLINE_RAY_RECIPE = SurfaceRayRecipe(
    MULTI_RECTANGULAR_BSPLINE_RAY_MODES,_multi_rectangular_bspline_ray,'bspline',
    stores_opening_count=True,trim_only=True)
CHAMFERED_BSPLINE_RAY_RECIPE = SurfaceRayRecipe(
    CHAMFERED_BSPLINE_RAY_MODES,_chamfered_bspline_ray,'bspline',trim_only=True)
OPENED_CHAMFERED_BSPLINE_RAY_RECIPE = SurfaceRayRecipe(
    OPENED_CHAMFERED_BSPLINE_RAY_MODES,_opened_chamfered_bspline_ray,'bspline',trim_only=True)
BEZIER_RAY_RECIPE=SurfaceRayRecipe(RATIONAL_BEZIER_RAY_MODES,forward_rational_bezier_point,'bezier')
SPHERICAL_RAY_RECIPE=SurfaceRayRecipe(SPHERICAL_RAY_MODES,_spherical_ray,'spherical')
CYLINDRICAL_RAY_RECIPE=SurfaceRayRecipe(CYLINDRICAL_RAY_MODES,_cylindrical_ray,'cylindrical')
CYLINDRICAL_OPENING_RAY_RECIPE=SurfaceRayRecipe(CYLINDRICAL_OPENING_RAY_MODES,_cylindrical_opening_ray,'cylindrical')
CONICAL_RAY_RECIPE=SurfaceRayRecipe(CONICAL_RAY_MODES,_conical_ray,'conical')
CONICAL_OPENING_RAY_RECIPE=SurfaceRayRecipe(CONICAL_OPENING_RAY_MODES,_conical_opening_ray,'conical')
CONICAL_TWO_OPENING_RAY_RECIPE=SurfaceRayRecipe(CONICAL_TWO_OPENING_RAY_MODES,_conical_two_opening_ray,'conical')
TOROIDAL_RAY_RECIPE=SurfaceRayRecipe(TOROIDAL_RAY_MODES,_toroidal_ray,'toroidal')
RAY_RECIPE_BY_MODE=MappingProxyType({mode:recipe for recipe in (BSPLINE_RAY_RECIPE,MULTI_RECTANGULAR_BSPLINE_RAY_RECIPE,CHAMFERED_BSPLINE_RAY_RECIPE,
                                                               OPENED_CHAMFERED_BSPLINE_RAY_RECIPE,BEZIER_RAY_RECIPE,SPHERICAL_RAY_RECIPE,
                                                               CYLINDRICAL_RAY_RECIPE,CYLINDRICAL_OPENING_RAY_RECIPE,
                                                               CONICAL_RAY_RECIPE,CONICAL_OPENING_RAY_RECIPE,
                                                               CONICAL_TWO_OPENING_RAY_RECIPE,TOROIDAL_RAY_RECIPE)
                                     for mode in recipe.modes})
RATIONAL_SURFACE_RAY_MODES=tuple(RAY_RECIPE_BY_MODE)
RATIONAL_SURFACE_RAY_AXIS_MODES=tuple(mode for mode,recipe in RAY_RECIPE_BY_MODE.items() if recipe.is_axis(mode))
