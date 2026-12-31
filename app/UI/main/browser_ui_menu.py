"""Presentation of the Browser's existing command actions."""

from PySide6 import QtWidgets

from UI.main.icons import tool_icon


_GROUP_ICONS = {
    'Component selection': 'combine',
    'Component placement': 'user_coordinate_system',
    'Copy and pattern': 'combine',
    'Appearance and material': 'appearance',
    'External reference': 'external_component',
    'Assembly references': 'user_coordinate_system',
    'Component ownership': 'folder',
    'Derived geometry': 'derive_solid',
    'Surface boundaries': 'plane',
    'Patch and stitch': 'plane',
    'Offset and extend': 'plane',
}


def section(action, name):
    action.setProperty('browserSection', name)


def surface_section(verb):
    if verb.startswith(('trim', 'untrim', 'split', 'restore', 'projected_split', 'divide_', 'torus_sector')):
        return 'Surface boundaries'
    if verb.startswith(('sew', 'stitch', 'closed_stitch', 'unstitch')) or verb.endswith('_patch'):
        return 'Patch and stitch'
    if verb.startswith(('offset', 'extend', 'axial_', 'bezier_continuation', 'polygonal_spline_range')):
        return 'Offset and extend'
    if verb in ('rect_pattern', 'mirror_surface', 'copy_form_charts', 'copy_form_shell', 'extract_spans'):
        return 'Copy and pattern'
    return 'primary'


def style_menu(menu):
    menu.setObjectName('browserContextMenu')
    menu.setToolTipsVisible(True)


def organize_menu(menu, translate):
    """Keep action ownership, enabled state, checked groups and signal connections intact."""
    actions = menu.actions()
    if any(action.property('browserSection') for action in actions):
        groups = {}
        for action in actions:
            menu.removeAction(action)
            if not action.isSeparator():
                groups.setdefault(action.property('browserSection') or 'primary', []).append(action)
        primary = groups.pop('primary', [])
        properties = groups.pop('properties', [])
        destructive = groups.pop('destructive', [])
        menu.addActions(primary)
        if groups and primary:
            menu.addSeparator()
        for name, members in groups.items():
            if len(members) == 1:
                menu.addAction(members[0])
            else:
                submenu = QtWidgets.QMenu(translate(name), menu)
                submenu.setIcon(tool_icon(_GROUP_ICONS[name]))
                submenu.addActions(members)
                menu.addMenu(submenu)
        if properties:
            menu.addSeparator()
            menu.addActions(properties)
        if destructive:
            menu.addSeparator()
            menu.addActions(destructive)
    style_menu(menu)
    for submenu in menu.findChildren(QtWidgets.QMenu):
        style_menu(submenu)
    return menu
