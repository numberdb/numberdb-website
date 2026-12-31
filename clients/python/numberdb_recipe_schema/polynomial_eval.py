"""Bounded polynomial substitution over Q, with exact coordinates and no code execution."""
import ast
from fractions import Fraction
import re


OPERATION = 'polynomial/eval@1'
VARIABLE = re.compile(r'[A-Za-z][0-9]{0,15}')
COORDINATE = re.compile(r'[+-]?[0-9]{1,128}(?:/[1-9][0-9]{0,127}|\.[0-9]{1,128})?')


def constant(value):
    return {(): Fraction(value)} if value else {}


def indeterminate(name):
    return {((name, 1),): Fraction(1)}


def names(terms):
    return {name for monomial in terms for name, _ in monomial}


class Arithmetic:
    """Sparse exact arithmetic; charge work before multiplying, even if terms cancel."""

    def __init__(self):
        self.remaining = 100000

    def checked(self, terms):
        if len(terms) > 512 or len(names(terms)) > 4 or any(
                max(value.numerator.bit_length(), value.denominator.bit_length()) > 12000
                or sum(power for _, power in monomial) > 512 for monomial, value in terms.items()):
            raise ValueError('polynomial evaluation exceeds the size budget')
        return {monomial: value for monomial, value in terms.items() if value}

    def product(self, left, right):
        self.remaining -= len(left) * len(right)
        if self.remaining < 0:
            raise ValueError('polynomial evaluation exceeds the work budget')
        result = {}
        for first, coefficient in left.items():
            for second, factor in right.items():
                powers = dict(first)
                for name, exponent in second:
                    powers[name] = powers.get(name, 0) + exponent
                monomial = tuple(sorted(powers.items()))
                result[monomial] = result.get(monomial, 0) + coefficient * factor
                if len(result) > 512:
                    raise ValueError('polynomial expansion has too many terms')
        return self.checked(result)

    def power(self, base, exponent):
        result = constant(1)
        while exponent:
            if exponent % 2:
                result = self.product(result, base)
            exponent //= 2
            if exponent:
                base = self.product(base, base)
        return result

    def read(self, text, resolve, kind):
        if not isinstance(text, str) or not 0 < len(text) <= 16384 or '**' in text or not re.fullmatch(
                r'[A-Za-z0-9 \t\r\n()+*/^\-]+', text):
            raise ValueError('unsupported polynomial notation or length')
        if any(not (VARIABLE.fullmatch(word) or re.fullmatch('[0-9]{1,3613}', word))
               for word in re.findall('[A-Za-z0-9]+', text)):
            raise ValueError('invalid polynomial name or integer')
        try:
            expression = ast.parse(text.strip().replace('^', '**'), mode='eval')
        except (ValueError, SyntaxError, RecursionError) as error:
            raise ValueError('invalid or oversized polynomial') from error
        if sum(1 for _ in ast.walk(expression)) > 8192:
            raise ValueError('polynomial evaluation exceeds the expression budget')

        def walk(node, depth):
            if depth > 600:
                raise ValueError('polynomial expression nested too deeply')
            if isinstance(node, ast.Constant) and type(node.value) is int:
                return self.checked(constant(node.value)), False
            if isinstance(node, ast.Name) and VARIABLE.fullmatch(node.id):
                return resolve(node.id), True
            if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
                result, dependent = walk(node.operand, depth + 1)
                if isinstance(node.op, ast.USub):
                    result = {key: -value for key, value in result.items()}
                return result, dependent
            if not isinstance(node, ast.BinOp):
                raise ValueError('expected polynomial arithmetic')
            left, dependent = walk(node.left, depth + 1)
            if isinstance(node.op, ast.Pow):
                power = node.right
                if not (isinstance(power, ast.Constant) and type(power.value) is int and 0 <= power.value <= 4096):
                    raise ValueError('expected a bounded nonnegative polynomial exponent')
                return self.power(left, power.value), dependent
            right, right_dependent = walk(node.right, depth + 1)
            if isinstance(node.op, (ast.Add, ast.Sub)):
                result = dict(left)
                sign = 1 if isinstance(node.op, ast.Add) else -1
                for key, value in right.items():
                    result[key] = result.get(key, 0) + sign * value
                result = self.checked(result)
            elif isinstance(node.op, ast.Mult):
                result = self.product(left, right)
            elif isinstance(node.op, ast.Div) and not right_dependent and right:
                divisor = right[()]
                if kind == 'Z[]' and abs(divisor) != 1:
                    raise ValueError('write integral coefficients explicitly for eval on Z[]')
                result = self.checked({key: value / divisor for key, value in left.items()})
            else:
                raise ValueError('expected polynomial arithmetic with constant nonzero denominators')
            return result, dependent or right_dependent

        return walk(expression.body, 0)[0]


