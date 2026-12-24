"""One exact sheet-metal base flange from a saved closed sketch region."""

from dataclasses import dataclass
import math

import build123d as cad

from UI.model.solid_operations import combine_solid
from UI.model.sheet_bend_relief import RELIEF_DEPTH,RELIEF_MODE,RELIEF_WIDTH
from UI.model.surface_body import patch_planar_profile


BASE_FLANGE_KIND = 'sheet_base_flange'
RULE_BEND_RELIEF='bend_relief'
RULE_BEND_RELIEF_ARCHIVE=610
_RELIEF_DIMENSION_ERROR='Default relief width and depth must be between 0.00001 and 10000 mm.'
# Nominal examples, not recommendations for a fabrication job.
SHEET_RULE_PRESETS = (
    ('Steel · 1 mm', 1.),
    ('Aluminum · 1.5 mm', 1.5),
    ('Stainless steel · 2 mm', 2.),
    ('Custom sheet', 1.),
)
SHEET_ORIENTATIONS = ('normal', 'reverse', 'center')


@dataclass(frozen=True)
class SheetReliefRecipe:
    mode: str
    width: str | float
    depth: str | float

    @classmethod
    def load(cls,data):
        if not isinstance(data,dict) or set(data)!={'mode','width','depth'} or data['mode'] not in ('straight','rounded'):
            raise ValueError('Choose a straight or rounded default bend relief with width and depth.')
        for value in (data['width'],data['depth']):
            if (type(value) not in (int,float,str)
                    or type(value) is str and (not value.strip() or len(value)>256 or not value.isprintable())
                    or type(value) in (int,float) and not 1.e-5<=value<=10000.):
                raise ValueError(_RELIEF_DIMENSION_ERROR)
        return cls(data['mode'],data['width'],data['depth'])

    def data(self):
        return {'mode':self.mode,'width':self.width,'depth':self.depth}

    def check_lengths(self,number):
        if any(not 1.e-5<=number(value)<=10000. for value in (self.width,self.depth)):
            raise ValueError(_RELIEF_DIMENSION_ERROR)

    def edge_defaults(self):
        values={RELIEF_WIDTH:self.width,RELIEF_DEPTH:self.depth}
        if self.mode=='rounded':
            values[RELIEF_MODE]=self.mode
        return values


@dataclass(frozen=True)
class SheetRule:
    name: str
    thickness: str | float
    bend_radius: str | float | None = None
    k_factor: float | None = None
    relief: SheetReliefRecipe | None = None

    @classmethod
    def load(cls, data):
        required = {'name', 'thickness'}
        if not isinstance(data, dict) or not required <= data.keys() <= required | {'bend_radius','k_factor',RULE_BEND_RELIEF}:
            raise ValueError('A sheet metal rule needs a name and a thickness.')
        name, thickness = data['name'], data['thickness']
        if (not isinstance(name, str) or not name.strip() or len(name) > 80
                or any(not character.isprintable() for character in name)):
            raise ValueError('Enter a printable sheet metal rule name of up to 80 characters.')
        if (type(thickness) not in (int, float, str) or
                isinstance(thickness, str) and (not thickness.strip() or len(thickness) > 256)):
            raise ValueError('Enter a sheet thickness or a document expression.')
        radius, factor = data.get('bend_radius'), data.get('k_factor')
        if 'bend_radius' in data and (
                type(radius) not in (int, float, str)
                or isinstance(radius, str) and (not radius.strip() or len(radius) > 256)
                or type(radius) in (int, float) and not 1.e-5 <= radius <= 10000.):
            raise ValueError('Enter a default bend radius between 0.00001 and 10000 mm.')
        if 'k_factor' in data and (type(factor) not in (int, float) or not 0. <= factor <= 1.):
            raise ValueError('K-factor must be between 0 and 1.')
        relief=SheetReliefRecipe.load(data[RULE_BEND_RELIEF]) if RULE_BEND_RELIEF in data else None
        return cls(name.strip(),thickness,radius,float(factor) if factor is not None else None,relief)

    def data(self):
        data = {'name': self.name, 'thickness': self.thickness}
        if self.bend_radius is not None:
            data['bend_radius'] = self.bend_radius
        if self.k_factor is not None:
            data['k_factor'] = self.k_factor
        if self.relief is not None:
            data[RULE_BEND_RELIEF]=self.relief.data()
        return data


def sheet_rule_flange_defaults(data,*,include_relief=True):
    rule=SheetRule.load(data)
    initial={'radius':rule.bend_radius} if rule.bend_radius is not None else {}
    if include_relief and rule.relief is not None:
        initial.update(rule.relief.edge_defaults())
    return initial


def earlier_sheet_rules(graph,step=None):
    """Reusable independent snapshots from evaluated Base Flanges before this edit."""
    prefix=graph.features if step is None else graph.features[:step]
    rules=[]
    for number,feature in enumerate(prefix,1):
        if feature.kind!=BASE_FLANGE_KIND or feature.suppressed or feature.id not in graph.results:
            continue
        rule=SheetRule.load(feature.parameters['rule']).data()
        rules.append((feature.id,number,feature.name,rule))
    return tuple(reversed(rules))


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
    rule = settings['rule']
    if 'bend_radius' in rule and not 1.e-5 <= number(rule['bend_radius']) <= 10000.:
        raise ValueError('Enter a default bend radius between 0.00001 and 10000 mm.')
    if RULE_BEND_RELIEF in rule:
        SheetReliefRecipe.load(rule[RULE_BEND_RELIEF]).check_lengths(number)
    thickness = number(rule['thickness'])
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
