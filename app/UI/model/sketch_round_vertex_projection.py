"""Checked surface families for nearest projection of an exact solid vertex."""
from dataclasses import dataclass
from types import MappingProxyType
from typing import Callable

from UI.model.conical_surface_offset import conical_sector
from UI.model.cylindrical_surface_offset import cylindrical_rectangle
from UI.model.sketch_bezier_point_projection import bezier_point_domain, rectangular_bezier_point_domain
from UI.model.sketch_planar_vertex_projection import PLANAR_VERTEX_CLOSEST
from UI.model.sketch_chamfered_bspline_point_projection import (
    CHAMFERED_BSPLINE_POINT_TRIM, chamfered_rational_bspline_point_trim,
    OPENED_CHAMFERED_BSPLINE_TRIM, opened_chamfered_bspline_trim,
)
from UI.model.sketch_rational_bezier_point_projection import (
    rational_bezier_point_domain, rectangular_rational_bezier_point_domain,
)
from UI.model.sketch_rational_bspline_point_projection import (
    rational_bspline_point_domain, rectangular_rational_bspline_point_domain,
    opened_rational_bspline_point_domain, double_opened_rational_bspline_point_domain,
    multi_opened_rational_bspline_point_domain, opened_rectangular_rational_bspline_point_domain,
)
from UI.model.sketch_round_point_recipe import (
    BEZIER_POINT_RECIPE, CONICAL_POINT_RECIPE, CYLINDRICAL_POINT_RECIPE, RECTANGULAR_BEZIER_POINT_RECIPE,
    RATIONAL_BEZIER_POINT_RECIPE, RECTANGULAR_RATIONAL_BEZIER_POINT_RECIPE, SPHERICAL_PATCH_POINT_RECIPE,
    RATIONAL_BSPLINE_POINT_RECIPE, RECTANGULAR_RATIONAL_BSPLINE_POINT_RECIPE,
    OPENED_RATIONAL_BSPLINE_POINT_RECIPE, DOUBLE_OPENED_RATIONAL_BSPLINE_POINT_RECIPE,
    MULTI_OPENED_RATIONAL_BSPLINE_POINT_RECIPE, OPENED_RECTANGULAR_RATIONAL_BSPLINE_POINT_RECIPE,
    SPHERICAL_POINT_RECIPE, SPHERICAL_POLAR_PATCH_POINT_RECIPE, SPHERICAL_SECTOR_POINT_RECIPE,
    TOROIDAL_POINT_RECIPE, CHAMFERED_RATIONAL_BSPLINE_POINT_RECIPE, OPENED_CHAMFERED_BSPLINE_POINT_RECIPE,
    RoundPointRecipe,
)
from UI.model.sketch_spherical_patch_point import spherical_patch_point_domain
from UI.model.sketch_spherical_point_projection import spherical_point_domain
from UI.model.sketch_spherical_polar_patch_point import spherical_polar_patch_point_domain
from UI.model.sketch_spherical_sector_point import spherical_sector_point_domain
from UI.model.sketch_toroidal_point_projection import TOROIDAL_POINT_REGION, toroidal_point_region

from UI.model.sketch_rational_bspline_point_projection import (
    MULTI_RECTANGULAR_BSPLINE_OPENINGS, multi_opened_rectangular_rational_bspline_point_domain,
)
from UI.model.sketch_round_point_recipe import MULTI_OPENED_RECTANGULAR_RATIONAL_BSPLINE_POINT_RECIPE

