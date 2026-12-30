from fractions import Fraction

import numberdb


def test_derived_hits_are_separate_and_refined():
    hits = [{'value_type': 'R', 'encoding': '[2,3]', 'url': '/mock-a'},
            {'value_type': 'Q', 'encoding': '5/2', 'url': '/mock-b'}]

    class Client:
        as_sage = False

        def request(self, path, params):
            return {'derived_results': hits}

    found = numberdb.search_text('2.01', client=Client())
    assert list(found) == [] and found.total == 2
    assert found.derived_results == hits
    refined = numberdb._refine(found, Fraction(2), Fraction(201, 100))
    assert refined.derived_results == hits[:1] and refined.total == 1
