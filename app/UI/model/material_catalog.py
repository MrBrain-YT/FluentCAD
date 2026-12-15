"""Nominal density presets for local mass estimates, not alloy or grade data."""
from dataclasses import dataclass
import unicodedata

from UI.model.body_material import validate_body_material


@dataclass(frozen=True)
class MaterialPreset:
    name: str
    family: str
    density: float
    nist_index: int

    @property
    def source(self):
        return f'https://physics.nist.gov/cgi-bin/Star/compos.pl?matno={self.nist_index:03d}'

    def assignment(self):
        return {'name': self.name, 'density_kg_m3': float(self.density)}


REFERENCE_MATERIALS = (
    MaterialPreset('Aluminum (element)', 'Elements', 2698.9, 13),
    MaterialPreset('Titanium (element)', 'Elements', 4540., 22),
    MaterialPreset('Iron (element)', 'Elements', 7874., 26),
    MaterialPreset('Copper (element)', 'Elements', 8960., 29),
    MaterialPreset('Zinc (element)', 'Elements', 7133., 30),
    MaterialPreset('Polyethylene (PE)', 'Polymers', 940., 221),
    MaterialPreset('Acrylic (PMMA)', 'Polymers', 1190., 223),
    MaterialPreset('Polypropylene (PP)', 'Polymers', 900., 225),
)
MAX_LOCAL_MATERIALS = 64
MAX_MATERIAL_NAME = 80


def material_name_key(name):
    return unicodedata.normalize('NFKC', name).casefold()


def validate_material_catalog(value):
    if not isinstance(value, list) or len(value) > MAX_LOCAL_MATERIALS:
        raise ValueError('The local material library is invalid or full.')
    result, names = [], set()
    for row in value:
        material = validate_body_material(row)
        key = material_name_key(material['name'])
        if key in names:
            raise ValueError('A local material already has that name.')
        names.add(key)
        result.append(material)
    return result


def edit_catalog(entries, material, *, replace=None):
    data = [item.copy() for item in entries]
    if replace is None:
        data.append(material)
    else:
        token = material_name_key(replace)
        index = next((i for i, entry in enumerate(data) if material_name_key(entry['name']) == token), None)
        if index is None:
            raise ValueError('That local material no longer exists.')
        data[index] = material
    return validate_material_catalog(data)


def remove_catalog_material(entries, name):
    token = material_name_key(name)
    return validate_material_catalog([row for row in entries if material_name_key(row['name']) != token])


def duplicate_material_name(entries, base, suffix=' copy'):
    names = {material_name_key(entry['name']) for entry in entries}
    for count in range(len(names) + 1):
        ending = suffix + (f' {count + 1}' if count else '')
        candidate = base[:MAX_MATERIAL_NAME - len(ending)].rstrip() + ending
        if material_name_key(candidate) not in names:
            return candidate
    raise ValueError('Could not choose a unique material name.')
