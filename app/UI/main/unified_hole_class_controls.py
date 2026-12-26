"""Common class picker and transparent limits for cosmetic Unified Hole."""
from PySide6 import QtCore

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


def describe_unified_hole_class(designation, tolerance, translate=str):
    if tolerance is None:
        return translate('Basic profile; no tolerance class')
    limits = unified_internal_class(designation, tolerance)
    return translate('NBS 479 reference · pitch diameter {low:.3f}–{high:.3f} mm. Cosmetic only; not gauge-certified.').format(
        low=limits.pitch_minimum, high=limits.pitch_maximum)
