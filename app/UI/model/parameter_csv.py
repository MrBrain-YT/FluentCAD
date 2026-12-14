"""Bounded CSV interchange for document user parameters, not Timeline fields."""
import csv
from dataclasses import dataclass
import io
import keyword
from pathlib import Path
import re
import unicodedata

from UI.model.document_units import LENGTH_UNITS
from UI.model.expressions import expression_dependencies, has_mixed_implicit_addends, model_expression
from UI.model.feature_graph import resolve_parameters
from UI.model.parameter_annotations import COMMENT_LIMIT, ParameterExpressions
from UI.model.text_user_parameters import split_user_parameters, text_parameter_value


HEADER = ('Name', 'Unit', 'Expression', 'Value', 'Comments', 'Favorite')
MAX_BYTES = 1024 * 1024
MAX_PARAMETERS = 1000
_NAME = re.compile(r'[A-Za-z][A-Za-z0-9_]{0,63}\Z')
_NUMBER = re.compile(r'[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?\Z')
_UNIT_TYPES = {unit: (1, 0) for unit in LENGTH_UNITS}
_UNIT_TYPES.update({'deg': (0, 1), 'rad': (0, 1), 'unitless': (0, 0)})
_LEGACY_UNITS = {'', 'model units'}
_TRUE = {'true', '1'}
_FALSE = {'false', '0', ''}
_DANGEROUS = frozenset('=+-@')


@dataclass(frozen=True)
class CsvParameter:
    name: str
    unit: str
    expression: str
    comment: str
    favorite: bool
    line: int


def _csv_guard_needed(text, *, numeric=False):
    if not text:
        return False
    if text.startswith("'"):
        return True
    if numeric and _NUMBER.fullmatch(text):
        return False
    if text[0] in '\t\r\n':
        return True
    for char in unicodedata.normalize('NFKC', text):
        if not char.isspace() and unicodedata.category(char) not in ('Cf', 'Cc'):
            return char in _DANGEROUS
    return False


def _csv_encode(text, *, numeric=False):
    """Escape spreadsheet formulas without discarding the CAD expression."""
    return "'" + text if _csv_guard_needed(text, numeric=numeric) else text


def _csv_decode(text, *, numeric=False):
    if text.startswith("'") and _csv_guard_needed(text[1:], numeric=numeric):
        return text[1:]
    return text


def _name(name, line):
    if not _NAME.fullmatch(name) or keyword.iskeyword(name):
        raise ValueError(f'Row {line}: invalid user parameter name {name!r}.')
    return name


def _normalize_unit(unit, line):
    unit = unit.strip().lower()
    if unit in ('no unit', 'nounit'):
        unit = 'unitless'
    if unit == '°':
        unit = 'deg'
    if unit not in _UNIT_TYPES and unit not in _LEGACY_UNITS and unit != 'text':
        raise ValueError(f'Row {line}: unsupported unit {unit!r}.')
    return unit


def read_parameter_csv(source):
    """Read a local file exactly once and cap work before JSON/CAD evaluation."""
    with Path(source).open('rb') as file:
        payload = file.read(MAX_BYTES + 1)
    return parse_parameter_csv(payload)


def parse_parameter_csv(payload):
    if not isinstance(payload, bytes) or len(payload) > MAX_BYTES:
        raise ValueError('Parameter CSV exceeds 1 MiB.')
    try:
        text = payload.decode('utf-8-sig')
    except UnicodeDecodeError as exc:
        raise ValueError('Parameter CSV must be UTF-8.') from exc
    if '\x00' in text:
        raise ValueError('Parameter CSV contains a null character.')
    reader = csv.reader(io.StringIO(text, newline=''), strict=True)
    try:
        heading = next(reader, ())
        if tuple(item.strip().casefold() for item in heading) != tuple(item.casefold() for item in HEADER):
            raise ValueError('Expected CSV columns: ' + ', '.join(HEADER) + '.')
        names, rows = set(), []
        for cells in reader:
            line = reader.line_num
            if not cells or all(not cell.strip() for cell in cells):
                continue
            if len(cells) != len(HEADER) or len(rows) == MAX_PARAMETERS:
                raise ValueError(f'Row {line}: invalid column count or more than {MAX_PARAMETERS} parameters.')
            name, unit, expression, _, comment, favorite = cells
            name = _name(name.strip(), line)
            if name in names:
                raise ValueError(f'Row {line}: duplicate parameter {name}.')
            names.add(name)
            unit = _normalize_unit(unit, line)
            expression = _csv_decode(expression, numeric=unit != 'text')
            if unit != 'text':
                expression = expression.strip()
            comment = _csv_decode(comment)
            if len(comment) > COMMENT_LIMIT:
                raise ValueError(f'Row {line}: comments may contain at most {COMMENT_LIMIT} characters.')
            try:
                if unit == 'text':
                    text_parameter_value(expression)
                else:
                    expression_dependencies(expression)
            except ValueError as exc:
                raise ValueError(f'Row {line} ({name}): {exc}') from exc
            favorite = favorite.strip().lower()
            if favorite not in _TRUE | _FALSE:
                raise ValueError(f'Row {line}: Favorite must be true or false.')
            rows.append(CsvParameter(name, unit, expression, comment, favorite in _TRUE, line))
    except csv.Error as exc:
        raise ValueError(f'Invalid parameter CSV near line {reader.line_num}.') from exc
    if not rows:
        raise ValueError('The CSV has no user parameters.')
    return tuple(rows)


