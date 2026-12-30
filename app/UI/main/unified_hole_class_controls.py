"""Class and reference controls shared by Thread, Hole and Timeline."""
from PySide6 import QtCore, QtWidgets

from UI.model.thread_library import thread_definition, unified_thread_class_options
from UI.model.thread_classes import CLASS_PROFILE, CLASS_PROFILE_V1, class_options, class_profile
from UI.model.unified_internal_classes import available_unified_internal_classes, unified_internal_class


UNIFIED_SERIES_LABEL = 'UNC / UNF / UNEF'


class ThreadProfileSelector(QtWidgets.QComboBox):
    """Keep edits and explicit choices stable across model/annotation changes."""
    def __init__(self, form, changed, saved=None):
        super().__init__()
        self.setObjectName('threadClassProfile')
        self.addItem('ISO 965 / ASME B1.1', CLASS_PROFILE_V1)
        self.addItem('FluentCAD ≤ B71', None)
        self.fixed = bool(saved and saved.get('tolerance'))
        if self.fixed:
            self.setCurrentIndex(0 if saved.get(CLASS_PROFILE) == CLASS_PROFILE_V1 else 1)
        self.currentIndexChanged.connect(self._select)
        self.activated.connect(self._select)
        self.currentIndexChanged.connect(changed)
        form.addRow('Profile', self)

    def _select(self):
        self.fixed = True

    def refresh(self, standard, modeled, tolerance=None, *, designation=None):
        if not self.fixed:
            # Preserve B72's cosmetic default only where B71 actually had
            # class records. New designations use the current profile.
            legacy = (standard == 'unified_inch' and not modeled
                      and (designation is None or bool(available_unified_internal_classes(designation))))
            with QtCore.QSignalBlocker(self):
                self.setCurrentIndex(1 if legacy else 0)
            # Hiding a modeled groove after choosing its class must not
            # silently substitute NBS limits on the same stock.
            if standard == 'unified_inch' and not legacy and tolerance is not None:
                self.fixed = True
        return self.currentData()


def describe_class_profile(standard, designation, tag, internal, translate=str, stock=None):
    if tag is None:
        return translate('Basic profile; no tolerance class')
    try:
        spec = class_profile(standard, designation, tag, internal)
    except ValueError as exc:
        return translate(str(exc))
    crest = spec.target_crest
    if stock is not None:
        try:
            crest = spec.crest_for_stock(stock, thread_definition(standard, designation).diameter)
        except ValueError:
            pass  # The preview reports the incompatible stock separately.
    a, b, c = ('D₁', 'D₂', 'D') if internal else ('d', 'd₂', 'd₃')
    return (f'{tag} · {a} {crest:.4f} ({spec.crest_minimum:.4f}–{spec.crest_maximum:.4f}) mm\n'
            f'{b} {spec.target_pitch:.4f} ({spec.pitch_minimum:.4f}–{spec.pitch_maximum:.4f}) mm'
            f' · {c} {spec.target_root:.4f} mm')


def refresh_class_field(field, standard, designation, internal, recipe, *, selected=None, translate=str):
    classes = class_options(standard, designation, internal)
    if recipe is None and classes:
        if standard == 'iso_metric':
            classes = thread_definition(standard, designation).legacy_classes(internal)
        else:
            classes = unified_thread_class_options(designation, internal=internal)
    previous = field.currentData() if selected is None else selected
    invalid = previous is not None and previous not in classes and isinstance(previous, str)
    if invalid:
        classes = (*classes, previous)
    tag = refresh_unified_thread_choices(field, classes, selected=previous, translate=translate)
    for i in range(1, field.count()):
        field.model().item(i).setEnabled(not invalid or field.itemData(i) != previous)
    return tag


def refresh_hole_class(field, standard, designation, recipe, label, translate=str, *, selected=None):
    tag = refresh_class_field(field, standard, designation, True, recipe, selected=selected, translate=translate)
    if recipe is not None:
        label.setText(describe_class_profile(standard, designation, tag, True, translate))
    elif tag is not None and not field.model().item(field.currentIndex()).isEnabled():
        label.setText(translate('This class does not match the selected face and designation.'))
    elif standard == 'unified_inch':
        label.setText(describe_unified_hole_class(designation, tag, translate))
    else:
        label.clear()
    return tag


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
