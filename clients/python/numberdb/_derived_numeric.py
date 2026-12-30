"""Finite scalar wire values for the offline derived-recipe catalogue.

All interval operations use rational endpoints. Decimal is used only for
correctly rounded elementary functions and outward rounding on output.
"""

from decimal import Context, Decimal, ROUND_CEILING, ROUND_FLOOR
from fractions import Fraction
from functools import lru_cache
from math import isqrt
import re


_INTEGER = r'[+-]?[0-9]+'
_RATIONAL = _INTEGER + r'(?:/[0-9]+)?'
_DECIMAL = r'[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?'
_SCALAR = r'(?:' + _INTEGER + r'/[0-9]+|' + _DECIMAL + ')'
_REAL = r'(?:\[\s*' + _SCALAR + r'\s*,\s*' + _SCALAR + r'\s*\]|' + _SCALAR + ')'
_IMAG = r'(?:[iI]\s*\*\s*(?P<head>' + _REAL + r')|(?P<tail>' + _REAL + r')\s*\*?\s*[iI]|[iI])'
_COMPLEX = re.compile(r'(?:(?P<real>' + _REAL + r')\s*(?P<join>[+-])|(?P<sign>[+-]?))\s*' + _IMAG)


def _endpoint(text):
    if len(text) > 4000 or not re.fullmatch(_SCALAR, text):
        raise ValueError('invalid or oversized finite endpoint')
    if '/' in text:
        numerator, denominator = text.split('/')
        if not int(denominator):
            raise ValueError('zero denominator')
        return Fraction(int(numerator), int(denominator))
    exponent = re.search(r'[eE]([+-]?[0-9]+)$', text)
    if exponent and (len(exponent[1].lstrip('+-')) > 4 or abs(int(exponent[1])) > 4000):
        raise ValueError('decimal exponent outside the supported range')
    decimal = Decimal(text)
    if abs(decimal.as_tuple().exponent) > 4000 or abs(decimal.adjusted()) > 4000:
        raise ValueError('decimal exponent outside the supported range')
    return Fraction(decimal)


def _real(text):
    text = text.strip()
    if text.startswith('[') and text.endswith(']') and ',' in text:
        lower, upper = (_endpoint(part.strip()) for part in text[1:-1].split(','))
        if lower > upper:
            raise ValueError('reversed real interval')
        return lower, upper
    if '+/-' in text:
        centre, radius = (_endpoint(part.strip()) for part in text.split('+/-'))
        if radius < 0:
            raise ValueError('negative radius')
        return centre - radius, centre + radius
    centre = _endpoint(text)
    if re.fullmatch(_RATIONAL, text):
        return centre, centre
    radius = Fraction(10) ** Decimal(text).as_tuple().exponent
    return centre - radius, centre + radius


def parse(kind, text):
    """Return one or two closed intervals; refuse unqualified notations."""
    if not isinstance(text, str) or not text or len(text) > 32000:
        raise ValueError('expected a finite scalar wire string')
    text = text.strip()
    if kind == 'Z' and not re.fullmatch(_INTEGER, text):
        raise ValueError('Z requires an integer')
    if kind == 'Q' and not re.fullmatch(_RATIONAL, text):
        raise ValueError('Q requires an integer or rational')
    if kind in ('Z', 'Q', 'R'):
        return (_real(text),)
    if kind != 'C':
        raise ValueError('unsupported derived scalar type: %r' % kind)
    if '+/-' in text:
        raise ValueError('use explicit interval endpoints in a complex value')
    if 'i' not in text.lower():
        return _real(text), _real('0')
    match = _COMPLEX.fullmatch(text)
    if not match:
        raise ValueError('invalid or unsupported complex wire string')
    imag = _real(match['head'] or match['tail'] or '1')
    if (match['join'] or match['sign']) == '-':
        imag = -imag[1], -imag[0]
    return _real(match['real'] or '0'), imag


def _rounded(bound, digits, rounding):
    context = Context(prec=digits, rounding=rounding)
    return context.divide(Decimal(bound.numerator), Decimal(bound.denominator))


def encode(bounds, digits, rigour):
    lower, upper = bounds
    if lower == upper:
        encoding = str(lower)
    else:
        encoding = '[%s, %s]' % (_rounded(lower, digits, ROUND_FLOOR),
                                  _rounded(upper, digits, ROUND_CEILING))
        if rigour == 'exact':
            rigour = 'proven'
    return {'type': 'R', 'encoding': encoding, 'rigour': rigour}


