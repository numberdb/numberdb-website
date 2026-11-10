"""Content-write declarations, tested at the transport boundary without a server."""

import io
import json

import pytest

import numberdb
from numberdb._write import PROVENANCE, attach, check_writable, submit_entries


CONTENT_PATHS = (
    '/api/tables',
    '/api/table/7',
    '/api/table/T7',
    '/api/table/t7',
    '/api/table/0/entries',
    '/api/table/T7/entries',
    '/api/table/7/file/generate.py',
    '/api/table/T7/file/helpers/source.py',
)


class RecordingServer:
    def __init__(self):
        self.requests = []
        self.document = {'Title': 'Probe', 'Numbers': []}
        self.client = numberdb.Client(api_key='test-key',
                                      base_url='http://server/',
                                      opener=self.opener)

    def opener(self, request, timeout=None):
        self.requests.append(request)
        payload = (self.document if request.data is None else
                   {'tid': 'T7', 'revision': 'r1', 'ok': True})
        return io.BytesIO(json.dumps(payload).encode('utf8'))


@pytest.fixture
def server():
    return RecordingServer()


@pytest.fixture
def generator(tmp_path, monkeypatch):
    monkeypatch.setenv('NUMBERDB_CACHE', str(tmp_path / 'cache'))

    class Probe(numberdb.Generator):
        table = 'T7'
        parameters = ('n',)
        type = 'Z'

        def __init__(self):
            self.computed = []

        def enumerate(self):
            yield {'n': 1}

        def value(self, params, digits):
            self.computed.append(params)
            return 1

    return Probe()


def headers_of(request):
    return {name.lower(): value for name, value in request.header_items()}


def declare(monkeypatch, engine='codex-cli', model='gpt-5.2'):
    monkeypatch.setenv('NUMBERDB_ENGINE', engine)
    monkeypatch.setenv('NUMBERDB_MODEL', model)


@pytest.mark.parametrize('path', CONTENT_PATHS)
@pytest.mark.parametrize('method', ['POST', 'PUT'])
def test_campaign_provenance_reaches_every_content_write(
        server, monkeypatch, path, method):
    expected = {}
    for variable, header in PROVENANCE:
        value = 'declared-' + variable.lower()
        monkeypatch.setenv(variable, value)
        expected[header.lower()] = value

    server.client.submit(path, 'document', method=method)

    request = server.requests[0]
    assert request.get_method() == method
    assert request.data == b'document'
    headers = headers_of(request)
    assert expected.items() <= headers.items()
    assert headers['x-numberdb-client'] == (
        'numberdb-python/' + numberdb.__version__)
    assert headers['x-produced-by'] == 'numberdb-python'
    assert headers['authorization'] == 'Bearer test-key'


@pytest.mark.parametrize('path', CONTENT_PATHS)
@pytest.mark.parametrize('method', ['POST', 'PUT'])
def test_missing_declaration_fails_without_network(server, path, method):
    with pytest.raises(numberdb.NumberDBError) as raised:
        server.client.submit(path, 'document', method=method)

    message = str(raised.value)
    for expected in ('NUMBERDB_ENGINE', 'NUMBERDB_MODEL', 'X-Engine',
                     'X-Model', 'none'):
        assert expected in message
    assert server.requests == []


@pytest.mark.parametrize('path', CONTENT_PATHS)
@pytest.mark.parametrize('method', ['POST', 'PUT'])
@pytest.mark.parametrize('declaration', [
    {'x-EnGiNe': 'codex-cli', 'X-MODEL': 'gpt-5.2'},
    {'x-EnGiNe': ' none ', 'X-MODEL': 'NONE'},
])
def test_explicit_header_pairs_need_no_environment(
        server, path, method, declaration):
    original = dict(declaration)
    server.client.submit(path, 'document', declaration, method=method)
    headers = headers_of(server.requests[0])
    assert headers['x-engine'] == declaration['x-EnGiNe'].strip()
    assert headers['x-model'] == declaration['X-MODEL'].lower()
    assert declaration == original


def test_non_ai_environment_is_explicit_and_normalised(server, monkeypatch):
    declare(monkeypatch, ' NONE ', ' none ')
    server.client.submit('/api/tables', '{}')
    headers = headers_of(server.requests[0])
    assert headers['x-engine'] == headers['x-model'] == 'none'


