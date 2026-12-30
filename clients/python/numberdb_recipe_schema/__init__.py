"""Frozen v1 authoring catalogue, shared by the offline SDK and the website."""

import re


COMPONENT = {'real-part': 'real', 'imaginary-part': 'imag', 'modulus': 'modulus',
             'squared-modulus': 'modulus-squared'}
SCALAR = {
    'reciprocal': ('Reciprocal', r'The reciprocal $1/x$ of the source value $x$.'),
    'negative': ('Negative', r'The additive inverse $-x$ of the source value $x$.'),
    'exp': ('Exponential', r'The natural exponential $e^x$ of the source value $x$.'),
    'ln': ('Natural logarithm', r'The natural logarithm $\ln(x)$ of the positive source value $x$.'),
}
TITLES = {'real-part': 'Real part', 'imaginary-part': 'Imaginary part', 'modulus': 'Modulus',
          'squared-modulus': 'Squared modulus', 'nats-to-bits': 'Entropy in bits',
          'factorial-normalized': 'Factorial normalization', 'successive-ratio': 'Successive ratio',
          'complex-roots': 'Distinct complex roots', **{name: item[0] for name, item in SCALAR.items()}}
SLUG = re.compile(r'[a-z][a-z0-9-]{0,79}')


def _check(condition, reason):
    if not condition:
        raise ValueError('Derived values: ' + reason)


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
            select = item['select']
            _check(isinstance(select, dict) and set(select) <= set(parameters), 'unknown selector parameter')
            _check(all(isinstance(value, str) or type(value) is int for value in select.values()),
                   'selectors match literal parameter values')
            spec['select'] = {field: str(value) for field, value in select.items()}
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
