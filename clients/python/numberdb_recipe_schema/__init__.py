"""Frozen v1 authoring catalogue, shared by the offline SDK and the website."""

import re
from fractions import Fraction

from .polynomial_eval import evaluation_spec


COMPONENT = {'real-part': 'real', 'imaginary-part': 'imag', 'modulus': 'modulus',
             'squared-modulus': 'modulus-squared'}
SCALAR = {
    'reciprocal': ('Reciprocal', r'The reciprocal $1/x$ of the source value $x$.'),
    'negative': ('Negative', r'The additive inverse $-x$ of the source value $x$.'),
    'exp': ('Exponential', r'The natural exponential $e^x$ of the source value $x$.'),
    'ln': ('Natural logarithm', r'The natural logarithm $\ln(x)$ of the positive source value $x$.'),
}
TITLES = {'eval': 'Polynomial evaluation', 'affine': 'Affine image', 'real-part': 'Real part', 'imaginary-part': 'Imaginary part', 'modulus': 'Modulus',
          'squared-modulus': 'Squared modulus', 'nats-to-bits': 'Entropy in bits',
          'factorial-normalized': 'Factorial normalization', 'successive-ratio': 'Successive ratio',
          'complex-roots': 'Distinct complex roots', **{name: item[0] for name, item in SCALAR.items()}}
SLUG = re.compile(r'[a-z][a-z0-9-]{0,79}')


def _check(condition, reason):
    if not condition:
        raise ValueError('Derived values: ' + reason)


_INDEX = re.compile(r'0|-?[1-9][0-9]{0,79}')


def selector(raw, parameters):
    _check(isinstance(raw, dict) and len(raw) <= 16 and set(raw) <= set(parameters), 'unknown selector parameter')
    result = {}
    for field, value in raw.items():
        _check(isinstance(field, str) and 0 < len(field) <= 80 and field.isprintable(), 'invalid selector field')
        if isinstance(value, dict):
            limits = value.get('between')
            _check(set(value) == {'between'} and isinstance(parameters[field], dict)
                   and parameters[field].get('type') == 'Z'
                   and isinstance(limits, list) and len(limits) == 2
                   and all(_INDEX.fullmatch(str(bound)) for bound in limits)
                   and int(limits[0]) <= int(limits[1]), 'between needs two ordered integer bounds on a Z parameter')
            result[field] = {'between': list(map(str, limits))}
        else:
            _check(isinstance(value, str) or type(value) is int, 'expected a literal parameter value')
            literal = str(value)
            _check(0 < len(literal) <= 256 and literal.isprintable(), 'invalid literal selector value')
            result[field] = literal
    return result


def selected(select, params):
    for field, condition in select.items():
        actual = params.get(field)
        if isinstance(condition, dict):
            lower, upper = condition['between']
            _check(_INDEX.fullmatch(str(actual)), 'between needs canonical integer keys')
            if not int(lower) <= int(actual) <= int(upper):
                return False
        elif actual != condition:
            return False
    return True


def _rational(value):
    _check((isinstance(value, str) or type(value) is int)
           and re.fullmatch(r'[+-]?[0-9]{1,128}(?:/[1-9][0-9]{0,127})?', str(value)),
           'affine coefficients must be exact integers or fractions')
    return str(Fraction(str(value)))


def _coefficient(value):
    if isinstance(value, dict):
        _check(set(value) == {'real', 'imag'}, 'give both real and imag for a Gaussian rational')
        return [_rational(value['real']), _rational(value['imag'])]
    if value in ('i', '-i'):
        return ['0', '1' if value == 'i' else '-1']
    return [_rational(value), '0']


