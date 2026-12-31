"""Bind revision-local derived occurrences without fetching or publishing a table."""

from copy import deepcopy
import hashlib
import json
from math import factorial
import re

from numberdb_recipe_schema import COMPONENT, SCALAR, expand, selected
from numberdb_recipe_schema.polynomial_eval import OPERATION as EVAL, evaluated_value

from . import _derived_numeric as numeric
from ._polynomial import ExactPolynomial
from ._generate import COMPUTED_LEVELS, RIGOUR_LEVELS


PROJECT = 'complex/project@1'
UNIT = 'log-unit/from-nats@1'
ENTROPY = 'entropy/nats-to-bits@1'
ROOTS = 'polynomial/complex-roots@1'
COMPONENTS = ('real', 'imag', 'modulus', 'modulus-squared')
SLUG = re.compile(r'[a-z][a-z0-9-]{0,79}')
ROLE = re.compile(r'[A-Za-z][A-Za-z0-9_-]{0,79}')
MAX_RESULTS = 5000
MAX_BYTES = 2 * 1024 * 1024


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'),
                      allow_nan=False).encode('utf-8')


def _mapping(value, label):
    if not isinstance(value, dict):
        raise ValueError('%s must be a mapping' % label)
    return value


def _textual(value):
    """YAML BaseLoader semantics on the scientific subset. Never stringify floats."""
    if isinstance(value, str):
        return value
    if type(value) is int:
        return str(value)
    if isinstance(value, list):
        return [_textual(element) for element in value]
    if isinstance(value, dict):
        if not all(isinstance(key, str) for key in value):
            raise ValueError('scientific mappings require string field names')
        return {key: _textual(item) for key, item in value.items()}
    raise ValueError('expected a string or integer YAML scalar, not %s' % type(value).__name__)


def _identity(mapping):
    mapping = _mapping(mapping, 'named identity')
    if len(mapping) > 16 or not all(isinstance(name, str) and 0 < len(name) <= 80 and name.isprintable() and
                                    isinstance(value, str) and 0 < len(value) <= 256 and value.isprintable()
                                    for name, value in mapping.items()):
        raise ValueError('identity must contain named string values')
    return tuple(sorted(mapping.items()))


def _positive(value, name):
    if type(value) is int and 0 < value < 10**9:
        return value
    if isinstance(value, str) and re.fullmatch(r'[1-9][0-9]{0,8}', value):
        return int(value)
    raise ValueError('%s must be a positive integer' % name)


def _records(document, names):
    """The valid flat and nested cases of the site's flatten.to_records.

    Do not reduce rows to just (params, number): annotations, including those
    inherited from a numbers container, are part of the input pin.
    """
    block = document.get('Numbers', document.get('Data', []))
    if isinstance(block, list) and any(isinstance(item, dict) and 'params' in item for item in block):
        if not all(isinstance(item, dict) and 'params' in item for item in block):
            raise ValueError('mixed flat and nested primary rows')
        yield from block
        return
    display = document.get('Display properties')
    groups = display.get('group parameters') if isinstance(display, dict) else None
    if groups:
        if not isinstance(groups, list):
            raise ValueError('invalid parameter groups')
        groups = [group if isinstance(group, list) else [group] for group in groups]
        if sorted(name for group in groups for name in group) != sorted(names):
            raise ValueError('invalid parameter groups')
    else:
        groups = [[name] for name in names]
    markers = {'number', 'numbers', 'equals'}

    def walk(node, params, depth, inherited):
        if isinstance(node, dict) and markers.intersection(node):
            shared = {**inherited, **{key: value for key, value in node.items()
                                      if key not in markers and key != 'params'}}
            if isinstance(node.get('numbers'), dict):
                yield from walk(node['numbers'], params, depth, shared)
                if 'number' not in node:
                    return
            yield dict(shared, params=params, **{key: node[key] for key in ('number', 'equals')
                                                 if key in node})
        elif isinstance(node, dict):
            if depth >= len(groups):
                raise ValueError('undeclared primary parameter level')
            group = groups[depth]
            for key, child in node.items():
                if type(key) is not int and not isinstance(key, str):
                    raise ValueError('primary identity must be a string or integer')
                key = str(key)
                parts = key.split(',') if len(group) > 1 else [key]
                if len(parts) != len(group):
                    raise ValueError('grouped primary identity has the wrong arity')
                identity = dict(zip(group, (part.strip() for part in parts)))
                yield from walk(child, dict(params, **identity), depth + 1, inherited)
        else:
            yield dict(inherited, params=params, number=node)

    if isinstance(block, list) and (not groups or not block):
        for item in block:
            yield from walk(item, {}, 0, {})
    else:
        yield from walk(block, {}, 0, {})


