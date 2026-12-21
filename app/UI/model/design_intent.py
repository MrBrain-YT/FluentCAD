"""Model-level distinction between native part, assembly and hybrid designs."""

from functools import lru_cache


PART_DESIGN = 'part'
ASSEMBLY_DESIGN = 'assembly'
HYBRID_DESIGN = 'hybrid'
DESIGN_TYPES = (PART_DESIGN, ASSEMBLY_DESIGN, HYBRID_DESIGN)
DESIGN_LABELS = {
    PART_DESIGN: 'Part Design',
    ASSEMBLY_DESIGN: 'Assembly Design',
    HYBRID_DESIGN: 'Hybrid Design',
}
DESIGN_INTENT_ARCHIVE_VERSION = 309

PART_ASSEMBLY_NOTICE = 'Assembly commands are unavailable in Part Design.'
ASSEMBLY_MODEL_NOTICE = 'Model geometry in a separate Part Design and insert it into the Assembly Design.'
ASSEMBLY_LOCAL_NOTICE = 'Assembly Design uses external components. Open Hybrid Design to model internal components.'


def validate_design_intent(value):
    if not isinstance(value, str) or value not in DESIGN_TYPES:
        raise ValueError('Invalid design type.')
    return value


@lru_cache(maxsize=1)
def _component_kinds():
    from UI.model.component_contact import CONTACT_SETTINGS_KIND
    from UI.model.component_graph import (
        ASSEMBLY_JOINT_KINDS, COMPONENT_KINDS, COMPONENT_MIRROR_KIND, DETACHED_KIND,
        EXTERNAL_KIND, LINKED_KIND, REMOVE_KIND,
    )
    from UI.model.component_ground import GROUND_KIND
    from UI.model.component_pin import PIN_KIND
    from UI.model.component_placement import COMPONENT_PLACEMENT_KINDS
    from UI.model.joint_origin import JOINT_ORIGIN_KINDS
    from UI.model.motion_link import MOTION_LINK_KIND

    # These are relationships, occurrence metadata, retirement or insertion,
    # not stock-authoring operations. Their native validators still run.
    external_only = frozenset({EXTERNAL_KIND, REMOVE_KIND, PIN_KIND, GROUND_KIND, CONTACT_SETTINGS_KIND,
                               *COMPONENT_PLACEMENT_KINDS, *ASSEMBLY_JOINT_KINDS, MOTION_LINK_KIND,
                               'assembly_pose_preset', 'tangent_slider_relationship'})
    internal = frozenset({*COMPONENT_KINDS, LINKED_KIND, COMPONENT_MIRROR_KIND, DETACHED_KIND})
    reference = frozenset({'datum_plane', 'datum_axis', 'datum_point', 'construction_mirror',
                           'construction_pattern', 'remove_construction_plane', *JOINT_ORIGIN_KINDS})
    return external_only, internal, reference


def feature_design_notice(design_type, kind, parameters=None):
    if design_type == HYBRID_DESIGN:
        return None
    external, internal, reference = _component_kinds()
    if design_type == PART_DESIGN:
        # Component pattern variants introduce occurrences rather than only
        # bodies. Their kinds are shared with regular Part Design patterns.
        component_pattern = kind in ('rectangular_pattern', 'circular_pattern', 'path_pattern',
                                     'path_direction_pattern') and isinstance(parameters, dict) and (
            'component' in parameters or 'component_pattern' in parameters)
        if (kind in ('remove_objects', 'remove_selected_root_body')
                and isinstance(parameters, dict) and parameters.get('component') is None):
            return None
        return PART_ASSEMBLY_NOTICE if kind in external or kind in internal or component_pattern else None
    if kind == 'remove_objects' and isinstance(parameters, dict) and parameters.get('component') is None:
        return ASSEMBLY_MODEL_NOTICE
    if kind in internal:
        return ASSEMBLY_LOCAL_NOTICE
    return None if kind in external or kind in reference else ASSEMBLY_MODEL_NOTICE


def command_design_notice(design_type, key, workspace=None, group=None):
    """Explain blocked commands before they allocate dialogs or preview state."""
    design_type = validate_design_intent(design_type)
    if design_type == HYBRID_DESIGN or not isinstance(key, str):
        return None
    if design_type == PART_DESIGN:
        if key.startswith('joint_origin'):
            return None
        if (group == 'assemble' or key in {
                'new_component', 'components_from_bodies', 'move_to_component', 'external_component',
                'insert_external_component', 'parts_list', 'animation', 'animate_model', 'contact_settings',
        } or feature_design_notice(design_type, key)):
            return PART_ASSEMBLY_NOTICE
        return None
    if (workspace in {'sketch', 'form', 'surface', 'mesh', 'sheet_metal', 'plastic'}
            or workspace == 'solid' and group in {'create', 'modify'}
            or group == 'insert' and key != 'external_component'
            or key in {'sketch', 'parametric_new', 'parametric_add', 'parametric_convert',
                       'insert_mesh', 'insert_canvas', 'insert_svg', 'import_dxf', 'enter_form'}):
        return (ASSEMBLY_LOCAL_NOTICE if key in {'new_component', 'components_from_bodies', 'move_to_component'}
                else ASSEMBLY_MODEL_NOTICE)
    return None
