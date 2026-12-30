import json
from pathlib import Path
import runpy
import subprocess
import sys

from numberdb import Generator


EXAMPLE = Path(__file__).resolve().parents[3] / 'static/examples/derangement_views.py'


def test_downloadable_example_runs_standalone_and_agrees_with_client(tmp_path):
    directory = tmp_path / 'draft'
    subprocess.run([sys.executable, '-IS', str(EXAMPLE), '--output', str(directory)], check=True, cwd=tmp_path)
    tree = json.loads((directory / 'table.json').read_bytes())
    guide = runpy.run_path(str(EXAMPLE))

    class SequenceGenerator(Generator):
        def custom_derived_values(self, recipe, declaration, rows, *, digits):
            return guide['occurrences'](recipe, rows)

    results = (directory / 'derived-values.jsonl').read_bytes()
    assert SequenceGenerator().derived_results_jsonl(tree) == results
    assert (directory / 'generate.py').read_bytes() == EXAMPLE.read_bytes()
    assert json.loads((directory / 'primary.json').read_bytes()) == {
        key: value for key, value in tree.items() if key != 'Derived values'}
    values = {(row['recipe'], row['key']['n']): row['value']['encoding']
              for row in map(json.loads, results.splitlines())}
    assert values == {
        ('successive-ratio', '1'): '0', ('successive-ratio', '5'): '44/9',
        ('factorial-normalized', '0'): '1', ('factorial-normalized', '1'): '0',
        ('factorial-normalized', '2'): '1/2', ('factorial-normalized', '4'): '3/8',
        ('factorial-normalized', '5'): '11/30'}
