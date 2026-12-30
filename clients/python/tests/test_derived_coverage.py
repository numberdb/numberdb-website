from fractions import Fraction

import pytest

from numberdb import Generator


def document(rule):
    return {'Parameters': {'n': {}}, 'Data properties': {'rigour': 'exact', 'type': 'Z'},
            'Numbers': {'6': '3', '1': '1', '4': '0', '2': '2', '5': '5'},
            'Derived values': {'recipes': {'example': dict(rule, version=1, title='Example')}}}


class Ratios(Generator):
    def custom_derived_values(self, recipe, declaration, rows, *, digits):
        by_index = {int(row['params']['n']): row for row in rows}
        for index, current in by_index.items():
            previous = by_index.get(index - 1)
            if previous is None or int(previous['number']) == 0:
                continue
            ratio = Fraction(int(current['number']), int(previous['number']))
            yield {'key': current['params'],
                   'parents': {'current': current['params'], 'previous': previous['params']},
                   'value': {'type': 'Q', 'encoding': str(ratio), 'rigour': 'exact'}}


def test_lagged_ratio_pairs_by_index_not_order_and_binds_both_parents():
    doc = document({'evaluator': 'successive-ratio', 'inputs': {'current': 'a_n', 'previous': 'a_(n-1)'}})
    values = {row['key']['n']: row for row in Ratios().derived_results(doc)}
    assert {index: row['value']['encoding'] for index, row in values.items()} == {'2': '2', '6': '3/5'}
    assert values['6']['parents'] == {'current': {'n': '6'}, 'previous': {'n': '5'}}
    doc['Numbers']['5'] = '7'
    changed = {row['key']['n']: row for row in Ratios().derived_results(doc)}
    assert changed['6']['inputs_sha256'] != values['6']['inputs_sha256']
    assert changed['2'] == values['2']


class Emit(Generator):
    indices = ('1',)

    def custom_derived_values(self, recipe, declaration, rows, *, digits):
        for ordinal, index in enumerate(self.indices):
            yield {'key': {'index': str(ordinal)}, 'parents': {'source': {'n': index}},
                   'value': {'type': 'Z', 'rigour': 'exact', 'encoding': '1'}}


def test_coverage_is_about_distinct_named_sources_not_counts_or_output_keys():
    doc = document({'evaluator': 'custom', 'coverage': 'one-per-selected-source', 'select': {'n': '1'}})
    generator = Emit()
    assert len(generator.derived_results(doc)) == 1
    for generator.indices in ((), ('1', '1'), ('2',)):
        with pytest.raises(ValueError, match='selected source|outside selection'):
            generator.derived_results(doc)
    doc['Derived values']['recipes']['example']['select'] = {'typo': '1'}
    with pytest.raises(ValueError, match='unknown primary parameter'):
        generator.derived_results(doc)
