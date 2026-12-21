"""Serialized camera and display state for a FluentCAD document."""
import math

from UI.model.appearance_palette import validate_appearance_links, validate_appearance_palette
from UI.model.body_appearance import validate_body_appearances
from UI.model.component_opacity import validate_component_opacities
from UI.model.component_origin_frame import validate_component_origins
from UI.model.face_appearance import validate_face_appearances
from UI.model.display_styles import DISPLAY_MODES
from UI.model.canvas_environment import validate_canvas_environment
from UI.model.layout_grid import validate_layout_grid, validate_snap_increment
from UI.model.object_visibility import validate_hidden_categories
from UI.model.modeling_orientation import DEFAULT_MODELING_ORIENTATION, validate_cube_front, validate_modeling_orientation
from UI.model.incremental_move import DEFAULT_MOVE_INCREMENTS, validate_move_increments
from UI.model.section_analysis import SectionBook
from UI.model.shell_region_bookmark import SHELL_REGION_SET_KIND, ShellRegionBookmark
from UI.model.mass_analysis import MassBook
from UI.model.surface_analysis import SurfaceBook
from UI.model.surface_body import validate_hidden_surface_bodies


def validate_camera(data):
    if not isinstance(data, dict) or set(data) != {'position', 'focal', 'up', 'parallel', 'scale', 'angle'}:
        raise ValueError('Invalid saved camera.')
    result = {}
    for key in ('position', 'focal', 'up'):
        values = data[key]
        if (not isinstance(values, list) or len(values) != 3
                or any(type(value) not in (int, float) or not math.isfinite(value) for value in values)):
            raise ValueError('Invalid saved camera coordinates.')
        result[key] = [float(value) for value in values]
    if math.dist(result['position'], result['focal']) <= 1.e-9 or math.hypot(*result['up']) <= 1.e-9:
        raise ValueError('Invalid saved camera direction.')
    if type(data['parallel']) is not bool:
        raise ValueError('Invalid saved camera projection.')
    result['parallel'] = data['parallel']
    for key, maximum in (('scale', 1.e12), ('angle', 179.)):
        value = data[key]
        if type(value) not in (int, float) or not math.isfinite(value) or not 1.e-10 < value <= maximum:
            raise ValueError('Invalid saved camera scale or angle.')
        result[key] = float(value)
    return result


def validate_named_view_state(value):
    keys = {'display', 'grid', 'layout_grid', 'hybrid'}
    if not isinstance(value, dict) or set(value) not in (keys, keys | {'viewports'}):
        raise ValueError('Invalid named view display settings.')
    if (not isinstance(value['display'], str) or value['display'] not in DISPLAY_MODES
            or type(value['grid']) is not bool or type(value['hybrid']) is not bool
            or not isinstance(value['layout_grid'], dict)):
        raise ValueError('Invalid named view display settings.')
    result = {'display': value['display'], 'grid': value['grid'],
              'layout_grid': validate_layout_grid(value['layout_grid']), 'hybrid': value['hybrid']}
    if 'viewports' in value:
        from UI.model.viewport_layout import validate_viewport_settings

        layout = validate_viewport_settings(value['viewports'])
        if not layout:
            raise ValueError('Invalid named view viewport layout.')
        result['viewports'] = layout
    return result


def validate_named_view(value):
    if isinstance(value, dict) and 'camera' in value:
        if set(value) != {'camera', 'view_state'}:
            raise ValueError('Invalid named view record.')
        camera = validate_camera(value['camera'])
        state = validate_named_view_state(value['view_state'])
        if layout := state.get('viewports'):
            # Updating a saved camera keeps the other three pane poses.
            layout['poses'][layout['active']] = validate_camera(camera)
        return {'camera': camera, 'view_state': state}
    return validate_camera(value)


