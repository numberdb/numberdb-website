from fractions import Fraction
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys

import pytest

from numberdb import Generator
from numberdb.components import main
from numberdb_recipe_schema import expand


def table(numbers, kind='C', rigour='proven'):
    return {'Title': 'Component controls', 'Parameters': {'n': {'type': 'Z'}},
            'Data properties': {'type': kind, 'rigour': rigour}, 'Numbers': numbers}


def read_json(path):
    return json.loads(path.read_text(encoding='utf-8'))


def records(output):
    return [json.loads(line) for line in (output / 'derived-values.jsonl').read_bytes().splitlines()]


def bounds(text):
    if text.startswith('['):
        return tuple(Fraction(part.strip()) for part in text[1:-1].split(','))
    return (Fraction(text),) * 2


def test_module_writes_ordinary_proposal_and_complete_table(tmp_path):
    source = tmp_path / 'input.json'
    original = table({'01': {'number': '3-i*4', 'comment': 'orientation α'}}, rigour='exact')
    source.write_text(json.dumps(original), encoding='utf-8')
    subprocess.run([sys.executable, '-m', 'numberdb.components', str(source),
                    '--components', 'real,imag,modulus,modulus-squared'],
                   cwd=Path(__file__).resolve().parents[1], check=True)
    output = tmp_path / 'input-components'
    candidate, proposal = read_json(output / 'table.json'), read_json(output / 'proposal.json')
    sidecar = (output / 'derived-values.jsonl').read_bytes()
    assert set(proposal) == {'recipes', 'files'}
    assert proposal['recipes'] == candidate['Derived values']
    assert proposal['files'] == {'derived-values.jsonl': sidecar.decode('utf-8')}
    assert sidecar == Generator().derived_results_jsonl(candidate)
    assert candidate.pop('Derived values') == ['real-part', 'imaginary-part', 'modulus', 'squared-modulus']
    assert candidate == original == read_json(source)
    rows = records(output)
    assert [row['value'] for row in rows] == [
        {'type': 'R', 'encoding': value, 'rigour': 'exact'} for value in ('3', '-4', '5', '25')]
    parent = dict(original['Numbers']['01'], params={'n': '01'})
    specs = expand(proposal['recipes'], original['Parameters'], original['Data properties'])
    for name, row in zip(proposal['recipes'], rows):
        pin = sha256(json.dumps([specs[name], [['source', parent]]], ensure_ascii=False,
                                sort_keys=True, separators=(',', ':')).encode()).hexdigest()
        assert row['recipe'] == name and row['version'] == 1 and row['inputs_sha256'] == pin
        assert row['parents'] == {'source': row['key']} == {'source': {'n': '01'}}


def test_yaml_preserves_lexemes_bounds_and_row_rigour(tmp_path):
    pytest.importorskip('yaml')
    source = tmp_path / 'input.yml'
    source.write_text("""Title: Example
Parameters: {word: {type: Symbolic}}
Data properties: {type: C, rigour: proven}
Data:
  001: {number: '-3/7 - i*[0.01,0.04]', rigour: assumed-bound}
  on: 0.000
  off: '[1/3,1/3] + i*[0,0]'
""", encoding='utf-8')
    main([str(source), '--components', 'real,imag', '--digits', '4'])
    output = tmp_path / 'input-components'
    values = {(row['key']['word'], row['recipe']): row['value'] for row in records(output)}
    assert values['001', 'real-part'] == dict(type='R', encoding='-3/7', rigour='assumed-bound')
    assert bounds(values['001', 'imaginary-part']['encoding']) == (Fraction('-0.04'), Fraction('-0.01'))
    assert values['001', 'imaginary-part']['rigour'] == 'assumed-bound'
    assert bounds(values['on', 'real-part']['encoding']) == (Fraction('-0.001'), Fraction('0.001'))
    assert values['on', 'imaginary-part'] == values['off', 'imaginary-part'] == dict(type='R', encoding='0', rigour='proven')
    assert values['off', 'real-part']['encoding'] == '1/3'
    assert read_json(output / 'table.json')['Data']['on'] == '0.000'


