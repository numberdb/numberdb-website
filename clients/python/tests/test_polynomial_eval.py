import pytest

from numberdb import Generator
from numberdb_recipe_schema import expand


def values(at, numbers, *, variables=None, kind='Z[]'):
    options = {'at': at}
    if variables is not None:
        options['variables'] = variables
    doc = {'Data properties': {'type': kind, 'rigour': 'exact'}, 'Parameters': {'n': {'type': 'Z'}},
           'Numbers': dict(enumerate(numbers)), 'Derived values': [{'use': 'eval', 'with': options}]}
    rows = Generator().derived_results(doc)
    assert all(row['key'] == row['parents']['source'] for row in rows)
    return [(row['value']['type'], row['value']['encoding']) for row in rows]


def test_counts_constants_zero_and_fractions():
    assert values(1, ['x^2 + 3*x', '0', '4']) == [('Z', '4'), ('Z', '0'), ('Z', '4')]
    assert values('-0.5', ['(1-x)^2', '-x^2/2'], kind='Q[]') == [('Q', '9/4'), ('Q', '-1/8')]
    assert values(['1/2'], ['2*x', 'x']) == [('Z', '1'), ('Q', '1/2')]
    assert values([2, 3], ['x-y', 'x', 'y', '1'], variables=['y', 'x']) == [
        ('Z', '1'), ('Z', '3'), ('Z', '2'), ('Z', '1')]


@pytest.mark.parametrize('options', [{}, {'at': []}, {'at': [2, 3]}, {'at': 1, 'variables': ['x','y']},
                                     {'at': [2, 3], 'variables': ['x', 'x']}, {'at': '1/0'}, {'at': True},
                                     {'at': 0.5}, {'at': 'ln(2)'}, {'at': 1, 'surprise': 1}])
def test_refuse_ambiguous_or_nonexact_points(options):
    with pytest.raises(ValueError):
        expand([{'use': 'eval', 'with': options}], {}, {'type': 'Q[]'})


@pytest.mark.parametrize('text', ['x+y', '1/x', 'x^-2', 'x^900000', 'f(x)', 'x//2', 'x**2'])
def test_refuse_nonpolynomial_mismatched_or_out_of_budget(text):
    with pytest.raises(ValueError):
        values(1, [text], variables=['x'])


def test_wrong_source_type_and_named_selection():
    with pytest.raises(ValueError):
        values(1, ['2'], kind='R')
    doc = {'Data properties': {'type': 'Z[]', 'rigour': 'proven'}, 'Parameters': {'n': {'type': 'Z'}},
           'Numbers': {'0': '1', '1': 'x+1'}, 'Derived values': [
               {'use': 'eval', 'id': 'count', 'select': {'n': '1'}, 'with': {'at': 1}}]}
    row, = Generator().derived_results(doc)
    assert (row['recipe'], row['key'], row['value']) == ('count', {'n': '1'}, {
        'type': 'Z', 'encoding': '2', 'rigour': 'proven'})


def transform(options, numbers, kind='Q[]'):
    document = {'Data properties': {'type': kind, 'rigour': 'exact'}, 'Parameters': {'n': {'type': 'Z'}},
                'Numbers': dict(enumerate(numbers)), 'Derived values': [{'use': 'eval', 'with': options}]}
    return [(row['value']['type'], row['value']['encoding']) for row in Generator().derived_results(document)]


def test_polynomial_view_preserves_constants_and_uses_simultaneous_substitution():
    assert transform({'at': '2*x-1'}, ['0', '1', '(3*x^2-1)/2']) == [
        ('Z[]', '0'), ('Z[]', '1'), ('Z[]', '6*x^2 - 6*x + 1')]
    assert transform({'variables': ['x', 'y'], 'at': ['y', 'x']}, ['x - 2*y', 'x']) == [
        ('Z[]', '-2*x + y'), ('Z[]', 'y')]
    assert transform({'variables': ['x', 'y'], 'at': [2, 'y^2']}, ['x*y + 1']) == [('Z[]', '2*y^2 + 1')]


def test_normalise_monic_and_exact_scale():
    assert transform({'normalise': 'monic'}, ['-4', '3-6*t^3']) == [('Z[]', '1'), ('Q[]', 't^3 - 1/2')]
    assert transform({'normalise': 'monic', 'at': '2*x-1'}, ['(3*x^2-1)/2']) == [('Q[]', 'x^2 - x + 1/6')]
    assert transform({'scale': '1/2', 'at': 'x+1'}, ['x']) == [('Q[]', '1/2*x + 1/2')]
    assert transform({'scale': '1/2', 'at': 1}, ['x']) == [('Q', '1/2')]


def test_expanded_output_is_readable_at_the_same_budgets():
    for polynomial in ('10^300 * 10^300 * x', ' + '.join('x^%d' % power for power in range(300))):
        first = transform({'at': 'x'}, [polynomial])
        assert transform({'at': 'x'}, [first[0][1]]) == first


@pytest.mark.parametrize('options,numbers', [
    ({'normalise': 'monic'}, ['x-x']), ({'normalise': 'monic'}, ['x+y']),
    ({'normalise': 'monic', 'at': 1}, ['x']), ({'normalise': 'monic', 'scale': 2}, ['x']),
    ({'at': '(x+y)^4096'}, ['x']), ({'at': '1/x'}, ['x']), ({'at': 'x', 'scale': 'n'}, ['x']),
])
def test_refuse_undefined_ambiguous_or_oversized_substitution(options, numbers):
    with pytest.raises(ValueError):
        transform(options, numbers)