ROUND_VERTEX_CLOSEST = 'closest_round_solid_vertex'
ROUND_VERTEX_CLOSEST_ARCHIVE = 775
ROUND_VERTEX_FAMILY = 'round_vertex_family'
BEZIER_VERTEX_CLOSEST = 'closest_bezier_solid_vertex'
BEZIER_VERTEX_CLOSEST_ARCHIVE = 778
RATIONAL_BEZIER_VERTEX_CLOSEST = 'closest_rational_bezier_solid_vertex'
RATIONAL_BEZIER_VERTEX_CLOSEST_ARCHIVE = 783
RATIONAL_BSPLINE_VERTEX_CLOSEST = 'closest_rational_bspline_solid_vertex'
RATIONAL_BSPLINE_VERTEX_CLOSEST_ARCHIVE = 786
OPENED_RATIONAL_BSPLINE_VERTEX_CLOSEST = 'closest_opened_rational_bspline_solid_vertex'
OPENED_RATIONAL_BSPLINE_VERTEX_CLOSEST_ARCHIVE = 801
OPENED_RECTANGULAR_RATIONAL_BSPLINE_VERTEX_CLOSEST = 'closest_opened_rectangular_rational_bspline_solid_vertex'
OPENED_RECTANGULAR_RATIONAL_BSPLINE_VERTEX_CLOSEST_ARCHIVE = 803
MULTI_OPENED_RECTANGULAR_BSPLINE_VERTEX_CLOSEST = 'closest_multi_opened_rectangular_rational_bspline_solid_vertex'
MULTI_OPENED_RECTANGULAR_BSPLINE_VERTEX_CLOSEST_ARCHIVE = 837
CHAMFERED_RATIONAL_BSPLINE_VERTEX_CLOSEST = 'closest_chamfered_rational_bspline_solid_vertex'
CHAMFERED_RATIONAL_BSPLINE_VERTEX_ARCHIVE = 845
OPENED_CHAMFERED_BSPLINE_VERTEX_CLOSEST = 'closest_opened_chamfered_bspline_solid_vertex'
CURVED_VERTEX_CLOSEST_MODES = (
    ROUND_VERTEX_CLOSEST, BEZIER_VERTEX_CLOSEST, RATIONAL_BEZIER_VERTEX_CLOSEST, RATIONAL_BSPLINE_VERTEX_CLOSEST,
    OPENED_RATIONAL_BSPLINE_VERTEX_CLOSEST, OPENED_RECTANGULAR_RATIONAL_BSPLINE_VERTEX_CLOSEST,
    MULTI_OPENED_RECTANGULAR_BSPLINE_VERTEX_CLOSEST, CHAMFERED_RATIONAL_BSPLINE_VERTEX_CLOSEST,
    OPENED_CHAMFERED_BSPLINE_VERTEX_CLOSEST,
)
VERTEX_CLOSEST_MODES = (PLANAR_VERTEX_CLOSEST, *CURVED_VERTEX_CLOSEST_MODES)


@dataclass(frozen=True)
class RoundVertexFamily:
    recipe: RoundPointRecipe
    prove_face: Callable
    mode: str = ROUND_VERTEX_CLOSEST

    def validate_face(self, face, expected=None):
        if face.geom_type != self.recipe.face_kind:
            raise ValueError('The selected face does not match the reviewed round vertex projection.')
        domain = self.prove_face(face)
        if (self.recipe is MULTI_OPENED_RECTANGULAR_RATIONAL_BSPLINE_POINT_RECIPE and expected is not None
                and len(domain[2]) != expected):
            raise ValueError('Keep the original opening count of the trimmed weighted B-spline face.')
        if (self.recipe is CHAMFERED_RATIONAL_BSPLINE_POINT_RECIPE
                and expected is not None and domain != expected):
            raise ValueError('Keep the original outer chamfer of the weighted B-spline face.')
        if (self.recipe is OPENED_CHAMFERED_BSPLINE_POINT_RECIPE
                and expected is not None and domain != expected):
            raise ValueError('Keep the original outer chamfer and rectangular opening of the weighted B-spline face.')
        if self.recipe is TOROIDAL_POINT_RECIPE and expected is not None and domain != expected:
            raise ValueError('The linked toroidal point no longer has the original trim family.')
        return domain