def expand(views, parameters, properties):
    """Resolve a list without changing the author's document or relying on row order."""
    _check(isinstance(views, list) and len(views) <= 128, 'expected a list of at most 128 views')
    _check(isinstance(parameters, dict) and isinstance(properties, dict), 'invalid table declarations')
    kind = properties.get('type')
    result = {}
    for item in views:
        item = {'use': item} if isinstance(item, str) else item
        _check(isinstance(item, dict), 'expected a recipe name or mapping')
        modes = set(item) & {'use', 'axes', 'custom'}
        _check(len(modes) == 1, 'choose exactly one of use, axes or custom')
        mode = next(iter(modes))
        allowed = {'id', 'title', 'select', mode}
        if mode == 'use':
            allowed.add('with')
            allowed.add('definition')
        use = item.get('use')
        if mode == 'use':
            _check(isinstance(use, str) and use in TITLES, 'unknown standard recipe: %s' % use)
        _check(not set(item) - allowed, 'unknown view field')
        name = item.get('id', use)
        _check(isinstance(name, str) and SLUG.fullmatch(name), 'a stable view id is required')
        _check(name not in result, 'duplicate view id: ' + name)
        title = item.get('title', TITLES.get(use))
        _check(isinstance(title, str) and 0 < len(title.strip()) <= 256, 'expected a view title')
        spec = {'title': title, 'version': '1'}
        if 'select' in item:
            spec['select'] = selector(item['select'], parameters)
        options = item.get('with', {})
        _check(isinstance(options, dict), 'with must be a mapping')
        if mode == 'custom':
            custom = item['custom']
            _check(isinstance(custom, dict) and set(custom) == {'definition', 'type'} and
                   isinstance(custom['definition'], str) and 0 < len(custom['definition'].strip()) <= 2048
                   and custom['type'] in ('Z', 'Q', 'R', 'C'), 'custom needs a definition and numerical output type')
            spec.update(evaluator=name, description=custom['definition'], expression=custom['definition'],
                        output={'type': custom['type']})
        elif mode == 'axes':
            axes = item['axes']
            _check(kind == 'C' and isinstance(axes, list) and len(axes) == 2 and
                   all(isinstance(axis, dict) for axis in axes) and set(axes[0]) == {'unit'} and
                   set(axes[1]) == {'component'}, 'expected unit then component axes on complex inputs')
            resolved = []
            for axis, operation, choices in [('unit', 'log-unit/from-nats@1', {'nats': 'nats', 'bits': 'bits'}),
                                             ('component', 'complex/project@1', COMPONENT)]:
                selected = axes[len(resolved)][axis]
                _check(axis not in parameters and isinstance(selected, list) and selected and
                       all(isinstance(value, str) and value in choices for value in selected)
                       and len(selected) == len(set(selected)), 'invalid or colliding ' + axis + ' axis')
                resolved.append({'name': axis, 'using': operation, 'choices': [choices[value] for value in selected]})
            spec['axes'] = resolved
        elif use == 'eval':
            _check(kind in ('Z[]', 'Q[]'), 'eval requires polynomial primary entries over Z or Q')
            spec.update(evaluation_spec(options))
        elif use == 'affine':
            _check(kind in ('Z', 'Q', 'R', 'C') and set(options) <= {'scale', 'offset', 'take'}
                   and set(options) & {'scale', 'offset'}, 'affine needs a numerical input and a scale or offset')
            scale = _coefficient(options.get('scale', 1))
            offset = _coefficient(options.get('offset', 0))
            _check(scale != ['0', '0'], 'affine scale must be nonzero')
            complex_image = kind == 'C' or scale[1] != '0' or offset[1] != '0'
            take = options.get('take')
            if 'take' in options:
                _check(complex_image and isinstance(take, str) and take in COMPONENT,
                       'take requires a complex affine image and a named component')
                spec['component'] = COMPONENT[take]
            spec.update(using='scalar/affine@1', scale=scale, offset=offset, coverage='one-per-selected-source',
                        output={'type': 'C' if complex_image and not take else 'R'})
        elif use in ('successive-ratio', 'factorial-normalized'):
            _check(set(options) == {'index'} and isinstance(options['index'], str)
                   and options['index'] in parameters, 'with.index must name the integer index parameter')
            parameter = parameters[options['index']]
            _check(isinstance(parameter, dict) and parameter.get('type') == 'Z',
                   'the sequence index must be declared with type Z')
            _check(kind in ('Z', 'Q', 'R'), 'sequence views require real or rational scalar data')
            spec.update(using='sequence/' + use + '@1', index=options['index'])
            if use == 'successive-ratio':
                spec['inputs'] = {'current': 'current term', 'previous': 'preceding term'}
            else:
                spec['coverage'] = 'one-per-selected-source'
        else:
            _check(not options, 'this recipe takes no options')
            if use in SCALAR:
                _check(kind in ('Z', 'Q', 'R'), use + ' requires real scalar inputs')
                spec.update(using='scalar/' + use + '@1', coverage='one-per-selected-source',
                            description=SCALAR[use][1])
            elif use in COMPONENT:
                _check(kind == 'C', use + ' requires complex primary data')
                spec.update(using='complex/' + use + '@1', coverage='one-per-selected-source')
            elif use == 'nats-to-bits':
                _check(kind in ('R', 'Q', 'Z'), 'nats-to-bits requires real primary data in nats')
                spec.update(using='entropy/nats-to-bits@1', coverage='one-per-selected-source',
                            **{'input-unit': 'nats', 'output-unit': 'bits'})
            else:
                _check(kind in ('Z[]', 'Q[]') and 'root' not in parameters,
                       'complex-roots requires a univariate polynomial and a free root selector')
                spec.update(using='polynomial/complex-roots@1',
                            input={'coefficient-ring': kind[:-2], 'variables': '1'})
        if 'definition' in item:
            definition = item['definition']
            _check(isinstance(definition, str) and 0 < len(definition.strip()) <= 2048,
                   'expected a nonempty definition of at most 2048 characters')
            spec['description'] = definition
        result[name] = spec
    return result
