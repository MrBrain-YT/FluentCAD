"""Bounded arithmetic, with explicit length and angle literals in model units."""
import ast
from dataclasses import dataclass
import math
import operator
import re

from UI.model.document_units import LENGTH_UNITS


_BINARY = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
           ast.Div: operator.truediv, ast.Pow: operator.pow}
_UNARY = {ast.UAdd: operator.pos, ast.USub: operator.neg}
_TRIG = {'sin': math.sin, 'cos': math.cos, 'tan': math.tan}
_UNITS = {name: (scale, (1, 0)) for name, scale in LENGTH_UNITS.items()}
_UNITS.update({'deg': (1., (0, 1)), '°': (1., (0, 1)), 'rad': (180. / math.pi, (0, 1))})
_SCALAR = (0, 0)
_LENGTH = (1, 0)
_ANGLE = (0, 1)
_TOKEN_PREFIX = '__fcad_quantity_'
_LITERAL = re.compile(
    r'(?<![\w.])(?P<number>(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?)'
    r'[ \t]*(?P<unit>deg|rad|mm|cm|in|ft|m|°)(?!\w)')


@dataclass(frozen=True)
class Quantity:
    value: float
    dimension: tuple[int, int] = _SCALAR
    implicit: bool = True


def _compile(expression):
    if not isinstance(expression, str) or not expression.strip() or len(expression) > 256:
        raise ValueError('Enter an arithmetic expression of at most 256 characters.')
    if _TOKEN_PREFIX in expression:
        raise ValueError('Invalid arithmetic expression.')
    literals = {}

    def replace(match):
        key = f'{_TOKEN_PREFIX}{len(literals)}'
        scale, dimension = _UNITS[match['unit']]
        literals[key] = Quantity(float(match['number']) * scale, dimension, False)
        return key

    try:
        tree = ast.parse(_LITERAL.sub(replace, expression.strip()), mode='eval')
    except (SyntaxError, ValueError) as exc:
        raise ValueError('Invalid arithmetic expression.') from exc
    if len(list(ast.walk(tree))) > 64:
        raise ValueError('Expression is too complex.')
    return tree, literals


def _is_trig(node):
    return (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
            and node.func.id in _TRIG and len(node.args) == 1 and not node.keywords)


def _dependencies(node, literals):
    if isinstance(node, ast.Constant) and type(node.value) in (int, float):
        return set()
    if isinstance(node, ast.Name):
        return set() if node.id in literals else {node.id}
    if isinstance(node, ast.UnaryOp) and type(node.op) in _UNARY:
        return _dependencies(node.operand, literals)
    if isinstance(node, ast.BinOp) and type(node.op) in _BINARY:
        return _dependencies(node.left, literals) | _dependencies(node.right, literals)
    if _is_trig(node):
        return _dependencies(node.args[0], literals)
    raise ValueError('Only numeric arithmetic, known parameters, and sin, cos or tan are allowed.')


def expression_dependencies(expression):
    """Share the evaluator grammar with dependency discovery in the graph and UI."""
    tree, literals = _compile(expression)
    return _dependencies(tree.body, literals)


def model_expression(expression):
    """Does the expression already refer to model-unit values or explicit units?"""
    tree, literals = _compile(expression)
    return bool(_dependencies(tree.body, literals) or literals)


def has_mixed_implicit_addends(expression):
    """Conservative check for noncanonical CSV units on mixed additive formulas."""
    tree, literals = _compile(expression)

    def bare(node):
        if isinstance(node, ast.Constant):
            return type(node.value) in (int, float)
        if isinstance(node, ast.UnaryOp):
            return bare(node.operand)
        if isinstance(node, ast.BinOp):
            return bare(node.left) and bare(node.right)
        return False

    return any(isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Add, ast.Sub))
               and bare(node.left) != bare(node.right) for node in ast.walk(tree))