def affine(parts, declaration, digits, rigour):
    from ._write import _complex_text

    scale_real, scale_imag = map(Fraction, declaration['scale'])
    shift_real, shift_imag = map(Fraction, declaration['offset'])
    real = parts[0]
    imag = parts[1] if len(parts) == 2 else (0, 0)

    def coordinate(horizontal, vertical, shift):
        first = sorted(horizontal * end for end in real)
        second = sorted(vertical * end for end in imag)
        return tuple(left + right + shift for left, right in zip(first, second))

    rectangle = (coordinate(scale_real, -scale_imag, shift_real),
                 coordinate(scale_imag, scale_real, shift_imag))
    if 'component' in declaration:
        return encode(project(rectangle, declaration['component'], digits), digits, rigour)
    real_value = encode(rectangle[0], digits, rigour)
    if declaration['output']['type'] == 'R':
        return real_value
    imag_value = encode(rectangle[1], digits, rigour)
    return {'type': 'C', 'encoding': _complex_text(real_value['encoding'], imag_value['encoding']),
            'rigour': 'proven' if 'proven' in (real_value['rigour'], imag_value['rigour']) else rigour}


def scalar_bounds(operation, bounds, digits):
    lower, upper = bounds
    if operation == 'negative':
        return -upper, -lower
    if operation == 'reciprocal':
        if lower <= 0 <= upper:
            raise ValueError('reciprocal enclosure contains zero')
        return 1 / upper, 1 / lower
    if operation == 'ln':
        if lower <= 0:
            raise ValueError('ln needs a strictly positive enclosure')
        exact_input, exact_output = 1, 0
    elif operation == 'exp':
        if lower < -9200 or upper > 9200:
            raise ValueError('exp outside supported decimal output range')
        exact_input, exact_output = 0, 1
    else:
        raise ValueError('unknown scalar operation')
    context = Context(prec=digits + 12)
    evaluate = context.ln if operation == 'ln' else context.exp

    def endpoint(value, upper_bound):
        if value == exact_input:
            return Fraction(exact_output)
        if operation == 'ln' and abs(value - 1) <= Fraction(1, 10 ** digits):
            return value - 1 if upper_bound else (value - 1) / value
        argument = _rounded(value, context.prec, ROUND_CEILING if upper_bound else ROUND_FLOOR)
        rounded = evaluate(argument)
        outward = context.next_plus(rounded) if upper_bound else context.next_minus(rounded)
        return Fraction(outward)

    return endpoint(lower, False), endpoint(upper, True)


@lru_cache(maxsize=8)
def _bits_factor(digits):
    """Reciprocate the two neighbours of the correctly rounded ln(2)."""
    context = Context(prec=digits + 8)
    centre = context.ln(Decimal(2))
    return 1 / Fraction(context.next_plus(centre)), 1 / Fraction(context.next_minus(centre))


def in_bits(interval, digits):
    products = [bound * factor for bound in interval for factor in _bits_factor(digits)]
    return min(products), max(products)


def _square(interval):
    lower, upper = interval
    squares = lower * lower, upper * upper
    return (0 if lower <= 0 <= upper else min(squares)), max(squares)


def _sqrt_endpoint(bound, digits, upper):
    numerator, denominator = isqrt(bound.numerator), isqrt(bound.denominator)
    if numerator ** 2 == bound.numerator and denominator ** 2 == bound.denominator:
        return Fraction(numerator, denominator)
    context = Context(prec=digits + 8)
    operand = _rounded(bound, context.prec, ROUND_CEILING if upper else ROUND_FLOOR)
    centre = context.sqrt(operand)
    return Fraction(context.next_plus(centre) if upper else context.next_minus(centre))


def project(parts, component, digits):
    real, imaginary = parts
    if component == 'real':
        return real
    if component == 'imag':
        return imaginary
    squared = tuple(sum(pair) for pair in zip(_square(real), _square(imaginary)))
    if component == 'modulus-squared':
        return squared
    if component == 'modulus':
        return _sqrt_endpoint(squared[0], digits, False), _sqrt_endpoint(squared[1], digits, True)
    raise ValueError('unknown component %r' % component)