def _axis(axis):
    axis = _mapping(axis, 'axis')
    name, using, choices = (axis.get(key) for key in ('name', 'using', 'choices'))
    if set(axis) != {'name', 'using', 'choices'} or not isinstance(name, str) or not SLUG.fullmatch(name):
        raise ValueError('axis requires a slug name, using and choices')
    allowed = ('nats', 'bits') if using == UNIT else COMPONENTS if using == PROJECT else ()
    if (not allowed or not isinstance(choices, list) or not choices or
            not all(choice in allowed for choice in choices) or len(set(choices)) != len(choices)):
        raise ValueError('unsupported operation or invalid axis choices: %r' % using)
    return name, using, choices


def _sequence(decl, rows, props, digits):
    index = decl['index']
    kind = props['type']
    terms = {}
    for row in rows:
        params = row['params']
        if 'number' not in row or not selected(decl.get('select', {}), params):
            continue
        if not re.fullmatch(r'-?(?:0|[1-9][0-9]{0,79})', params[index]) or params[index] == '-0':
            raise ValueError('sequence view needs canonical integer indices')
        group = tuple(sorted((field, value) for field, value in params.items() if field != index))
        place = int(params[index])
        level = row.get('rigour', props.get('rigour'))
        if level not in COMPUTED_LEVELS or row.get('type', kind) != kind:
            raise ValueError('unsupported sequence row type or rigour')
        bounds, = numeric.parse(kind, row['number'])
        if level == 'exact' and bounds[0] != bounds[1]:
            raise ValueError('inexact primary encoding in an exact sequence')
        terms[group, place] = (params, bounds, level)
    for (group, place), (params, bounds, level) in terms.items():
        if decl['using'] == 'sequence/factorial-normalized@1':
            if not 0 <= place <= 1000:
                raise ValueError('factorial-normalized supports indices 0 through 1000')
            divisor = factorial(place)
            interval = tuple(bound / divisor for bound in bounds)
            parents = {'source': params}
        else:
            previous = terms.get((group, place - 1))
            if previous is None or previous[1] == (0, 0):
                continue
            old_params, denominator, old_level = previous
            if denominator[0] <= 0 <= denominator[1]:
                raise ValueError('unresolved predecessor interval contains zero; refine before division')
            candidates = [bound / other for bound in bounds for other in denominator]
            interval = min(candidates), max(candidates)
            parents = {'current': params, 'previous': old_params}
            level = max((level, old_level), key=COMPUTED_LEVELS.index)
        value = numeric.encode(interval, digits, level)
        if kind in ('Z', 'Q') and interval[0] == interval[1]:
            value['type'] = 'Q'
        yield dict(key=params, parents=parents, value=value)


