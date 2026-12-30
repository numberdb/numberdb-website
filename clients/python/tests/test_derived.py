"""Offline SDK contract: original row addresses, revision pins and enclosures."""

from copy import deepcopy
from decimal import Decimal, localcontext
from fractions import Fraction
from hashlib import sha256
import json
import socket

import pytest

from numberdb import Generator


def document(rule, numbers, kind='C', rigour='exact', parameters=()):
    return {
        'Derived values': {'recipes': {'local-rule': {'title': 'Quantity', 'version': 1, **rule}}},
        'Parameters': dict.fromkeys(parameters, {}),
        'Data properties': {'type': kind, 'rigour': rigour},
        'Numbers': numbers,
    }


PROJECT = {'using': 'complex/project@1', 'choices': ['real', 'imag', 'modulus', 'modulus-squared']}
ENTROPY = {'using': 'entropy/nats-to-bits@1', 'input-unit': 'nats-per-iteration',
           'output-unit': 'bits-per-iteration'}
UNIT_AXIS = {'name': 'log-unit', 'using': 'log-unit/from-nats@1', 'choices': ['nats', 'bits']}
COMPONENT_AXIS = {'name': 'component', **PROJECT}


def bounds(record):
    text = record['value']['encoding']
    if text.startswith('['):
        return tuple(Fraction(part.strip()) for part in text[1:-1].split(','))
    return Fraction(text), Fraction(text)


