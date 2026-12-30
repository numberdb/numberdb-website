"""Offline polynomial/complex-roots@1. No Sage import on the client read path.

The selector commits to the *whole* canonical rational polynomial (including
its scalar and multiplicities) and an exact isolating grid cell. Its grid is
chosen without reference to requested digits, solver order or decimal output.
The encoded point or box is a refinement of that cell. The caller binds the
selector to the primary entry, revision and versioned recipe.
"""

import ast
import hashlib
import re
from decimal import Decimal
from fractions import Fraction
from itertools import combinations

from ._polynomial import ExactPolynomial, parse_polynomial
from ._wire import Polynomial, _prime_sage
from ._write import _complex_text


MAX_DEGREE = 16
MAX_COEFF_BITS = 256
MAX_DIGITS = 200
_GRID_PLACES = (0, 1, 2, 4, 8, 16, 32, 64, 128)


class RootEnumerationError(ValueError):
    """A refusal is not a complete (possibly empty) result."""

    def __init__(self, reason, message):
        super().__init__(message)
        self.reason = reason


def _wire_polynomial(text):
    """Bound expansion *before* handing the input to the shared exact parser.

    Degree and log-height are upper bounds at every intermediate operation.
    For N/D, bound both ||N||_1 and |D| by 2^height. Multiplication adds
    heights; addition needs at most one extra bit. Only literal powers enter
    the parser's multiplication loop. The syntax tree is never evaluated.
    """
    if not isinstance(text, str) or len(text) > 4096:
        raise RootEnumerationError('limit', 'expected at most 4096 characters of polynomial text')
    if not re.fullmatch(r'[A-Za-z0-9+*/^() \t\r\n-]+', text):
        raise RootEnumerationError('unsupported', 'expected exact polynomial syntax')
    names = set()

    def cost(node, depth=0):
        if depth > 48:
            raise RootEnumerationError('limit', 'polynomial expression nested too deeply')
        if isinstance(node, ast.Constant) and type(node.value) is int:
            degree, height = 0, node.value.bit_length()
        elif isinstance(node, ast.Name) and re.fullmatch('[A-Za-z][0-9]*', node.id):
            names.add(node.id)
            if len(names) > 1:
                raise RootEnumerationError('unsupported', 'expected a univariate polynomial')
            degree, height = 1, 1
        elif isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
            degree, height = cost(node.operand, depth + 1)
        elif isinstance(node, ast.BinOp):
            degree, height = cost(node.left, depth + 1)
            if isinstance(node.op, ast.Pow):
                if not isinstance(node.right, ast.Constant) or type(node.right.value) is not int:
                    raise RootEnumerationError('unsupported', 'expected a literal nonnegative exponent')
                exponent = node.right.value
                if not 0 <= exponent <= MAX_DEGREE:
                    raise RootEnumerationError('limit', 'exponent exceeds roots budget')
                degree, height = degree * exponent, height * exponent
            else:
                other_degree, other_height = cost(node.right, depth + 1)
                height += other_height
                if isinstance(node.op, (ast.Add, ast.Sub)):
                    degree, height = max(degree, other_degree), height + 1
                elif isinstance(node.op, ast.Mult):
                    degree += other_degree
                elif not isinstance(node.op, ast.Div) or other_degree:
                    raise RootEnumerationError('unsupported', 'expected polynomial arithmetic over Q')
        else:
            raise RootEnumerationError('unsupported', 'expected exact polynomial syntax')
        if degree > MAX_DEGREE or height > 4096:
            raise RootEnumerationError('limit', 'polynomial expansion exceeds roots budget')
        return degree, height

    try:
        cost(ast.parse(text.strip().replace('^', '**'), mode='eval').body)
        return parse_polynomial(text)
    except RootEnumerationError:
        raise
    except (ArithmeticError, RecursionError, SyntaxError, ValueError) as error:
        raise RootEnumerationError('unsupported', 'invalid exact polynomial') from error


def _sage_polynomial(value):
    from sage.rings.integer_ring import ZZ
    from sage.rings.polynomial.multi_polynomial import MPolynomial
    from sage.rings.polynomial.polynomial_element import Polynomial as SagePolynomial
    from sage.rings.rational_field import QQ

    if not isinstance(value, (SagePolynomial, MPolynomial)) or value.parent().ngens() != 1:
        raise RootEnumerationError('unsupported', 'expected a univariate polynomial')
    if value.base_ring() not in (ZZ, QQ):
        raise RootEnumerationError('unsupported', 'expected coefficients over Z or Q')
    if value.degree() > MAX_DEGREE:
        raise RootEnumerationError('limit', 'degree exceeds roots budget')
    if isinstance(value, MPolynomial):
        value = value.univariate_polynomial()
    return ExactPolynomial({
        ((('x', int(power)),) if power else ()):
            Fraction(int(coefficient.numerator()), int(coefficient.denominator()))
        for power, coefficient in value.dict().items()
    })