def _library(decl, rows, names, props, digits):
    using = decl.get('using')
    affine = using == 'scalar/affine@1'
    scalar = next((name for name in SCALAR if using == 'scalar/' + name + '@1'), None)
    single = next((component for name, component in COMPONENT.items() if using == 'complex/' + name + '@1'), None)
    fields = {'version', 'title', 'description', 'caption', 'select', 'coverage'}
    output_spec = decl.get('output', {})
    axes = []
    if 'axes' in decl:
        fields.add('axes')
        if not isinstance(decl['axes'], list):
            raise ValueError('axes must be ordered')
        axes = [_axis(axis) for axis in decl['axes']]
        if [axis[1] for axis in axes] not in ([PROJECT], [UNIT, PROJECT]):
            raise ValueError('expected component, or unit followed by component')
    elif using in ('sequence/factorial-normalized@1', 'sequence/successive-ratio@1'):
        if decl.get('index') not in names or set(decl) - fields - {'using', 'index', 'inputs'}:
            raise ValueError('invalid sequence declaration or index parameter')
        yield from _sequence(decl, rows, props, digits)
        return
    elif using == EVAL:
        fields.update(('using', 'at', 'variables', 'scale', 'normalise', 'polynomial-output'))
    elif affine:
        fields.update(('using', 'scale', 'offset', 'component', 'output'))
    elif single or scalar:
        fields.add('using')
    elif using == PROJECT:
        fields.update(('using', 'choices'))
        axes = [_axis({'name': 'component', 'using': using, 'choices': decl.get('choices')})]
    elif using == ENTROPY:
        fields.update(('using', 'input-unit', 'output-unit'))
        units = decl.get('input-unit'), decl.get('output-unit')
        if (not isinstance(units[0], str) or not re.fullmatch(r'nats(?:-per-[a-z0-9-]+)?', units[0])
                or units[1] != 'bits' + units[0][4:]):
            raise ValueError('entropy conversion needs matching nats and bits units')
    elif using == ROOTS:
        fields.update(('using', 'input', 'output', 'include'))
        if (decl.get('input', {'coefficient-ring': 'Q', 'variables': '1'}) not in
                ({'coefficient-ring': 'Q', 'variables': '1'}, {'coefficient-ring': 'Z', 'variables': '1'})
                or decl.get('include', ['multiplicity']) != ['multiplicity']
                or any({'domain': 'C', 'cardinality': 'zero-or-more', 'distinct-by': 'root'}.get(key)
                       != value for key, value in _mapping(output_spec, 'output').items())):
            raise ValueError('unsupported root declaration')
    else:
        raise ValueError('unsupported derived recipe operation: %r' % using)
    if set(decl) - fields:
        raise ValueError('unsupported library recipe fields: %s' % sorted(set(decl) - fields))
    axis_names = [axis[0] for axis in axes] + (['root'] if using == ROOTS else [])
    if names.intersection(axis_names) or len(set(axis_names)) != len(axis_names):
        raise ValueError('derived axis collides with a primary parameter or another axis')
    kind = props.get('type')
    allowed_types = ('Z[]', 'Q[]') if using == ROOTS else ('Z', 'Q', 'R') if using == ENTROPY or scalar else ('C',)
    if using == EVAL:
        allowed_types = ('Z[]', 'Q[]')
    if affine:
        allowed_types = ('Z', 'Q', 'R', 'C')
    if kind not in allowed_types:
        raise ValueError('incompatible primary type for the declared operation')
    select = decl.get('select', {})
    if not names.issuperset(select):
        raise ValueError('select refers to an unknown primary parameter')

    for row in rows:
        params = row['params']
        if not selected(select, params):
            continue
        rigour = row.get('rigour', props.get('rigour'))
        if rigour not in (RIGOUR_LEVELS if scalar or affine else COMPUTED_LEVELS):
            raise ValueError('missing/unsupported computational rigour')
        parents = {'source': params}
        if using == ROOTS:
            from ._derived_roots import complex_roots

            if rigour != 'exact' or not isinstance(row.get('number'), str):
                raise ValueError('roots require an exact stored polynomial')
            ring = 'Z' if kind == 'Z[]' else decl.get('input', {}).get('coefficient-ring', 'Q')
            for selector, value, multiplicity in complex_roots(row['number'], digits=digits,
                                                              coefficient_ring=ring):
                yield dict(key=dict(params, root=selector), parents=parents,
                           value=value, multiplicity=multiplicity)
            continue
        if row.get('type', kind) != kind:
            raise ValueError('source %r: conflicting row type; expected a %s table' % (params, kind))
        if using == EVAL:
            if 'number' not in row:
                continue
            result_type, encoding = evaluated_value(row['number'], decl, kind, ExactPolynomial)
            yield dict(key=params, parents=parents, value=dict(type=result_type, encoding=encoding, rigour=rigour))
            continue
        try:
            parts = numeric.parse(kind, row.get('number'))
        except ValueError as error:
            raise ValueError('source %r: %s' % (params, error)) from error
        if rigour == 'exact' and any(lower != upper for lower, upper in parts):
            raise ValueError('inexact primary encoding in an exact table')
        if affine:
            yield dict(key=params, parents=parents, value=numeric.affine(parts, decl, digits, rigour))
            continue
        if scalar:
            bounds = numeric.scalar_bounds(scalar, parts[0], digits)
            value = numeric.encode(bounds, digits, rigour)
            if scalar in ('negative', 'reciprocal') and kind in ('Z', 'Q'):
                value['type'] = kind if scalar == 'negative' else 'Q'
            yield dict(key=params, parents=parents, value=value)
            continue
        if using == ENTROPY:
            yield dict(key=params, parents=parents,
                       value=numeric.encode(numeric.in_bits(parts[0], digits), digits, rigour))
            continue
        if single:
            yield dict(key=params, parents=parents,
                       value=numeric.encode(numeric.project(parts, single, digits), digits, rigour))
            continue
        scales = [({}, parts)]
        if len(axes) == 2:
            name, _, units = axes[0]
            scales = [({name: unit}, tuple(numeric.in_bits(part, digits) for part in parts)
                       if unit == 'bits' else parts) for unit in units]
        name, _, components = axes[-1]
        for extra, scaled in scales:
            for component in components:
                bounds = numeric.project(scaled, component, digits)
                yield dict(key={**params, **extra, name: component}, parents=parents,
                           value=numeric.encode(bounds, digits, rigour))