def test_projection_exact_and_jsonl_independent_of_primary_and_network(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail('derived pass fetched or generated primary entries')

    monkeypatch.setattr(socket, 'getaddrinfo', forbidden)
    monkeypatch.setattr(Generator, 'all_entries', forbidden)
    monkeypatch.setattr(Generator, 'publish', forbidden)
    tree = document(PROJECT, {'α': '3-i*4'}, parameters=['$n$'])
    original = deepcopy(tree)
    generator = Generator()
    rows = generator.derived_results(tree)
    assert [row['value'] for row in rows] == [
        dict(type='R', encoding=value, rigour='exact') for value in ('3', '-4', '5', '25')]
    for row, choice in zip(rows, PROJECT['choices']):
        assert row['key'] == {'$n$': 'α', 'component': choice}
        assert row['parents'] == {'source': {'$n$': 'α'}}
    payload = generator.derived_results_jsonl(tree)
    assert payload.endswith(b'\n') and 'α'.encode() in payload
    assert [json.loads(line) for line in payload.splitlines()] == rows
    assert tree == original
    assert generator.derived_results_jsonl({'Numbers': []}) == b''
    with pytest.raises(ValueError, match='JSONL|jsonl'):
        generator.derived_results({**tree, 'Derived results': rows})


def test_pin_matches_canonical_flat_row_and_baseloader():
    tree = document({'using': 'complex/project@1', 'choices': ['imag']}, {
        ' 01,  2': {'comment': 'β', 'numbers': {'+04': {'number': '3+4i', 'proof': ['λ', 7]}}}},
        parameters=['$n$', 'm', 'x'])
    tree['Display properties'] = {'group parameters': [['$n$', 'm'], ['x']]}
    original = Generator().derived_results(tree)[0]
    data = ('[{"choices":["imag"],"title":"Quantity","using":"complex/project@1","version":"1"},'
            '[["source",{"comment":"β","number":"3+4i","params":{"$n$":"01","m":"2","x":"+04"},'
            '"proof":["λ","7"]}]]]')
    assert original['inputs_sha256'] == sha256(data.encode('utf8')).hexdigest()
    del tree['Numbers']
    tree['Data'] = [json.loads(data)[1][0][1]]
    tree['Derived values']['recipes']['local-rule']['version'] = '1'
    assert Generator().derived_results(tree) == [original]
    tree['Data'][0]['comment'] += '!'
    assert Generator().derived_results(tree)[0]['inputs_sha256'] != original['inputs_sha256']
    tree['Data'][0]['comment'] = 'β'
    tree['Derived values']['recipes']['local-rule']['title'] += '!'
    assert Generator().derived_results(tree)[0]['inputs_sha256'] != original['inputs_sha256']


def test_modulus_encloses_rectangle_crossing_axes_and_irrational_exact_point():
    tree = document(PROJECT, ['[-1, 1] + i*[-2, 2]'], rigour='assumed-bound')
    modulus, squared = Generator().derived_results(tree, digits=18)[-2:]
    lower, upper = bounds(modulus)
    assert lower == 0 and 5 < upper ** 2 < Fraction(5000001, 1000000)
    assert bounds(squared) == (0, 5) and modulus['value']['rigour'] == 'assumed-bound'
    tree = document(PROJECT, ['1+i'])
    modulus = Generator().derived_results(tree, digits=35)[2]
    lower, upper = bounds(modulus)
    assert lower ** 2 < 2 < upper ** 2 and upper - lower < Fraction('1e-33')
    assert modulus['value']['rigour'] == 'proven'


def test_unit_then_component_handles_negative_and_squared_units():
    tree = document({'axes': [UNIT_AXIS, COMPONENT_AXIS]}, ['3-4i'])
    rows = Generator().derived_results(tree, digits=55)
    assert len(rows) == 8
    assert [row['key']['log-unit'] for row in rows] == ['nats'] * 4 + ['bits'] * 4
    with localcontext() as context:
        context.prec = 100
        scale = Fraction(1, 1) / Fraction(Decimal(2).ln())
    for row, expected in zip(rows[4:], (3 * scale, -4 * scale, 5 * scale, 25 * scale**2)):
        lower, upper = bounds(row)
        assert lower < expected < upper and upper - lower < Fraction('1e-50')
    assert all(row['value']['rigour'] == 'proven' for row in rows[4:])


def test_entropy_encloses_whole_decimal_not_midpoint_or_requested_precision():
    tree = document({**ENTROPY, 'select': {'quantity': 'entropy'}},
                    {'mean': 'unused', 'entropy': '0.693'}, 'R',
                    'heuristic (agreement-checked)', ['quantity'])
    row, = Generator().derived_results(tree, digits=60)
    assert row['key'] == {'quantity': 'entropy'}
    assert row['value']['rigour'] == 'heuristic (agreement-checked)'
    lower, upper = bounds(row)
    with localcontext() as context:
        context.prec = 100
        factor = Fraction(1) / Fraction(Decimal(2).ln())
    assert lower <= Fraction('0.692') * factor < 1 < Fraction('0.694') * factor <= upper
    assert upper - lower < Fraction('0.003')


class Differences(Generator):
    def custom_derived_values(self, recipe, declaration, rows, *, digits):
        by_name = {row['params']['n']: row for row in rows}
        for left, right in [('03', '5'), ('5', '5')]:
            roles = {'right': by_name[right]['params'], 'left': by_name[left]['params']}
            diff = Fraction(int(by_name[right]['number']) - int(by_name[left]['number']), 2)
            for output in ('up', 'down'):
                yield {'parents': roles, 'key': {'n': left, 'orientation': output},
                       'value': {'type': 'Q', 'rigour': 'exact',
                                 'encoding': str(diff if output == 'up' else -diff)},
                       'multiplicity': 2}


def test_custom_two_roles_repeated_parent_distinct_keys_and_stable_pin():
    decl = {'inputs': {'left': {}, 'right': {}}, 'output': {'type': 'Q'}, 'evaluator': 'differences-v1'}
    tree = document(decl, {'5': 25, '03': 9}, 'Z', parameters=['n'])
    rows = Differences().derived_results(tree)
    recipe = {'title': 'Quantity', 'version': '1', **decl}
    sources = [['left', {'params': {'n': '03'}, 'number': '9'}],
               ['right', {'params': {'n': '5'}, 'number': '25'}]]
    expected = sha256(json.dumps([recipe, sources], sort_keys=True, ensure_ascii=False,
                                 allow_nan=False, separators=(',', ':')).encode()).hexdigest()
    assert [row['value']['encoding'] for row in rows] == ['8', '-8', '0', '0']
    assert rows[0]['inputs_sha256'] == rows[1]['inputs_sha256'] == expected
    assert rows[1]['key'] != rows[0]['key'] and rows[0]['multiplicity'] == 2
    assert rows[2]['parents'] == {'left': {'n': '5'}, 'right': {'n': '5'}}
    tree['Numbers'] = dict(reversed(list(tree['Numbers'].items())))
    assert Differences().derived_results(tree) == rows


@pytest.mark.parametrize('rule,kind,number', [
    ({'using': 'unreviewed@99'}, 'R', '1'), ({'axes': []}, 'C', '1'),
    ({**PROJECT, 'choices': ['norm']}, 'C', '1'),
    ({**PROJECT, 'choices': ['real', 'real']}, 'C', '1'),
    ({'axes': [COMPONENT_AXIS, UNIT_AXIS]}, 'C', '1'),
    ({'axes': [UNIT_AXIS, COMPONENT_AXIS]}, 'R', '1'),
    ({**ENTROPY, 'input-unit': 'bits-per-site'}, 'R', '1'),
    ({**ENTROPY, 'output-unit': 'bits-per-cell'}, 'R', '1'),
    ({**ENTROPY, 'input-unit': False}, 'R', '1'), (ENTROPY, 'C', '1+i'),
    (PROJECT, 'R', '1'), (PROJECT, 'C', '1.234(5)'),
    (PROJECT, 'C', '1.5'), (PROJECT, 'C', 'NaN'), (PROJECT, 'C', '2+i*1/0'),
    (PROJECT, 'C', '[2, 1]'), (PROJECT, 'C', '1e9999999'),
    (PROJECT, 'C', 0.5), (PROJECT, 'C', True), ({**PROJECT, 'version': True}, 'C', '1'),
])
def test_refuses_inapplicable_or_ambiguous_math(rule, kind, number):
    with pytest.raises(ValueError):
        Generator().derived_results(document(rule, [number], kind))


def test_duplicate_primary_and_axis_collision_refused():
    with pytest.raises(ValueError, match='duplicate primary'):
        Generator().derived_results(document(PROJECT, ['1+i', '2+i']))
    with pytest.raises(ValueError, match='collides'):
        Generator().derived_results(document(PROJECT, {'a': '1+i'}, parameters=['component']))


def test_row_level_rigour_is_the_actual_source_level():
    tree = document(PROJECT, [{'params': {}, 'number': '3-4i', 'rigour': 'heuristic'}])
    assert {row['value']['rigour'] for row in Generator().derived_results(tree)} == {'heuristic'}
    tree['Numbers'][0]['rigour'] = 'measured'
    with pytest.raises(ValueError, match='rigour'):
        Generator().derived_results(tree)


def test_empty_root_family_and_inapplicable_root_family_are_distinct():
    tree = document({'using': 'polynomial/complex-roots@1'}, ['3'], 'Z[]')
    assert Generator().derived_results_jsonl(tree) == b''
    tree['Numbers'] = ['0']
    with pytest.raises(ValueError, match='infinitely many'):
        Generator().derived_results_jsonl(tree)


def test_root_library_binding_keeps_selector_typed_value_and_multiplicity(monkeypatch):
    def isolated(value, *, digits, coefficient_ring):
        assert (value, digits, coefficient_ring) == ('(x-1)^2', 30, 'Z')
        return (('root-a', {'type': 'Z', 'encoding': '1', 'rigour': 'exact'}, 2),)

    monkeypatch.setattr('numberdb._derived_roots.complex_roots', isolated)
    tree = document({'using': 'polynomial/complex-roots@1'}, {'p': '(x-1)^2'}, 'Z[]',
                    parameters=['example'])
    root, = Generator().derived_results(tree, digits=30)
    assert root['key'] == {'example': 'p', 'root': 'root-a'}
    assert root['value']['type'] == 'Z' and root['multiplicity'] == 2


@pytest.mark.parametrize('change', ['missing', 'roles', 'collision', 'key', 'type', 'narrow',
                                    'rigour', 'multiplicity', 'override-pin', 'float'])
def test_custom_wire_refusals(change):
    class Invalid(Generator):
        def custom_derived_values(self, recipe, declaration, rows, *, digits):
            item = dict(key={}, parents={'left': {}},
                        value={'type': 'R', 'encoding': '2', 'rigour': 'proven'})
            if change == 'missing':
                item['parents']['left'] = {'i': '1'}
            if change == 'roles':
                item['parents'] = {'right': {}}
            if change == 'collision':
                yield item
            if change == 'key':
                item['key'] = {'i': 1}
            if change == 'type':
                item['value']['type'] = 'Q'
            if change == 'narrow':
                item['value'].update(rigour='exact', encoding='2.0')
            if change == 'rigour':
                item['value']['rigour'] = 'exact'
            if change == 'multiplicity':
                item['multiplicity'] = False
            if change == 'override-pin':
                item['inputs_sha256'] = 'f' * 64
            if change == 'float':
                item['value']['encoding'] = 2.0
            yield item

    tree = document({'inputs': {'left': {}}, 'output': {'type': 'R'},
                     'evaluator': 'test'}, ['2.0'], 'R', 'proven')
    with pytest.raises(ValueError):
        Invalid().derived_results(tree)
