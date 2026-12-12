"""One exact sheet-metal base flange from a saved closed sketch region."""

from dataclasses import dataclass
import math

import build123d as cad

from UI.model.solid_operations import combine_solid
from UI.model.surface_body import patch_planar_profile


BASE_FLANGE_KIND = 'sheet_base_flange'
# Nominal examples, not recommendations for a fabrication job.
SHEET_RULE_PRESETS = (
    ('Steel · 1 mm', 1.),
    ('Aluminum · 1.5 mm', 1.5),
    ('Stainless steel · 2 mm', 2.),
    ('Custom sheet', 1.),
)
SHEET_ORIENTATIONS = ('normal', 'reverse', 'center')


@dataclass(frozen=True)
class SheetRule:
    name: str
    thickness: str | float

    @classmethod
    def load(cls, data):
        if not isinstance(data, dict) or set(data) != {'name', 'thickness'}:
            raise ValueError('A sheet metal rule needs a name and a thickness.')
        name, thickness = data['name'], data['thickness']
        if (not isinstance(name, str) or not name.strip() or len(name) > 80
                or any(not character.isprintable() for character in name)):
            raise ValueError('Enter a printable sheet metal rule name of up to 80 characters.')
        if (type(thickness) not in (int, float, str) or
                isinstance(thickness, str) and (not thickness.strip() or len(thickness) > 256)):
            raise ValueError('Enter a sheet thickness or a document expression.')
        return cls(name.strip(), thickness)

    def data(self):
        return {'name': self.name, 'thickness': self.thickness}


def flange_parameters(profile_key, base_id, rule, orientation):
    if (not isinstance(profile_key, str) or not profile_key or len(profile_key) > 4096
            or base_id is not None and (not isinstance(base_id, str) or not base_id)):
        raise ValueError('Invalid sheet metal profile or solid baseline.')
    if orientation not in SHEET_ORIENTATIONS:
        raise ValueError('Choose a valid sheet metal orientation.')
    return {'profile_key': profile_key, 'base_id': base_id,
            'rule': SheetRule.load(rule).data(), 'orientation': orientation}


def build_base_flange(source, args, base, number):
    if set(args) != {'profile_key', 'base_id', 'rule', 'orientation'}:
        raise ValueError('Invalid Base Flange settings.')
    settings = flange_parameters(args['profile_key'], args['base_id'], args['rule'], args['orientation'])
    thickness = number(settings['rule']['thickness'])
    if not 1e-5 <= thickness <= 1000.:
        raise ValueError('Sheet thickness must be between 0.00001 and 1000 mm.')
    # The independent exact planar profile copy is essential: OCC's prism
    # builder can attach p-curves to its input topology, so even previewing
    # cannot write new topology into the source sketch.
    profile = patch_planar_profile(source, {'profile_key': settings['profile_key']}).face
    normal = source.plane.z_dir
    orientation = settings['orientation']
    if orientation == 'center':
        profile = profile.moved(cad.Pos(*tuple(normal * (-.5 * thickness))))
    direction = -normal if orientation == 'reverse' else normal
    solid = cad.Solid.extrude(profile, direction * thickness)
    if (not solid.is_valid or len(solid.solids()) != 1
            or not math.isclose(solid.volume, profile.area * thickness, rel_tol=1.e-7, abs_tol=1.e-10)):
        raise ValueError('Base Flange could not produce one valid solid with the requested thickness.')
    return combine_solid(solid, 'new_body', base)