def merge_parameter_csv(base, rows, *, reserved_names=()):
    """Add selected rows as one plan; resolve every selected dependency together."""
    original = ParameterExpressions(base)
    expressions = dict(original)
    annotations = original.annotations
    checked = list(rows)
    reserved = set(reserved_names)
    if not checked or len(expressions) + len(checked) > MAX_PARAMETERS:
        raise ValueError(f'Select at least one row; a document may contain at most {MAX_PARAMETERS} parameters.')
    for row in checked:
        if row.name in expressions or row.name in reserved:
            raise ValueError(f'Row {row.line}: the parameter name {row.name} is already in use.')
        expression = row.expression
        if row.unit == 'text':
            expressions[row.name] = text_parameter_value(expression)
            annotations[row.name] = {'comment': row.comment, 'favorite': row.favorite}
            continue
        if row.unit in ('cm', 'm', 'in', 'ft', 'rad') and has_mixed_implicit_addends(expression):
            raise ValueError(f'Row {row.line} ({row.name}): specify the units on added or subtracted values.')
        if row.unit in _UNIT_TYPES and row.unit != 'unitless' and not model_expression(expression):
            if _NUMBER.fullmatch(expression):
                expression = f'{expression} {row.unit}'
            else:
                expression = f'({expression}) * 1 {row.unit}'
        expressions[row.name] = expression
        annotations[row.name] = {'comment': row.comment, 'favorite': row.favorite}
    candidate = ParameterExpressions(expressions, annotations)
    quantities = resolve_parameters(candidate, quantities=True)
    for row in checked:
        expected = _UNIT_TYPES.get(row.unit)
        if expected is not None and quantities[row.name].dimension != expected:
            raise ValueError(f'Row {row.line} ({row.name}): formula does not match unit {row.unit}. '
                             'Use explicit units or compatible named parameters.')
    return candidate


def encode_parameter_csv(parameters):
    """Return UTF-8 CSV sorted in the document's authored order."""
    original = ParameterExpressions(parameters)
    if not 1 <= len(original) <= MAX_PARAMETERS:
        raise ValueError(f'Export requires between 1 and {MAX_PARAMETERS} user parameters.')
    quantities = resolve_parameters(original, quantities=True)
    annotations = original.annotations
    _, text_parameters = split_user_parameters(original)
    stream = io.StringIO(newline='')
    writer = csv.writer(stream, lineterminator='\r\n', quoting=csv.QUOTE_ALL)
    writer.writerow(HEADER)
    for line, (name, expression) in enumerate(original.items(), 2):
        _name(name, line)
        if name in text_parameters:
            unit = 'text'
            show = _csv_encode(text_parameters[name])
            expression_text = show
        else:
            value = quantities[name]
            unit = '' if value.implicit else {(1, 0): 'mm', (0, 1): 'deg', (0, 0): 'unitless'}.get(value.dimension, '')
            show = repr(float(value.value))
            expression_text = _csv_encode(str(expression), numeric=True)
        info = annotations.get(name, {})
        writer.writerow((name, unit, expression_text, show,
                         _csv_encode(info.get('comment', '')), 'true' if info.get('favorite') else 'false'))
    output = stream.getvalue().encode('utf-8-sig')
    if len(output) > MAX_BYTES:
        raise ValueError('Parameter CSV exceeds 1 MiB.')
    return output
