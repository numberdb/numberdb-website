from copy import deepcopy
from fractions import Fraction
import pytest

from numberdb import Generator
from numberdb._derived_numeric import parse
from numberdb_recipe_schema import expand


def example(kind, numbers, views, parameters=('n',)):
    return {'Data properties': {'type': kind, 'rigour': 'exact'}, 'Derived values': views,
            'Parameters': {name: {'type': 'Z'} for name in parameters}, 'Numbers': numbers}


def test_four_independently_named_complex_views_with_no_redundant_key():
    table = example('C', {'1': '3+4i'}, ['real-part', 'imaginary-part', 'modulus', 'squared-modulus'])
    original = deepcopy(table)
    rows = Generator().derived_results(table)
    assert [(row['recipe'], row['value']['encoding']) for row in rows] == list(zip(
        table['Derived values'], ['3', '4', '5', '25']))
    assert all(row['key'] == row['parents']['source'] == {'n': '1'} and row['version'] == 1 for row in rows)
    assert table == original
    assert Generator().derived_results({**table, 'Derived values': ['real-part']}) == rows[:1]


def test_entropy_selection_and_ordered_axes():
    table = example('R', {'entropy': '1', 'radius': '5'},
                    [{'use': 'nats-to-bits', 'select': {'quantity': 'entropy'}}], ('quantity',))
    row, = Generator().derived_results(table)
    assert row['key'] == {'quantity': 'entropy'}
    assert row['value']['rigour'] == 'proven'
    table = example('C', {'1': '3+4i'}, [{'id': 'views', 'title': 'Views', 'axes': [
        {'unit': ['nats', 'bits']}, {'component': ['real-part', 'imaginary-part', 'squared-modulus']}]}])
    rows = Generator().derived_results(table)
    assert len(rows) == 6
    squared = next(row for row in rows if row['key']['unit'] == 'bits' and row['key']['component'] == 'modulus-squared')
    (low, high), = parse('R', squared['value']['encoding'])
    assert 52 < low <= high < 53


def test_sequence_views_bind_actual_predecessor_and_computation_group():
    table = example('Z', {'A': {'5': '44', '1': '0', '0': '1', '2': '1', '4': '9'}, 'B': {'3': '7'}},
                    [{'use': name, 'with': {'index': 'n'}} for name in ('factorial-normalized', 'successive-ratio')],
                    ('family', 'n'))
    rows = Generator().derived_results(table)
    assert {row['key']['n']: row['value']['encoding'] for row in rows if row['recipe'] == 'successive-ratio'} == {
        '1': '0', '5': '44/9'}
    ratio = next(row for row in rows if row['value']['encoding'] == '44/9')
    assert ratio['parents'] == {'current': {'family': 'A', 'n': '5'}, 'previous': {'family': 'A', 'n': '4'}}
    assert any(row['key'] == {'family': 'A', 'n': '5'} and row['value']['encoding'] == '11/30' for row in rows)
    table = example('R', {'0': '[-1,1]', '1': '2'}, [{'use': 'successive-ratio', 'with': {'index': 'n'}}])
    table['Data properties']['rigour'] = 'proven'
    with pytest.raises(ValueError, match='contains zero'):
        Generator().derived_results(table)


def test_custom_and_standard_views_can_coexist():
    class Special(Generator):
        def custom_derived_values(self, recipe, declaration, rows, *, digits):
            assert declaration['description'] == 'Twice the real part' and len(rows) == 1
            yield {'key': rows[0]['params'], 'parents': {'source': rows[0]['params']},
                   'value': {'encoding': '6', 'type': 'Z', 'rigour': 'exact'}}
    doc = example('C', {'1': '3+4i', '2': '0'}, ['real-part', {'id': 'twice-real', 'title': 'Example',
                  'select': {'n': '1'}, 'custom': {'definition': 'Twice the real part', 'type': 'Z'}}])
    assert len(Special().derived_results(doc)) == 3


@pytest.mark.parametrize('name,source,kind,result', [
    ('negative', '3', 'Z', '-3'), ('reciprocal', '-3/2', 'Q', '-2/3'),
    ('exp', '0', 'R', '1'), ('ln', '1', 'R', '0')])
def test_exact_scalar_operations(name, source, kind, result):
    row, = Generator().derived_results(example(kind, {'1': source}, [name]))
    assert row['value'] == {'type': kind, 'encoding': result, 'rigour': 'exact'}
    assert row['parents']['source'] == row['key']


def test_named_reciprocal_preserves_measured_interval():
    view = {'id': 'radius', 'use': 'reciprocal', 'title': 'Radius of convergence',
            'definition': r'The radius $\rho=1/\gamma$.'}
    doc = example('R', {'1': '[-4,-2]'}, [view])
    doc['Data properties']['rigour'] = 'measured'
    row, = Generator().derived_results(doc)
    assert row['recipe'] == 'radius' and row['value']['rigour'] == 'measured'
    assert parse('R', row['value']['encoding']) == ((Fraction(-1, 2), Fraction(-1, 4)),)


@pytest.mark.parametrize('name,source', [('reciprocal', '[-1,1]'), ('ln', '[0,2]'), ('exp', '10000')])
def test_undefined_scalar_refuses_whole_recipe(name, source):
    doc = example('R', {'1': source}, [name])
    doc['Data properties']['rigour'] = 'proven'
    with pytest.raises(ValueError):
        Generator().derived_results(doc)


def test_elementary_transcendentals_are_outward_rounded():
    for name, source, prefix in [('exp', '1', '2.71828182845904523536028747135266249775724709369995'),
                                 ('ln', '2', '0.69314718055994530941723212145817656807550013436025')]:
        row, = Generator().derived_results(example('Q', {'1': source}, [name]), digits=32)
        (lower, upper), = parse('R', row['value']['encoding'])
        assert lower <= Fraction(prefix) < Fraction(prefix) + Fraction(1, 10**50) <= upper
        assert upper - lower < Fraction(1, 10**30) and row['value']['rigour'] == 'proven'
    delta = Fraction(1, 10**180)
    row, = Generator().derived_results(example('Q', {'1': str(1 + delta)}, ['ln']))
    (lower, upper), = parse('R', row['value']['encoding'])
    assert 0 < lower <= delta / (1 + delta) < delta <= upper < 2 * delta


@pytest.mark.parametrize('views', [
    ['missing'], ['real-part', 'real-part'], [{'use': 'modulus', 'select': {'wrong': '1'}}],
    [{'use': 'real-part', 'with': {'option': 3}}], [{'use': 'real-part', 'title': ''}],
    [{'use': 'real-part', 'typo': True}], [{'use': 'modulus', 'axes': []}],
    [{'use': 'modulus', 'version': 2}],
    [{'use': 'complex-roots'}], [{'use': 'successive-ratio', 'with': {'index': 'k'}}],
])
def test_invalid_declarations_do_not_silently_yield_empty_results(views):
    with pytest.raises(ValueError):
        expand(views, {'n': {}}, {'type': 'C'})