ROUND_VERTEX_FAMILIES = MappingProxyType({
    'cylinder': RoundVertexFamily(CYLINDRICAL_POINT_RECIPE, cylindrical_rectangle),
    'cone': RoundVertexFamily(CONICAL_POINT_RECIPE, conical_sector),
    'sphere-periodic': RoundVertexFamily(SPHERICAL_POINT_RECIPE, spherical_point_domain),
    'sphere-sector': RoundVertexFamily(SPHERICAL_SECTOR_POINT_RECIPE, spherical_sector_point_domain),
    'sphere-patch': RoundVertexFamily(SPHERICAL_PATCH_POINT_RECIPE, spherical_patch_point_domain),
    'sphere-polar-patch': RoundVertexFamily(SPHERICAL_POLAR_PATCH_POINT_RECIPE, spherical_polar_patch_point_domain),
    'torus': RoundVertexFamily(TOROIDAL_POINT_RECIPE, toroidal_point_region),
    'bezier-whole': RoundVertexFamily(BEZIER_POINT_RECIPE, bezier_point_domain, BEZIER_VERTEX_CLOSEST),
    'bezier-subtrim': RoundVertexFamily(RECTANGULAR_BEZIER_POINT_RECIPE, rectangular_bezier_point_domain,
                                       BEZIER_VERTEX_CLOSEST),
    'rational-bezier-whole': RoundVertexFamily(
        RATIONAL_BEZIER_POINT_RECIPE, rational_bezier_point_domain, RATIONAL_BEZIER_VERTEX_CLOSEST),
    'rational-bezier-subtrim': RoundVertexFamily(
        RECTANGULAR_RATIONAL_BEZIER_POINT_RECIPE, rectangular_rational_bezier_point_domain,
        RATIONAL_BEZIER_VERTEX_CLOSEST),
    'rational-bspline-whole': RoundVertexFamily(
        RATIONAL_BSPLINE_POINT_RECIPE, rational_bspline_point_domain, RATIONAL_BSPLINE_VERTEX_CLOSEST),
    'rational-bspline-subtrim': RoundVertexFamily(
        RECTANGULAR_RATIONAL_BSPLINE_POINT_RECIPE, rectangular_rational_bspline_point_domain,
        RATIONAL_BSPLINE_VERTEX_CLOSEST),
    'rational-bspline-one-opening': RoundVertexFamily(
        OPENED_RATIONAL_BSPLINE_POINT_RECIPE, opened_rational_bspline_point_domain,
        OPENED_RATIONAL_BSPLINE_VERTEX_CLOSEST),
    'rational-bspline-two-openings': RoundVertexFamily(
        DOUBLE_OPENED_RATIONAL_BSPLINE_POINT_RECIPE, double_opened_rational_bspline_point_domain,
        OPENED_RATIONAL_BSPLINE_VERTEX_CLOSEST),
    'rational-bspline-multiple-openings': RoundVertexFamily(
        MULTI_OPENED_RATIONAL_BSPLINE_POINT_RECIPE, multi_opened_rational_bspline_point_domain,
        OPENED_RATIONAL_BSPLINE_VERTEX_CLOSEST),
    'rational-bspline-subtrim-with-openings': RoundVertexFamily(
        OPENED_RECTANGULAR_RATIONAL_BSPLINE_POINT_RECIPE, opened_rectangular_rational_bspline_point_domain,
        OPENED_RECTANGULAR_RATIONAL_BSPLINE_VERTEX_CLOSEST),
    'rational-bspline-subtrim-with-multiple-openings': RoundVertexFamily(
        MULTI_OPENED_RECTANGULAR_RATIONAL_BSPLINE_POINT_RECIPE,multi_opened_rectangular_rational_bspline_point_domain,
        MULTI_OPENED_RECTANGULAR_BSPLINE_VERTEX_CLOSEST),
    'rational-bspline-chamfered': RoundVertexFamily(
        CHAMFERED_RATIONAL_BSPLINE_POINT_RECIPE,chamfered_rational_bspline_point_trim,
        CHAMFERED_RATIONAL_BSPLINE_VERTEX_CLOSEST),
    'rational-bspline-chamfered-with-opening': RoundVertexFamily(
        OPENED_CHAMFERED_BSPLINE_POINT_RECIPE,opened_chamfered_bspline_trim,
        OPENED_CHAMFERED_BSPLINE_VERTEX_CLOSEST),
})


def round_vertex_family(name):
    if not isinstance(name, str) or name not in ROUND_VERTEX_FAMILIES:
        raise ValueError('Choose a supported round face family for the solid vertex projection.')
    return ROUND_VERTEX_FAMILIES[name]


def round_vertex_family_for_face(face):
    matches = []
    for name, family in ROUND_VERTEX_FAMILIES.items():
        if family.recipe.face_kind != face.geom_type:
            continue
        try:
            family.validate_face(face)
        except (ValueError, RuntimeError):
            continue
        matches.append(name)
    return matches[0] if len(matches) == 1 else None


def curved_vertex_link_family(link):
    family = round_vertex_family(link.get(ROUND_VERTEX_FAMILY))
    if link.get('direction_mode') != family.mode:
        raise ValueError('The solid vertex projection does not match the saved surface family.')
    return family


def validate_round_vertex_face(link, face):
    family = curved_vertex_link_family(link)
    if family.mode == CHAMFERED_RATIONAL_BSPLINE_VERTEX_CLOSEST:
        expected = link[CHAMFERED_BSPLINE_POINT_TRIM]
    elif family.mode == OPENED_CHAMFERED_BSPLINE_VERTEX_CLOSEST:
        expected = link[OPENED_CHAMFERED_BSPLINE_TRIM]
    elif family.mode == MULTI_OPENED_RECTANGULAR_BSPLINE_VERTEX_CLOSEST:
        expected = link.get(MULTI_RECTANGULAR_BSPLINE_OPENINGS)
    else:
        expected = link.get(TOROIDAL_POINT_REGION)
    return family.validate_face(face,expected)
