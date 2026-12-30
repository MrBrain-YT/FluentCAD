"""Neutral CADIR v11 length expressions and shared driving dimensions."""

import ast
from decimal import Decimal
from math import isclose, isfinite

from UI.model.expressions import _compile, evaluate_expression, expression_dependencies


def tag(kind, value=None, **fields):
    if value is not None:
        fields['value'] = value
    return dict(kind=kind, **fields)


def identifier(kind, index):
    # The arenas are ordered by id, independently of timeline order.
    return f'fcad:design:{kind}#{index:09d}'


def options():
    return dict(native_options={}, source_settings={})


def _number(value):
    """The neutral grammar requires the shortest decimal in ECMAScript notation."""
    value = float(value)
    if not isfinite(value):
        raise ValueError('Non-finite CADIR dimension.')
    if value == 0:
        return '0'
    if 1.e-6 <= abs(value) < 1.e21:
        return format(Decimal(repr(value)), 'f').removesuffix('.0')
    mantissa, exponent = repr(value).split('e')
    return f'{mantissa}e{int(exponent):+d}'


def _expression(raw, ids, *, negate=False):
    """Print the arithmetic subset accepted by both FluentCAD and CADIR.

    References index a per-expression table, in order of first use. Both
    operands of a sum have units. A product has one length and one scalar.
    """
    tree, literals = _compile(str(raw))
    refs = []

    def has_length(node):
        return any(isinstance(n, ast.Name) for n in ast.walk(node))

    def render(node, dimensional=True, need=0):
        precedence = 9
        if isinstance(node, ast.Name) and node.id in literals:
            literal = literals[node.id]
            if not dimensional or literal.dimension != (1, 0):
                raise ValueError(f'Expected a length in {raw!r}.')
            text = _number(literal.value) + '[mm]'
        elif isinstance(node, ast.Name) and node.id in ids and dimensional:
            ref = dict(target=tag('parameter', ids[node.id]))
            if ref not in refs:
                refs.append(ref)
            text = '$' + str(refs.index(ref))
        elif isinstance(node, ast.Constant) and type(node.value) in (float, int):
            text = _number(node.value) + ('[mm]' if dimensional else '')
        elif isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
            if isinstance(node.op, ast.UAdd):
                return render(node.operand, dimensional, need)
            precedence = 7
            text = '-' + render(node.operand, dimensional, precedence)
        elif isinstance(node, ast.BinOp) and type(node.op) in (ast.Add, ast.Sub, ast.Mult, ast.Div):
            op = {ast.Add: '+', ast.Sub: '-', ast.Mult: '*', ast.Div: '/'}[type(node.op)]
            precedence = 5 if op in '+-' else 6
            right_length = dimensional and (op in '+-' or (op == '*' and has_length(node.right)))
            left_length = dimensional and (op in '+-' or not right_length)
            left = render(node.left, left_length, precedence)
            right = render(node.right, right_length, precedence + 1)
            text = f'{left} {op} {right}'
        else:
            raise ValueError(f'Unsupported CADIR length expression {raw!r}.')
        return '(' + text + ')' if precedence < need else text

    node = tree.body
    if negate:
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
            node = node.operand
        else:
            node = ast.UnaryOp(op=ast.USub(), operand=node)
    return dict(text=render(node), refs=refs, measures=[])


class Parameters:
    def __init__(self, expressions, values):
        self.values = values
        self.records = []
        self.ids = {name: identifier('parameter', i) for i, name in enumerate(values)}
        self.names = {name.casefold() for name in values}
        self.derived = {}
        if set(expressions) != set(values) or len(self.names) != len(values):
            raise ValueError('CADIR requires distinct numeric parameter names.')
        for name, value in values.items():
            raw = expressions[name]
            self._add(name, value, _expression(raw, self.ids))

    def _add(self, name, value, expr):
        key = identifier('parameter', len(self.records))
        self.records.append(dict(
            id=key, name=name, kind=tag('quantity', dict(length=1, mass=0, angle=0, time=0)),
            unit=[dict(symbol='mm', power=1)], definition=tag('expression', tag('neutral', expr)),
            value=tag('number', value), **options()))
        return tag('parameter', key)

    def dimension(self, raw, value=None, *, shared=False):
        """Return a positive magnitude. The caller represents sign geometrically."""
        amount = evaluate_expression(str(raw), self.values, expected='length')
        if value is not None and not isclose(value, amount, rel_tol=1.e-10, abs_tol=1.e-7):
            raise ValueError(f'Inconsistent CADIR dimension {raw!r}.')
        if not expression_dependencies(str(raw)) and not shared:
            return tag('literal', abs(amount))
        expr = _expression(raw, self.ids, negate=amount < 0)
        if expr['text'] == '$0':
            return expr['refs'][0]['target']
        # A multi-region feature is expanded into a run of Extrudes. Only
        # regions from this same feature should share an anonymous literal.
        key = (expr['text'], tuple(r['target']['value'] for r in expr['refs']), shared)
        if key not in self.derived:
            i = len(self.derived) + 1
            while f'fcvalue{i}' in self.names:
                i += 1
            self.names.add(f'fcvalue{i}')
            self.derived[key] = self._add(f'FcValue{i}', abs(amount), expr)
        return self.derived[key]
