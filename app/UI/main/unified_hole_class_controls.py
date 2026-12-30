"""Common class picker and transparent limits for cosmetic Unified Hole."""
from PySide6 import QtCore

from UI.model.thread_library import thread_definition
from UI.model.unified_internal_classes import available_unified_internal_classes, unified_internal_class


def refresh_unified_hole_classes(field, designation, *, selected=None, translate=str):
    return refresh_unified_thread_choices(field, available_unified_internal_classes(designation),
                                          selected=selected, translate=translate)


def refresh_unified_thread_choices(field, classes, *, selected=None, translate=str):
    options = (None, *classes)
    old_options = tuple(field.itemData(i) for i in range(field.count()))
    value = field.currentData() if selected is None else selected
    with QtCore.QSignalBlocker(field):
        if options != old_options:
            field.clear()
            for item in options:
                field.addItem(translate('Basic profile') if item is None else item, item)
        else:
            field.setItemText(0, translate('Basic profile'))
        field.setCurrentIndex(options.index(value) if value in options else 0)
    field.setEnabled(len(options) > 1)
    return field.currentData()


def unified_reference_details(designation, reference, translate=str):
    text = translate('{publication}, table {table}, p. {page}.').format(
        publication=translate(reference.publication), table=reference.table, page=reference.printed_page)
    if reference.nominal_engagement:
        size = thread_definition('unified_inch', designation).diameter
        text += ' ' + translate('Historical 1949 limits for nominal-diameter engagement ({length:.3f} mm).').format(
            length=size)
    if reference.provisional_minor_limits:
        text += ' ' + translate('This edition notes a pending revision of the 1B and 2B minor diameter limits.')
    if reference.uncoated_external_limits:
        text += ' ' + translate('Uncoated 2A limits; additive finishes have other limits.')
    if reference.three_place_minor_limits:
        text += ' ' + translate('Minor diameter limits are printed to three decimal places in inches.')
    return text


def describe_unified_hole_class(designation, tolerance, translate=str):
    if tolerance is None:
        return translate('Basic profile; no tolerance class')
    limits = unified_internal_class(designation, tolerance)
    profile = translate('Pitch diameter {low:.3f}–{high:.3f} mm. Cosmetic only; not gauge-certified.').format(
        low=limits.pitch_minimum, high=limits.pitch_maximum)
    return profile + ' ' + unified_reference_details(designation, limits.reference, translate)
