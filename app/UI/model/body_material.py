"""Physical material assignments keyed only by unambiguous parametric lineage."""

from UI.model.mass_properties import validated_density


def validate_body_material(material):
    required = {'name', 'density_kg_m3'}
    if not isinstance(material, dict) or not required <= set(material) <= required | {'base_color'}:
        raise ValueError('Invalid physical material.')
    name = material['name']
    if (not isinstance(name, str) or not name.strip() or len(name.strip()) > 80
            or not all(char.isprintable() for char in name)):
        raise ValueError('Enter a material name of up to 80 characters.')
    assigned = {'name': name.strip(), 'density_kg_m3': validated_density(material['density_kg_m3'])}
    if 'base_color' in material:
        color = material['base_color']
        if (not isinstance(color, str) or len(color) != 7 or not color.startswith('#')
                or any(ch not in '0123456789abcdefABCDEF' for ch in color[1:])):
            raise ValueError('Enter an optional base color as #RRGGBB.')
        assigned['base_color'] = color.lower()
    return assigned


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

def has_material_base_color(graph_records):
    """Detect authored colors in live, draft, history and cached source records."""
    def colored(material):
        return isinstance(material, dict) and 'base_color' in material

    for graph in graph_records:
        if not isinstance(graph, dict):
            continue
        direct = graph.get('body_materials')
        if isinstance(direct, dict) and any(colored(material) for material in direct.values()):
            return True
        if not isinstance(graph.get('features'), list):
            continue
        for step in graph['features']:
            args = step.get('parameters') if isinstance(step, dict) else None
            members = args.get('members') if isinstance(args, dict) else None
            if isinstance(members, list) and any(isinstance(item, dict) and colored(item.get('material'))
                                                 for item in members):
                return True
    return False
