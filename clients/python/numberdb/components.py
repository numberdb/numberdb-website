"""Prepare complex components from a local NumberDB table, without uploading it."""

import argparse
import json
from pathlib import Path
from typing import Any, Dict

from numberdb_recipe_schema import COMPONENT
from ._generate import Generator


VIEW_NAMES = {choice: name for name, choice in COMPONENT.items()}


def _unique_mapping(pairs):
    result = {}
    for name, value in pairs:
        if name in result:
            raise ValueError('duplicate document key: %r' % name)
        result[name] = value
    return result


def _refuse_decimal(token):
    raise ValueError('quote decimal values in JSON to preserve their precision: %s' % token)


def _read_document(path: Path) -> Dict[str, Any]:
    suffix = path.suffix.lower()
    if suffix not in ('.yaml', '.yml', '.json') or not path.is_file():
        raise ValueError('expected a local .yaml, .yml or .json table file')
    with path.open('rb') as stream:
        raw = stream.read(8 * 1024 * 1024 + 1)
    if len(raw) > 8 * 1024 * 1024:
        raise ValueError('table file exceeds 8 MiB')
    source = raw.decode('utf-8-sig')
    if suffix == '.json':
        document = json.loads(source, object_pairs_hook=_unique_mapping,
                              parse_float=_refuse_decimal, parse_constant=_refuse_decimal)
    else:
        try:
            import yaml
        except ImportError as error:
            raise ValueError('YAML needs PyYAML (install the yaml extra), or use JSON') from error

        class TableLoader(yaml.BaseLoader):
            def construct_mapping(self, node, deep=False):
                return _unique_mapping(self.construct_pairs(node, deep=deep))

            def compose_node(self, parent, index):
                if self.check_event(yaml.AliasEvent):
                    raise ValueError('expand YAML aliases before preparing components')
                return super().compose_node(parent, index)

        try:
            document = yaml.load(source, Loader=TableLoader)
        except yaml.YAMLError as error:
            raise ValueError('invalid table YAML: %s' % error) from error
    if not isinstance(document, dict) or not isinstance(document.get('Title'), str):
        raise ValueError('expected a full saved table document with a Title')
    if len(document.keys() & {'Numbers', 'Data'}) != 1:
        raise ValueError('expected one primary block: Numbers or Data')
    if not isinstance(document.get('Numbers', document.get('Data')), (dict, list)):
        raise ValueError('expected primary rows in a mapping or list')
    if 'Derived values' in document or 'Derived results' in document:
        raise ValueError('refusing to replace existing derived declarations or results')
    props = document.get('Data properties')
    if not isinstance(props, dict) or props.get('type') != 'C':
        raise ValueError('complex components require Data properties: type: C')
    return document


def _json_bytes(value):
    return (json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + '\n').encode('utf-8')


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('table', type=Path, help='full saved table (.yaml, .yml or .json)')
    parser.add_argument('--components', required=True,
                        help='comma-separated choices: ' + ', '.join(VIEW_NAMES))
    parser.add_argument('--digits', type=int, default=100,
                        help='outward rounding budget (1–500, default 100); not a precision claim')
    parser.add_argument('--out', type=Path,
                        help='new directory (default: <table stem>-components beside input)')
    args = parser.parse_args(argv)
    try:
        choices = [choice.strip() for choice in args.components.split(',')]
        if any(choice not in VIEW_NAMES for choice in choices) or len(set(choices)) != len(choices):
            raise ValueError('choose distinct components from: ' + ', '.join(VIEW_NAMES))
        document = _read_document(args.table)
        recipes = [VIEW_NAMES[choice] for choice in choices]
        document['Derived values'] = recipes
        sidecar = Generator().derived_results_jsonl(document, digits=args.digits)
        if not sidecar:
            raise ValueError('no primary values to project')
        files = {
            'table.json': _json_bytes(document),
            'derived-values.jsonl': sidecar,
            'proposal.json': _json_bytes({'recipes': recipes,
                                          'files': {'derived-values.jsonl': sidecar.decode('utf-8')}}),
        }
        output = args.out or args.table.with_name(args.table.stem + '-components')
        output.mkdir(mode=0o700)
        for name, content in files.items():
            with (output / name).open('xb') as stream:
                stream.write(content)
    except (OSError, ValueError, TypeError, KeyError, ArithmeticError, RecursionError) as error:
        parser.exit(2, 'components: %s\n' % error)
    print('Prepared %d occurrences in %s. Outward rounding budget: %d digits, '
          'not a claim about source accuracy. Nothing uploaded.'
          % (sidecar.count(b'\n'), output, args.digits))


if __name__ == '__main__':
    main()