@pytest.mark.parametrize('missing', ['ENGINE', 'MODEL'])
@pytest.mark.parametrize('source', ['environment', 'headers'])
def test_partial_declarations_are_not_inferred(server, monkeypatch, missing, source):
    declaration = {'X-Engine': 'codex-cli', 'X-Model': 'gpt-5.2'}
    del declaration['X-' + missing.title()]
    if source == 'environment':
        for header, value in declaration.items():
            monkeypatch.setenv('NUMBERDB_' + header[2:].upper(), value)
        declaration = {}
    with pytest.raises(numberdb.NumberDBError, match='X-' + missing.title()):
        server.client.submit('/api/tables', '{}', declaration)
    assert server.requests == []


@pytest.mark.parametrize('field', ['Engine', 'Model'])
@pytest.mark.parametrize('value', [
    '', '   ', 'unknown', 'UNKNOWN', 'not recorded', 'Not_Recorded',
    'not-recorded', 'unspecified', 'not provided', 'not supplied', 'not set', 'unset',
    'n/a', 'N.A.', 'null', 'undefined', 'unrecorded', '?', '-', 'tbd',
    '<exact-model-id>', 'your model', 'unknown-model', 'none?', 'manual',
    'x' * 81, 'hidden\u200bmodel',
])
@pytest.mark.parametrize('source', ['environment', 'headers'])
def test_placeholders_are_not_a_declaration(
        server, monkeypatch, field, value, source):
    declare(monkeypatch)
    declaration = {}
    if source == 'environment':
        monkeypatch.setenv('NUMBERDB_' + field.upper(), value)
    else:
        declaration['X-' + field] = value
    with pytest.raises(numberdb.NumberDBError, match='X-' + field):
        server.client.submit('/api/tables', '{}', declaration)
    assert server.requests == []


@pytest.mark.parametrize('value', [None, 7, 'codex\ncli'])
def test_invalid_header_values_fail_actionably(server, value):
    with pytest.raises(numberdb.NumberDBError, match='NUMBERDB_ENGINE'):
        server.client.submit('/api/tables', '{}',
                             {'X-Engine': value, 'X-Model': 'gpt-5.2'})
    assert server.requests == []


@pytest.mark.parametrize('engine,model', [
    ('none', 'gpt-5.2'), ('codex-cli', 'none'),
])
@pytest.mark.parametrize('source', ['environment', 'headers'])
def test_none_cannot_be_paired_with_an_ai_identity(
        server, monkeypatch, engine, model, source):
    declaration = {'X-Engine': engine, 'X-Model': model}
    if source == 'environment':
        declare(monkeypatch, engine, model)
        declaration = {}
    with pytest.raises(numberdb.NumberDBError, match='must both be "none"'):
        server.client.submit('/api/tables', '{}', declaration)
    assert server.requests == []


def test_headers_override_environment_case_insensitively(server, monkeypatch):
    for variable, _header in PROVENANCE:
        monkeypatch.setenv(variable, 'environment-value')
    monkeypatch.setenv('NUMBERDB_ASSISTED_BY', 'environment-assistant')
    declaration = {
        'X-Engine': 'superseded-engine',
        'x-ENGINE': 'caller-engine',
        'x-MODEL': 'caller-model',
        'x-RUN-id': 'caller-run',
        'X-proDuced-BY': 'Probe (numberdb=1, python=3, sage=10), assisted by tool',
        'x-numberDB-CLIENT': 'custom-client/1',
        'content-TYPE': 'application/json',
        'X-Edit-Message': 'keep this message',
        'X-Draft': 'ready',
        'X-If-Revision': 'r0',
    }
    original = dict(declaration)
    server.client.submit('/api/table/T7', '{}', declaration, method='PUT')
    headers = headers_of(server.requests[0])
    expected = {name.lower(): value for name, value in declaration.items()}
    assert expected.items() <= headers.items()
    assert headers['x-campaign'] == 'environment-value'
    assert declaration == original


@pytest.mark.parametrize('engine,model', [
    ('codex-cli', 'gpt-5.2'), ('unknown', 'not recorded'), ('none', 'none'),
])
@pytest.mark.parametrize('explicit', [
    {'X-Engine': 'other-engine', 'X-Model': 'other-model'},
    {'X-Engine': 'none', 'X-Model': 'none'},
])
def test_explicit_pairs_override_environment_pairs(
        server, monkeypatch, engine, model, explicit):
    declare(monkeypatch, engine, model)
    server.client.submit('/api/tables', '{}', explicit)
    headers = headers_of(server.requests[0])
    assert headers['x-engine'] == explicit['X-Engine']
    assert headers['x-model'] == explicit['X-Model']