def test_source_limited_precision_without_an_admission_threshold(tmp_path):
    centre = '1.' + '2' * 89
    doc = table([{'params': {'n': '1'}, 'number': centre + '+i*0.1'}], rigour='heuristic')
    source, output = tmp_path / 'table.json', tmp_path / 'bundle'
    source.write_text(json.dumps(doc), encoding='utf-8')
    main([str(source), '--components', 'real,imag', '--digits', '90', '--out', str(output)])
    real, imag = [row['value'] for row in records(output)]
    assert bounds(real['encoding']) == (Fraction(centre) - Fraction(1, 10**89),
                                        Fraction(centre) + Fraction(1, 10**89))
    assert bounds(imag['encoding']) == (0, Fraction(1, 5))
    assert real['rigour'] == imag['rigour'] == 'heuristic'


@pytest.mark.parametrize('choices,slugs', [
    ('real', ['real-part']), ('imag', ['imaginary-part']), ('modulus', ['modulus']),
    ('modulus-squared', ['squared-modulus']), ('real,imag', ['real-part', 'imaginary-part']),
])
def test_separate_recipes_submitted_for_review(tmp_path, choices, slugs):
    source = tmp_path / 'input.json'
    source.write_text(json.dumps(table({'1': '3+4i'})))
    main([str(source), '--components', choices])
    assert read_json(tmp_path / 'input-components' / 'proposal.json')['recipes'] == slugs


def test_outward_rounding_does_not_collapse_a_narrow_box(tmp_path):
    source = tmp_path / 'table.json'
    source.write_text(json.dumps(table({'1': '[1.00301,1.00302] + i*[0,0.0001]'})))
    main([str(source), '--components', 'real,imag', '--digits', '2'])
    real, imag = records(tmp_path / 'table-components')
    assert bounds(real['value']['encoding']) == (1, Fraction(11, 10))
    assert bounds(imag['value']['encoding']) == (0, Fraction(1, 10000))


@pytest.mark.parametrize('doc,components,reason', [
    (table({'1': '1+i'}, kind='R'), 'imag', 'type: C'),
    (table({'1': '1+i', '2': {'type': 'Qp', 'number': '1'}}), 'imag', 'conflicting row type'),
    (table({'1': '1+i', '2': 'x^2+1'}), 'real', 'source'),
    (table({'1': {'equals': 'elsewhere'}}), 'imag', 'no primary values'),
    (table({'1': 0.0}), 'real', 'quote decimal'),
    (table({'1': '1.23(5)+i'}), 'imag', 'unsupported'),
    (table({'1': 'i'}, rigour='measured'), 'imag', 'rigour'),
    (table({}), 'imag', 'no primary values'),
    (table({'1': '1+i'}), 'real,real', 'distinct'),
    (table({'1': '1+i'}), 'arg', 'distinct'),
    ({**table({'1': '1+i'}), 'Derived values': {}}, 'real', 'existing'),
])
def test_refusal_has_no_partial_output(tmp_path, capsys, doc, components, reason):
    source = tmp_path / 'table.json'
    source.write_text(json.dumps(doc))
    with pytest.raises(SystemExit) as refusal:
        main([str(source), '--components', components])
    assert refusal.value.code == 2 and reason in capsys.readouterr().err
    assert list(tmp_path.iterdir()) == [source]


@pytest.mark.parametrize('ext,body', [
    ('yaml', 'Title: X\nNumbers: {x: 0, x: 3}\n'),
    ('json', '{"Title":"X","Numbers":{"x":0,"x":3}}'),
])
def test_duplicate_keys_refused_before_projection(tmp_path, capsys, ext, body):
    if ext == 'yaml':
        pytest.importorskip('yaml')
    source = tmp_path / ('input.' + ext)
    source.write_text(body)
    with pytest.raises(SystemExit):
        main([str(source), '--components', 'imag'])
    assert 'duplicate' in capsys.readouterr().err


def test_no_clobber_or_network(tmp_path, monkeypatch):
    import socket

    def forbidden(*args, **kwargs):
        pytest.fail('unexpected network or primary generator access')

    monkeypatch.setattr(socket, 'socket', forbidden)
    monkeypatch.setattr(Generator, 'all_entries', forbidden)
    monkeypatch.setattr(Generator, 'publish', forbidden)
    source = tmp_path / 'input.json'
    source.write_text(json.dumps(table({'0': '-i'})))
    args = [str(source), '--components', 'imag']
    main(args)
    output = tmp_path / 'input-components'
    old = (output / 'table.json').read_bytes()
    with pytest.raises(SystemExit):
        main(args)
    assert (output / 'table.json').read_bytes() == old