def materialize(generator, document, digits):
    if 'Derived results' in document:
        raise ValueError('derived results belong in derived-values.jsonl, not in YAML')
    if 'Derived values' not in document:
        return []
    if type(digits) is not int or not 1 <= digits <= 500:
        raise ValueError('digits must be an integer from 1 to 500')
    section = _textual(document['Derived values'])
    compact = isinstance(section, list)
    if compact:
        section = {'recipes': expand(section, document.get('Parameters') or {}, document.get('Data properties') or {})}
    section = _mapping(section, 'Derived values')
    if set(section) - {'summary', 'recipes', 'aliases'}:
        raise ValueError('only inline declared recipes are supported')
    recipes = _mapping(section.get('recipes', {}), 'recipes')
    if not recipes:
        return []
    if len(recipes) > 128:
        raise ValueError('expected at most 128 recipes')
    parameters = _mapping(document.get('Parameters') or {}, 'Parameters')
    names = set(parameters)
    props = _mapping(_textual(document.get('Data properties', {})), 'Data properties')
    index = {}
    for original in _records(document, parameters):
        row = _textual(original)
        identity = _identity(row['params'])
        if names != set(row['params']) or identity in index:
            raise ValueError('incomplete or duplicate primary identity: %r' % (identity,))
        index[identity] = row
    result = []
    total_bytes = 0
    for slug, decl in recipes.items():
        _mapping(decl, 'recipe')
        if not compact and decl.get('using') == 'scalar/affine@1':
            raise ValueError('declare affine via the standard use: affine shorthand')
        if not compact and decl.get('using') == EVAL:
            raise ValueError('declare polynomial evaluation with use: eval')
        if (not SLUG.fullmatch(slug) or not isinstance(decl.get('title'), str)
                or not 0 < len(decl['title'].strip()) <= 256 or len(canonical(decl)) > 16384):
            raise ValueError('recipe requires a slug and title')
        if 'description' in decl and (not isinstance(decl['description'], str) or len(decl['description']) > 2048):
            raise ValueError('invalid recipe description')
        version = _positive(decl.get('version'), 'version')
        remaining = None
        if 'coverage' in decl:
            if decl['coverage'] != 'one-per-selected-source':
                raise ValueError('unknown derived coverage')
            select = decl.get('select', {}) if compact else dict(_identity(decl.get('select', {})))
            if not names.issuperset(select):
                raise ValueError('select refers to an unknown primary parameter')
            remaining = {identity for identity, row in index.items() if 'number' in row and
                         selected(select, row['params'])}
        custom = 'using' not in decl and 'axes' not in decl
        roles = set(_mapping(decl['inputs'], 'inputs')) if custom and 'inputs' in decl else None
        if custom:
            if not (decl.get('expression') or decl.get('evaluator')):
                raise ValueError('declare the custom expression or evaluator')
            rows = list(index.values())
            if compact and 'select' in decl:
                rows = [row for row in rows if selected(decl['select'], row['params'])]
            stream = generator.custom_derived_values(slug, deepcopy(decl), deepcopy(rows), digits=digits)
        else:
            rows = (row for row in index.values() if 'number' in row) if compact else index.values()
            stream = _library(decl, rows, names, props, digits)
        seen = set()
        for item in stream:
            _mapping(item, 'derived occurrence')
            if set(item) - {'parents', 'key', 'value', 'multiplicity'}:
                raise ValueError('unrecognised derived occurrence fields')
            key = _identity(item.get('key'))
            if key in seen:
                raise ValueError('duplicate derived result key: %r' % (key,))
            seen.add(key)
            parents = _mapping(item.get('parents'), 'parents')
            if remaining is not None:
                source = _identity(parents.get('source'))
                if source not in remaining:
                    raise ValueError('%s: source outside selection or already covered' % slug)
                remaining.remove(source)
            if not 0 < len(parents) <= 16 or (roles is not None and set(parents) != roles):
                raise ValueError('wrong or empty parent roles')
            inputs = []
            for role, params in parents.items():
                if not isinstance(role, str) or not ROLE.fullmatch(role):
                    raise ValueError('parent role must be named')
                source = index.get(_identity(params))
                if source is None or 'number' not in source:
                    raise ValueError('unknown primary identity for role %r' % role)
                inputs.append([role, source])
            value = _mapping(item.get('value'), 'value')
            if set(value) != {'type', 'encoding', 'rigour'} or value['rigour'] not in RIGOUR_LEVELS:
                raise ValueError('value must declare type, encoding and recognised rigour')
            if not isinstance(value['encoding'], str) or len(value['encoding']) > 4096:
                raise ValueError('invalid or oversized result encoding')
            if value['type'] in ('Z[]', 'Q[]'):
                if decl.get('using') != EVAL or not decl.get('polynomial-output'):
                    raise ValueError('polynomial output requires a polynomial substitution recipe')
                intervals = ()
            else:
                intervals = numeric.parse(value['type'], value['encoding'])
            if value['rigour'] == 'exact' and any(low != high for low, high in intervals):
                raise ValueError('exact rigour requires exact components')
            for _, source in inputs:
                level = source.get('rigour') or props.get('rigour')
                if level is None:
                    continue
                if (level not in RIGOUR_LEVELS or
                        (level == 'measured') != (value['rigour'] == 'measured') or
                        level in COMPUTED_LEVELS and
                        COMPUTED_LEVELS.index(level) > COMPUTED_LEVELS.index(value['rigour'])):
                    raise ValueError('incompatible rigour for a named primary input')
            if custom and 'output' in decl and 'type' in decl['output'] and value['type'] != decl['output']['type']:
                raise ValueError('value does not match declared output type')
            record = dict(recipe=slug, version=version, key=dict(key), parents=deepcopy(parents),
                          value=dict(value), inputs_sha256=hashlib.sha256(
                              canonical([decl, sorted(inputs, key=lambda pair: pair[0])])).hexdigest())
            if 'multiplicity' in item:
                record['multiplicity'] = _positive(item['multiplicity'], 'multiplicity')
            width = len(canonical(record))
            total_bytes += width + 1
            if len(result) >= MAX_RESULTS or width > 32768 or total_bytes > MAX_BYTES:
                raise ValueError('derived-values.jsonl exceeds revision attachment limits')
            result.append(record)
        if remaining:
            raise ValueError('%s: missing results for %d selected source(s)' % (slug, len(remaining)))
    return result