@pytest.mark.parametrize('field', ['Engine', 'Model'])
def test_environment_and_headers_can_complete_one_declaration(
        server, monkeypatch, field):
    declare(monkeypatch)
    monkeypatch.delenv('NUMBERDB_' + field.upper())
    server.client.submit('/api/tables', '{}', {'x-' + field: 'explicit-value'})
    assert headers_of(server.requests[0])['x-' + field.lower()] == 'explicit-value'


@pytest.mark.parametrize('label', ['codex-cli', 'none', 'unknown'])
def test_assistance_label_does_not_supply_a_missing_pair(
        server, monkeypatch, label):
    monkeypatch.setenv('NUMBERDB_ASSISTED_BY', label)
    with pytest.raises(numberdb.NumberDBError, match='NUMBERDB_MODEL'):
        server.client.submit('/api/tables', '{}')
    assert server.requests == []


@pytest.mark.parametrize('producer', ['', 'unassisted script'])
def test_non_ai_cannot_hide_environment_assistance(server, monkeypatch, producer):
    declare(monkeypatch)
    monkeypatch.setenv('NUMBERDB_ASSISTED_BY', 'codex-cli')
    with pytest.raises(numberdb.NumberDBError, match='conflicts'):
        server.client.submit('/api/tables', '{}', {
            'X-Engine': 'none', 'X-Model': 'none', 'X-Produced-By': producer,
        })
    assert server.requests == []


@pytest.mark.parametrize('producer', [
    'Probe, assisted by codex-cli',
    'Probe, ASSISTED BY codex-cli',
    'Probe, assisted-by codex-cli',
    'Probe, assisted_by codex-cli',
])
@pytest.mark.parametrize('header', ['x-PRODUCED-by', 'X-ProducedBy'])
def test_non_ai_conflicts_with_assisted_producer_text(
        server, monkeypatch, producer, header):
    declare(monkeypatch, 'none', 'none')
    with pytest.raises(numberdb.NumberDBError, match='conflicts'):
        server.client.submit('/api/tables', '{}', {header: producer})
    assert server.requests == []


@pytest.mark.parametrize('path', [
    'api/tables', '/api/tables/', '/api/table/T7?mode=edit',
    '/api/table/%54%37/entries/',
    'http://server/prefix/api/table/T7/file/generate.py?run=r1',
])
def test_url_spelling_does_not_bypass_validation(server, path):
    with pytest.raises(numberdb.NumberDBError, match='NUMBERDB_ENGINE'):
        server.client.submit(path, '{}', method='put')
    assert server.requests == []


def test_subpath_base_and_lowercase_method_propagate(server, monkeypatch):
    declare(monkeypatch)
    server.client._base_url = 'http://server/prefix'
    server.client.submit('api/tables', '{}', method='post')
    request = server.requests[0]
    assert request.full_url == 'http://server/prefix/api/tables'
    assert request.get_method() == 'POST'
    assert headers_of(request)['x-engine'] == 'codex-cli'


@pytest.mark.parametrize('operation', [
    lambda client: submit_entries('T7', [], client=client),
    lambda client: attach('T7', 'generate.py', 'source', client=client),
    lambda client: check_writable('T7', client=client),
])
def test_write_helpers_use_the_central_guarantee(server, monkeypatch, operation):
    with pytest.raises(numberdb.NumberDBError, match='NUMBERDB_ENGINE'):
        operation(server.client)
    assert server.requests == []
    declare(monkeypatch)
    monkeypatch.setenv('NUMBERDB_ASSISTED_BY', 'codex-cli')
    operation(server.client)
    headers = headers_of(server.requests[0])
    assert headers['x-engine'] == 'codex-cli'
    assert headers['x-model'] == 'gpt-5.2'
    assert 'assisted by codex-cli' in headers['x-produced-by']


@pytest.mark.parametrize('declaration', [
    None, ('codex-cli', ''), ('unknown', 'gpt-5.2'), ('none', 'gpt-5.2'),
])
def test_publish_preflight_refuses_before_computation(
        server, generator, monkeypatch, declaration):
    if declaration is not None:
        declare(monkeypatch, *declaration)
    with pytest.raises(numberdb.NumberDBError, match='NUMBERDB_ENGINE'):
        generator.publish(client=server.client)
    assert generator.computed == []
    assert server.requests == []


