"""Offline NumberDB tutorial. Run with Python 3; no credentials or network."""

import argparse
from fractions import Fraction
from hashlib import sha256
from itertools import permutations
import json
from math import factorial
from pathlib import Path


INDICES = (0, 1, 2, 4, 5)
RECIPES = {
    'successive-ratio': {
        'version': '1', 'title': 'Successive ratio of derangement counts',
        'description': 'D(n) / D(n-1), with n={current.params.n}.',
        'evaluator': 'successive-ratio', 'inputs': {'current': 'D(n)', 'previous': 'D(n-1)'},
        'output': {'type': 'Q'}},
    'factorial-normalized': {
        'version': '1', 'title': 'Probability of a derangement',
        'description': 'D(n) / n!, with n={source.params.n} from the source entry.',
        'evaluator': 'factorial-normalized', 'coverage': 'one-per-selected-source',
        'inputs': {'source': 'D(n)'}, 'output': {'type': 'Q'}},
}


def document():
    counts = [1, 0]
    for index in range(2, max(INDICES) + 1):
        counts.append((index - 1) * (counts[-1] + counts[-2]))
    return {
        'Title': 'Derangement counts (worked example)',
        'Definition': 'The entry $D(n)$ counts permutations of $n$ objects with no fixed point, '
                      'including the empty permutation. The derived probability is $D(n)/n!$. '
                      'The successive ratio is $D(n)/D(n-1)$ when both entries exist and the denominator is nonzero.',
        'Parameters': {'n': {'type': 'Z', 'title': 'number of objects'}},
        'Data properties': {'type': 'Z', 'rigour': 'exact', 'complete': 'no',
                            'complete-note': 'Tutorial sample; index 3 is deliberately omitted.'},
        'Derived values': {'recipes': RECIPES},
        'Numbers': {str(index): str(counts[index]) for index in INDICES},
    }


def occurrences(recipe, rows):
    by_index = {int(row['params']['n']): row for row in rows}
    for index, row in sorted(by_index.items()):
        params = row['params']
        numerator = int(row['number'])
        if recipe == 'successive-ratio':
            previous = by_index.get(index - 1)
            if previous is None or int(previous['number']) == 0:
                continue
            parents = {'current': params, 'previous': previous['params']}
            denominator = int(previous['number'])
        elif recipe == 'factorial-normalized':
            parents = {'source': params}
            denominator = factorial(index)
        else:
            raise ValueError('unknown recipe')
        yield {'key': params, 'parents': parents,
               'value': {'type': 'Q', 'rigour': 'exact', 'encoding': str(Fraction(numerator, denominator))}}


def canonical(record):
    return json.dumps(record, sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode()


def tutorial_sidecar(doc):
    """Only for this bare one-index integer example; not a generic YAML flattener."""
    rows = {index: {'params': {'n': index}, 'number': text} for index, text in doc['Numbers'].items()}
    lines = []
    for recipe, declaration in doc['Derived values']['recipes'].items():
        for item in occurrences(recipe, rows.values()):
            inputs = [[role, rows[params['n']]] for role, params in sorted(item['parents'].items())]
            pin = sha256(canonical([declaration, inputs])).hexdigest()
            lines.append(canonical(dict(item, recipe=recipe, version=1, inputs_sha256=pin)) + b'\n')
    return b''.join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, help='create a NEW directory of draft files; never upload')
    options = parser.parse_args()
    doc = document()
    for index in INDICES:
        actual = sum(all(position != value for position, value in enumerate(order))
                     for order in permutations(range(index)))
        if actual != int(doc['Numbers'][str(index)]):
            raise ValueError(f'failed independent permutation count at {index}')
    sidecar = tutorial_sidecar(doc)
    for record in map(json.loads, sidecar.splitlines()):
        print(f"{record['recipe']} n={record['key']['n']}: {record['value']['encoding']}")
    if options.output is not None:
        options.output.mkdir()
        for name, tree in [('table.json', doc), ('primary.json', {key: value for key, value in doc.items()
                                                                  if key != 'Derived values'})]:
            (options.output / name).write_text(json.dumps(tree, indent=2) + '\n', encoding='utf-8')
        (options.output / 'derived-values.jsonl').write_bytes(sidecar)
        (options.output / 'generate.py').write_bytes(Path(__file__).read_bytes())


if __name__ == '__main__':
    main()