def uses_quantity_syntax(expression):
    """Recognize a valid expression using syntax an arithmetic-only reader cannot load."""
    if (not isinstance(expression, str) or not 0 < len(expression) <= 256
            or not (_LITERAL.search(expression) or re.search(r'\b(?:sin|cos|tan)\s*\(', expression))):
        return False
    try:
        tree, literals = _compile(expression)
        _dependencies(tree.body, literals)
    except ValueError:
        return False
    return bool(literals or any(_is_trig(node) for node in ast.walk(tree)))


def evaluate_quantity(expression, variables=None):
    """Return the value in millimeters/degrees, with a dimensional signature."""
    variables = variables or {}
    tree, literals = _compile(expression)

    def visit(node):
        if isinstance(node, ast.Constant) and type(node.value) in (int, float):
            quantity = Quantity(node.value)
        elif isinstance(node, ast.Name) and node.id in literals:
            quantity = literals[node.id]
        elif isinstance(node, ast.Name) and node.id in variables:
            value = variables[node.id]
            quantity = value if isinstance(value, Quantity) else Quantity(value)
        elif isinstance(node, ast.UnaryOp) and type(node.op) in _UNARY:
            operand = visit(node.operand)
            quantity = Quantity(_UNARY[type(node.op)](operand.value), operand.dimension, operand.implicit)
        elif isinstance(node, ast.BinOp) and type(node.op) in _BINARY:
            left, right = visit(node.left), visit(node.right)
            try:
                dimension = _result_dimension(node.op, left, right)
                value = _BINARY[type(node.op)](left.value, right.value)
            except (ArithmeticError, TypeError) as exc:
                raise ValueError('Cannot calculate expression.') from exc
            quantity = Quantity(value, dimension, left.implicit and right.implicit)
        elif _is_trig(node):
            operand = visit(node.args[0])
            if operand.dimension not in (_ANGLE, _SCALAR):
                raise ValueError('Trigonometric arguments must be angles.')
            radians = math.radians(operand.value)
            if node.func.id == 'tan' and abs(math.cos(radians)) < 1.e-15:
                raise ValueError('Tangent is undefined at that angle.')
            quantity = Quantity(_TRIG[node.func.id](radians), implicit=False)
        else:
            raise ValueError('Only numeric arithmetic, known parameters, and sin, cos or tan are allowed.')
        value = quantity.value
        if type(value) not in (int, float) or abs(value) > 1e100 or not math.isfinite(value):
            raise ValueError('Expression result must be finite.')
        return quantity

    return visit(tree.body)


def _result_dimension(op, left, right):
    if isinstance(op, (ast.Add, ast.Sub)):
        if left.dimension == right.dimension:
            return left.dimension
        # Bare values and old untyped parameters are in canonical model units.
        if left.dimension == _SCALAR and left.implicit:
            return right.dimension
        if right.dimension == _SCALAR and right.implicit:
            return left.dimension
        raise ValueError('Cannot add or subtract incompatible units.')
    if isinstance(op, ast.Pow):
        if right.dimension != _SCALAR or abs(right.value) > 20:
            raise ValueError('Exponent must be unitless and at most 20 in magnitude.')
        if left.dimension == _SCALAR:
            return _SCALAR
        if int(right.value) != right.value:
            raise ValueError('A dimensional base needs a whole-number exponent.')
        dimension = tuple(exponent * int(right.value) for exponent in left.dimension)
    else:
        sign = 1 if isinstance(op, ast.Mult) else -1
        dimension = tuple(a + sign * b for a, b in zip(left.dimension, right.dimension, strict=True))
    if any(abs(exponent) > 20 for exponent in dimension):
        raise ValueError('Invalid derived unit.')
    return dimension


def evaluate_expression(expression, variables=None, *, expected=None):
    quantity = evaluate_quantity(expression, variables)
    if expected is not None:
        target = {'length': _LENGTH, 'angle': _ANGLE, 'scalar': _SCALAR}[expected]
        if quantity.dimension not in (_SCALAR, target):
            raise ValueError(f'Expression must evaluate to {expected} units.')
    return float(quantity.value)