@pytest.mark.parametrize('source', ['environment', 'argument'])
@pytest.mark.parametrize('unchanged', [False, True])
def test_non_ai_publish_refuses_assistance_even_for_attachment_only_runs(
        server, generator, monkeypatch, source, unchanged):
    declare(monkeypatch, 'none', 'none')
    if unchanged:
        server.document['Numbers'] = [{'params': {'n': '1'}, 'number': '1'}]
    if source == 'environment':
        monkeypatch.setenv('NUMBERDB_ASSISTED_BY', 'codex-cli')
    generator.__class__.__name__ = 'LongGeneratorName' * 10
    with pytest.raises(numberdb.NumberDBError, match='conflicts'):
        generator.publish(client=server.client,
                          assisted_by='codex-cli' if source == 'argument' else '')
    assert generator.computed == []
    assert server.requests == []


@pytest.mark.parametrize('unchanged', [False, True])
def test_publish_keeps_provenance_versions_and_assistance_on_attachments(
        server, generator, monkeypatch, unchanged):
    declare(monkeypatch)
    monkeypatch.setenv('NUMBERDB_RUN_ID', 'campaign-run')
    monkeypatch.setenv('NUMBERDB_CAMPAIGN', 'campaign')
    monkeypatch.setenv('NUMBERDB_ASSISTED_BY', 'environment-label')
    if unchanged:
        server.document['Numbers'] = [{'params': {'n': '1'}, 'number': '1'}]
    outcome = generator.publish(client=server.client, assisted_by='explicit-label')
    writes = [request for request in server.requests if request.data is not None]
    assert len(writes) == (2 if unchanged else 3)
    assert outcome.files == ['test_provenance.py']
    for request in writes:
        headers = headers_of(request)
        assert headers['x-engine'] == 'codex-cli'
        assert headers['x-model'] == 'gpt-5.2'
        assert headers['x-campaign'] == 'campaign'
        assert headers['x-numberdb-client'] == (
            'numberdb-python/' + numberdb.__version__)
        assert 'assisted by explicit-label' in headers['x-produced-by']
        assert 'environment-label' not in headers['x-produced-by']
    assert headers_of(writes[0])['x-run-id'] == 'campaign-run'
    for request in writes[1:]:
        headers = headers_of(request)
        assert headers['x-run-id'] == outcome.run
        assert 'Probe (numberdb=' in headers['x-produced-by']
        assert 'python=' in headers['x-produced-by']


@pytest.mark.parametrize('method,path', [
    ('POST', '/api/table/T7/lease'),
    ('DELETE', '/api/table/T7/lease'),
    ('POST', '/api/table/T7/offer'),
    ('PUT', '/api/table/T7/offer'),
    ('POST', '/api/table/T7/audit'),
    ('POST', '/api/other'),
    ('GET', '/api/tables'),
    ('GET', '/api/table/T7/file/generate.py'),
    ('HEAD', '/api/table/T7'),
    ('OPTIONS', '/api/table/T7/entries'),
    ('DELETE', '/api/table/T7'),
])
@pytest.mark.parametrize('invalid_environment', [False, True])
def test_other_endpoints_and_methods_keep_their_semantics(
        server, monkeypatch, method, path, invalid_environment):
    if invalid_environment:
        declare(monkeypatch, 'unknown', 'none')
        monkeypatch.setenv('NUMBERDB_ASSISTED_BY', 'codex-cli')
    supplied = {'x-RUN-id': 'lease-run', 'X-Lease-Note': 'working'}
    server.client.submit(path, '', supplied, method=method)
    request = server.requests[0]
    headers = headers_of(request)
    assert request.get_method() == method
    assert headers['x-run-id'] == 'lease-run'
    assert headers['x-lease-note'] == 'working'
    assert 'x-engine' not in headers
    assert 'x-model' not in headers
    assert 'x-produced-by' not in headers


@pytest.mark.parametrize('operation', ['request', 'preview', 'verify'])
@pytest.mark.parametrize('invalid_environment', [False, True])
def test_reads_need_neither_key_nor_declaration(
        server, generator, monkeypatch, operation, invalid_environment):
    server.client._api_key = ''
    if invalid_environment:
        declare(monkeypatch, 'unknown', 'none')
        monkeypatch.setenv('NUMBERDB_ASSISTED_BY', 'codex-cli')
    if operation == 'request':
        server.client.request('/api/tables', {})
    else:
        getattr(generator, operation)(client=server.client)
    assert server.requests
    assert all(request.get_method() == 'GET' for request in server.requests)
    for request in server.requests:
        assert 'x-engine' not in headers_of(request)
        assert 'authorization' not in headers_of(request)


def test_missing_api_key_still_fails_before_network(server):
    server.client._api_key = ''
    with pytest.raises(numberdb.UnauthorizedError, match='NUMBERDB_API_KEY'):
        server.client.submit('/api/tables', '{}')
    assert server.requests == []