def _canonical(value):
    if isinstance(value, Polynomial):
        if type(value.variable_count) is not int or value.variable_count not in (0, 1):
            raise RootEnumerationError('unsupported', 'expected at most one wire variable')
        parsed = _wire_polynomial(value.text)
        if len(parsed.variables()) > value.variable_count:
            raise RootEnumerationError('unsupported', 'wire variable count disagrees with polynomial')
    elif isinstance(value, str):
        parsed = _wire_polynomial(value)
    elif isinstance(value, ExactPolynomial):
        parsed = value
    elif type(value) is int or isinstance(value, Fraction):
        parsed = ExactPolynomial({(): value})
    else:
        _prime_sage()
        try:
            parsed = _sage_polynomial(value)
        except ImportError as error:
            raise RootEnumerationError('unsupported', 'typed Sage polynomial requires SageMath') from error
    if len(parsed.variables()) > 1:
        raise RootEnumerationError('unsupported', 'expected a univariate polynomial')
    coefficients = {}
    for monomial, coefficient in parsed.coefficients().items():
        if monomial and (len(monomial) != 1 or type(monomial[0][1]) is not int
                         or monomial[0][1] <= 0):
            raise RootEnumerationError('unsupported', 'invalid exact monomial')
        power = monomial[0][1] if monomial else 0
        if power > MAX_DEGREE or max(coefficient.numerator.bit_length(),
                                     coefficient.denominator.bit_length()) > MAX_COEFF_BITS:
            raise RootEnumerationError('limit', 'degree or coefficient exceeds roots budget')
        coefficients[power] = coefficient
    return parsed, coefficients


def _isolators(parts):
    """First grid in the fixed sequence on which even the closed boxes are disjoint."""
    for places in _GRID_PLACES:
        scale = 10 ** places
        cells = [tuple(int((part * scale).floor()) for part in pair) for pair in parts]
        if all(any(abs(left - right) > 1 for left, right in zip(first, second))
               for first, second in combinations(cells, 2)):
            return places, cells
    raise RootEnumerationError('uncertified', 'could not isolate all distinct roots within grid budget')


def _component(part, denominator, places, digits):
    """Exact rational, or nested decimal endpoints computed by exact AA floor.

    If A is the leading coefficient after clearing denominators, then A*z
    and A*conjugate(z) are algebraic integers. So are 2*A times either
    coordinate. A rational coordinate must therefore be in (1/(2*A))*Z.
    """
    from sage.rings.real_mpfi import RealIntervalField

    scaled = part * denominator
    numerator = scaled.floor()
    if scaled == numerator:
        return str(Fraction(int(numerator), int(denominator))), True
    magnitude = abs(part).interval_exact(RealIntervalField(32))
    order_lower = int(magnitude.log(10).lower().floor())
    places = max(places, digits - order_lower)
    if places > 4000:
        raise RootEnumerationError('limit', 'component exceeds search exponent budget')
    lower = int((part * 10 ** places).floor())
    endpoints = [str(Decimal('%de-%d' % (endpoint, places))) for endpoint in (lower, lower + 1)]
    return '[%s, %s]' % tuple(endpoints), False


def _enumerate(parsed, coefficients, digits):
    """Full Sage startup initializes QQbar's exact complex arithmetic."""
    from sage.all import PolynomialRing, QQbar, QQ

    polynomial = PolynomialRing(QQ, 'x')({power: QQ(coeff.numerator) / QQ(coeff.denominator)
                                          for power, coeff in coefficients.items()})
    roots = polynomial.roots(QQbar)
    if (any(multiplicity < 1 for _, multiplicity in roots)
            or sum(multiplicity for _, multiplicity in roots) != polynomial.degree()):
        raise RootEnumerationError('uncertified', 'root multiplicities do not account for the degree')
    parts = [(root.real(), root.imag()) for root, _ in roots]
    places, cells = _isolators(parts)
    digest = hashlib.sha256(parsed.canonical_text().encode('ascii')).hexdigest()
    denominator = 2 * abs(polynomial.leading_coefficient() * polynomial.denominator())
    members = []
    for cell, pair, (_, multiplicity) in zip(cells, parts, roots):
        certificate = 'polynomial/complex-roots@1:%d:%d:%d' % (places, *cell)
        selector = 'p%s-r%s' % (digest, hashlib.sha256(certificate.encode('ascii')).hexdigest())
        real, real_exact = _component(pair[0], denominator, places, digits)
        imag, imag_exact = _component(pair[1], denominator, places, digits)
        kind = 'C'
        if imag == '0':
            kind = ('Q' if '/' in real else 'Z') if real_exact else 'R'
        encoding = _complex_text(real, imag)
        if len(encoding) > 1024:
            raise RootEnumerationError('limit', 'isolated root exceeds public search text budget')
        record = {'type': kind, 'encoding': encoding,
                  'rigour': 'exact' if real_exact and imag_exact else 'proven'}
        members.append((selector, record, int(multiplicity)))
    return tuple(sorted(members, key=lambda member: member[0]))


def complex_roots(value, *, digits, coefficient_ring='Q'):
    """Complete (selector, typed wire value, multiplicity) tuples, or an explicit refusal.

    Input and solver bounds are per polynomial: degree <= 16, <= 256 bits
    per coefficient numerator/denominator, <= 200 requested decimal digits.
    Never pass wire text to Sage. Nonzero constants need no backend.
    """
    if coefficient_ring not in ('Q', 'Z'):
        raise RootEnumerationError('unsupported', 'expected coefficient ring Z or Q')
    if type(digits) is not int or not 1 <= digits <= MAX_DIGITS:
        raise RootEnumerationError('limit', 'requested digits outside roots budget')
    parsed, coefficients = _canonical(value)
    if coefficient_ring == 'Z' and any(coeff.denominator != 1 for coeff in coefficients.values()):
        raise RootEnumerationError('unsupported', 'coefficient is not in declared ring Z')
    if not coefficients:
        raise RootEnumerationError('inapplicable', 'zero polynomial has infinitely many complex roots')
    if max(coefficients) == 0:
        return ()
    _prime_sage()
    try:
        return _enumerate(parsed, coefficients, digits)
    except RootEnumerationError:
        raise
    except ImportError as error:
        raise RootEnumerationError('unsupported', 'certified roots require SageMath QQbar') from error
    except (ArithmeticError, RuntimeError, TypeError, ValueError) as error:
        raise RootEnumerationError('uncertified', 'SageMath could not certify the root batch') from error
