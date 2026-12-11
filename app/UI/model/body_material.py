"""Physical material assignments keyed only by unambiguous parametric lineage."""

from UI.model.mass_properties import validated_density


def validate_body_material(material):
    if not isinstance(material, dict) or set(material) != {'name', 'density_kg_m3'}:
        raise ValueError('Invalid physical material.')
    name = material['name']
    if (not isinstance(name, str) or not name.strip() or len(name.strip()) > 80
            or not all(char.isprintable() for char in name)):
        raise ValueError('Enter a material name of up to 80 characters.')
    return {'name': name.strip(), 'density_kg_m3': validated_density(material['density_kg_m3'])}


def validate_body_materials(data):
    if not isinstance(data, dict) or len(data) > 1024:
        raise ValueError('Invalid physical material assignments.')
    materials = {}
    for body, material in data.items():
        if (not isinstance(body, str) or not body.strip() or len(body) > 4096
                or not all(char.isprintable() for char in body)):
            raise ValueError('Invalid physical material body identity.')
        materials[body] = validate_body_material(material)
    return materials


def material_for_body(materials, names, index):
    name = names[index] if type(index) is int and 0 <= index < len(names) else None
    if name and names.count(name) == 1 and name in materials:
        return materials[name].copy()
    return None


def edit_body_materials(materials, names, indices, material):
    indices = set(indices)
    if not indices:
        raise ValueError('Select at least one solid body.')
    if any(type(index) is not int or not 0 <= index < len(names)
           or not names[index] or names.count(names[index]) != 1 for index in indices):
        raise ValueError('Physical Material requires parametric bodies with unique identities.')
    output = dict(materials)
    if material is not None:
        material = validate_body_material(material)
    for index in indices:
        if material is None:
            output.pop(names[index], None)
        else:
            output[names[index]] = material
    return validate_body_materials(output)