def evaluation_spec(options):
    normalise = options.get('normalise')
    if set(options) - {'at', 'variables', 'scale', 'normalise'} or ('normalise' in options and normalise != 'monic'):
        raise ValueError('eval supports at, variables, scale and normalise: monic')
    if 'at' not in options and (not normalise or 'variables' in options):
        raise ValueError('give with.at, or just with.normalise: monic for the original polynomial')
    point = options.get('at', [])
    point = point if isinstance(point, list) else [point]
    if len(point) > 16 or ('at' in options and not point):
        raise ValueError('eval needs one to sixteen coordinates')
    target = []
    symbolic = not point
    for value in point:
        if (type(value) is int or isinstance(value, str)) and COORDINATE.fullmatch(str(value)):
            target.append(str(Fraction(str(value))))
        else:
            if not isinstance(value, str) or len(value) > 512 or not re.search('[A-Za-z]', value):
                raise ValueError('expected an exact coordinate or polynomial substitution')
            Arithmetic().read(value, indeterminate, 'Q[]')
            target.append(value.strip())
            symbolic = True
    variables = options.get('variables')
    if 'variables' in options or len(point) > 1:
        if not (isinstance(variables, list) and len(variables) == len(point)
                and all(isinstance(name, str) and VARIABLE.fullmatch(name) for name in variables)
                and len(set(variables)) == len(variables)):
            raise ValueError('eval needs distinct ordered variables, one per coordinate')
    scale = options.get('scale', 1)
    if (type(scale) is not int and not isinstance(scale, str)) or not COORDINATE.fullmatch(str(scale)):
        raise ValueError('scale must be an exact rational')
    scale = Fraction(str(scale))
    if not scale or (normalise and (scale != 1 or not symbolic)):
        raise ValueError('use a nonzero scale; monic needs polynomial output and no nonunit scale')
    location = ', '.join(target)
    if variables:
        location = '(' + ', '.join(variables) + ') = (' + location + ')'
    description = 'Evaluate the stored polynomial at ' + location + '.' if point else 'Use the stored polynomial.'
    spec = dict(using=OPERATION, at=target, variables=variables or [], coverage='one-per-selected-source')
    if symbolic:
        spec['polynomial-output'] = 'yes'
    if scale != 1:
        spec['scale'] = str(scale)
        description += ' Multiply the result by ' + str(scale) + '.'
    if normalise:
        spec['normalise'] = normalise
        description += ' Divide by its leading coefficient to make the result monic.'
    return dict(spec, description=description)


def evaluated_value(text, spec, kind, polynomial_class=None):
    if kind not in ('Z[]', 'Q[]'):
        raise ValueError('eval expects polynomial primary data')
    arithmetic = Arithmetic()
    point = [constant(Fraction(value)) if COORDINATE.fullmatch(value) else
             arithmetic.read(value, indeterminate, 'Q[]') for value in spec['at']]
    substitutions = dict(zip(spec['variables'], point))

    def resolve(name):
        if not point:
            return indeterminate(name)
        if not spec['variables'] and not substitutions:
            substitutions[name] = point[0]
        if name not in substitutions:
            raise ValueError('undeclared indeterminate in polynomial evaluation: ' + name)
        return substitutions[name]

    terms = arithmetic.read(text, resolve, kind)
    if 'normalise' in spec:
        if not terms or len(names(terms)) > 1:
            raise ValueError('monic requires a nonzero univariate polynomial or constant')
        scale = 1 / terms[max(terms)]
    else:
        scale = Fraction(spec.get('scale', '1'))
    terms = arithmetic.product(terms, constant(scale))
    if spec.get('polynomial-output'):
        encoding, _ = polynomial_class(terms).render()
        output = 'Z[]' if all(value.denominator == 1 for value in terms.values()) else 'Q[]'
    else:
        value = terms.get((), Fraction(0))
        output, encoding = ('Z' if value.denominator == 1 else 'Q'), str(value)
    if len(encoding) > 4096:
        raise ValueError('polynomial result exceeds the encoding limit')
    return output, encoding