def validate_document_view(value):
    if value is None:
        return {}
    if not isinstance(value, dict) or set(value) - {'camera', 'home', 'home_fit', 'named', 'display', 'environment', 'ground_plane', 'ground_shadow', 'ground_reflection', 'projection', 'expanded', 'grid', 'layout_grid', 'sketch_snap_mm', 'body_appearances', 'face_appearances', 'appearance_palette', 'timeline_groups', 'axes', 'sets', 'hidden_categories', 'viewports', 'move_increments', 'grid_lock_mm', 'section_analyses', 'mass_analyses', 'surface_analyses', 'hidden_surface_bodies', 'modeling_orientation', 'cube_front', 'component_opacities', 'component_origins'}:
        raise ValueError('Invalid document view settings.')
    result = {}
    if 'modeling_orientation' in value:
        orientation = validate_modeling_orientation(value['modeling_orientation'])
        if orientation != DEFAULT_MODELING_ORIENTATION:
            result['modeling_orientation'] = orientation
    if 'cube_front' in value and (front := validate_cube_front(value['cube_front'])):
        result['cube_front'] = front
    for key in ('camera', 'home'):
        if key in value and value[key] is not None:
            result[key] = validate_camera(value[key])
    home_fit = value.get('home_fit', False)
    if type(home_fit) is not bool or home_fit and 'home' not in result:
        raise ValueError('Invalid Home view fit setting.')
    if home_fit:
        result['home_fit'] = True
    named = value.get('named', {})
    if (not isinstance(named, dict) or len(named) > 100 or
            any(not isinstance(name, str) or not name.strip() or len(name) > 80 for name in named)):
        raise ValueError('Invalid named views.')
    result['named'] = {name: validate_named_view(pose) for name, pose in named.items()}
    display = value.get('display', 'shaded')
    if display not in DISPLAY_MODES:
        raise ValueError('Invalid viewport display style.')
    result['display'] = display
    if 'environment' in value:
        environment = validate_canvas_environment(value['environment'])
        if environment != 'theme':
            result['environment'] = environment
    for key in ('ground_plane', 'ground_shadow', 'ground_reflection'):
        ground = value.get(key, False)
        if type(ground) is not bool:
            raise ValueError(f'Invalid viewport {key.replace("_", " ")} setting.')
        if ground:
            result[key] = True
    if 'projection' in value:
        if value['projection'] != 'orthofaces':
            raise ValueError('Invalid hybrid camera projection mode.')
        result['projection'] = 'orthofaces'
    hidden = validate_hidden_categories(value.get('hidden_categories', []))
    if hidden:
        result['hidden_categories'] = hidden
    if 'viewports' in value:
        from UI.model.viewport_layout import validate_viewport_settings
        if viewports := validate_viewport_settings(value['viewports']):
            result['viewports'] = viewports
    if 'section_analyses' in value:
        sections = SectionBook.load(value['section_analyses'])
        if sections.entries:
            result['section_analyses'] = sections.serialize()
    if 'mass_analyses' in value:
        mass_analyses = MassBook.load(value['mass_analyses'])
        if mass_analyses.entries:
            result['mass_analyses'] = mass_analyses.serialize()
    if 'surface_analyses' in value:
        surfaces = SurfaceBook.load(value['surface_analyses'])
        if surfaces.entries:
            result['surface_analyses'] = surfaces.serialize()
    if 'hidden_surface_bodies' in value:
        if hidden_surfaces := validate_hidden_surface_bodies(value['hidden_surface_bodies']):
            result['hidden_surface_bodies'] = hidden_surfaces
    expanded = value.get('expanded', [])
    if not isinstance(expanded, list) or any(not isinstance(name, str) or len(name) > 80 for name in expanded):
        raise ValueError('Invalid project tree state.')
    result['expanded'] = list(dict.fromkeys(expanded))[:32]
    grid = value.get('grid', False)
    if type(grid) is not bool:
        raise ValueError('Invalid viewport grid state.')
    result['grid'] = grid
    if 'layout_grid' in value:
        result['layout_grid'] = validate_layout_grid(value['layout_grid'])
    if 'move_increments' in value:
        move_increments = validate_move_increments(value['move_increments'])
        if move_increments != DEFAULT_MOVE_INCREMENTS:
            result['move_increments'] = move_increments
    if 'grid_lock_mm' in value:
        locked = validate_snap_increment(value['grid_lock_mm'])
        if locked is not None:
            result['grid_lock_mm'] = locked
    if 'sketch_snap_mm' in value:
        increment = validate_snap_increment(value['sketch_snap_mm'])
        if increment is not None:
            result['sketch_snap_mm'] = increment
    if 'component_origins' in value:
        origins = validate_component_origins(value['component_origins'])
        if origins:
            result['component_origins'] = origins
    if 'component_opacities' in value:
        opacities = validate_component_opacities(value['component_opacities'])
        if opacities:
            result['component_opacities'] = opacities
    if 'body_appearances' in value:
        appearances = validate_body_appearances(value['body_appearances'])
        if appearances:
            result['body_appearances'] = appearances
    if 'face_appearances' in value:
        faces = validate_face_appearances(value['face_appearances'])
        if faces:
            result['face_appearances'] = faces
    if 'appearance_palette' in value:
        palette = validate_appearance_palette(value['appearance_palette'])
        if palette:
            result['appearance_palette'] = palette
    validate_appearance_links(result.get('appearance_palette', []), result.get('body_appearances', []),
                              result.get('face_appearances', []))
    axes = value.get('axes', True)
    if type(axes) is not bool:
        raise ValueError('Invalid viewport axes state.')
    result['axes'] = axes
    groups = value.get('timeline_groups', [])
    if not isinstance(groups, list) or len(groups) > 100:
        raise ValueError('Invalid timeline groups.')
    seen = set()
    result['timeline_groups'] = []
    for group in groups:
        if not isinstance(group, dict) or set(group) != {'name', 'features', 'collapsed'}:
            raise ValueError('Invalid timeline group.')
        name, ids, collapsed = group['name'], group['features'], group['collapsed']
        if (not isinstance(name, str) or not name.strip() or len(name) > 80 or type(collapsed) is not bool
                or not isinstance(ids, list) or not 1 <= len(ids) <= 1000
                or any(not isinstance(key, str) or not key or len(key) > 128 for key in ids)
                or len(set(ids)) != len(ids) or set(ids) & seen):
            raise ValueError('Invalid timeline group contents.')
        seen.update(ids)
        result['timeline_groups'].append({'name': name, 'features': ids.copy(), 'collapsed': collapsed})
    sets = value.get('sets', {})
    if not isinstance(sets, dict) or len(sets) > 100:
        raise ValueError('Invalid selection sets.')
    result['sets'] = {}
    for name, entries in sets.items():
        if not isinstance(name, str) or not name.strip() or len(name) > 80 or not isinstance(entries, list) or len(entries) > 1000:
            raise ValueError('Invalid selection set.')
        keys = []
        for entry in entries:
            if not isinstance(entry, list) or len(entry) != 2 or not isinstance(entry[0], str):
                raise ValueError('Invalid object in selection set.')
            kind, reference = entry
            if kind == SHELL_REGION_SET_KIND:
                if len(entries) != 1:
                    raise ValueError('A shell region selection set cannot include unrelated objects.')
                keys.append([kind, ShellRegionBookmark.from_payload(reference).to_payload()])
            else:
                if type(reference) not in (int, str) or len(str(reference)) > 180:
                    raise ValueError('Invalid object in selection set.')
                keys.append(entry.copy())
        result['sets'][name] = keys
    return result
