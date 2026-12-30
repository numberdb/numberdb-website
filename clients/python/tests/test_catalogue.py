"""The discovery helpers paginate without downloading complete tables."""

import io
import json
import os
import sys
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import numberdb


class CatalogueTest(unittest.TestCase):
    def client(self, responses):
        self.requests = []
        pending = iter(responses)

        def opener(request, timeout=None):
            self.requests.append(request)
            return io.BytesIO(json.dumps(next(pending)).encode('utf8'))

        return numberdb.Client(base_url='https://catalogue.invalid/',
                               api_key='test-token', opener=opener)

    def test_pages_are_fetched_lazily_and_use_the_same_client(self):
        client = self.client([
            {'tables': [{'tid': 'T1'}, {'tid': 'T3'}], 'next_after': 3},
            {'tables': [{'tid': 'T5'}], 'next_after': None},
        ])
        tables = numberdb.list_tables(include_drafts=True, page_size=2, client=client)
        self.assertEqual(self.requests, [])
        self.assertEqual(next(tables)['tid'], 'T1')
        self.assertEqual(len(self.requests), 1)
        self.assertEqual([record['tid'] for record in tables], ['T3', 'T5'])
        self.assertEqual(len(self.requests), 2)
        parameters = parse_qs(urlsplit(self.requests[-1].full_url).query)
        self.assertEqual(parameters, {'after': ['3'], 'include_drafts': ['1'], 'limit': ['2']})
        for request in self.requests:
            self.assertEqual(request.get_header('Authorization'), 'Bearer test-token')
            self.assertEqual(urlsplit(request.full_url).path, '/api/tables')

    def test_empty_catalogue_stops_after_one_request(self):
        client = self.client([{'tables': [], 'next_after': None}])
        self.assertEqual(list(numberdb.list_tables(client=client)), [])
        self.assertEqual(len(self.requests), 1)

    def test_malformed_pagination_fails_instead_of_hiding_tables_or_looping(self):
        for payload in ({}, {'tables': []}, {'tables': {}, 'next_after': None},
                        {'tables': [], 'next_after': 0},
                        {'tables': [], 'next_after': '2'},
                        {'tables': [], 'next_after': True},
                        {'tables': [None], 'next_after': None}):
            with self.subTest(payload=payload):
                with self.assertRaises(numberdb.NumberDBError):
                    list(numberdb.list_tables(client=self.client([payload])))

    def test_repeated_cursor_is_rejected(self):
        client = self.client([{'tables': [{'tid': 'T5'}], 'next_after': 5},
                              {'tables': [{'tid': 'T5'}], 'next_after': 5}])
        with self.assertRaises(numberdb.NumberDBError):
            list(numberdb.list_tables(client=client))

    def test_first_page_includes_zero_and_can_return_a_zero_cursor(self):
        client = self.client([{'tables': [{'tid': 'T0'}], 'next_after': 0},
                              {'tables': [{'tid': 'T1'}], 'next_after': None}])
        self.assertEqual([record['tid'] for record in numberdb.list_tables(client=client)],
                         ['T0', 'T1'])
        self.assertNotIn('after', parse_qs(urlsplit(self.requests[0].full_url).query))
        self.assertEqual(parse_qs(urlsplit(self.requests[1].full_url).query)['after'], ['0'])

    def test_invalid_page_sizes_do_not_make_requests(self):
        client = self.client([])
        for size in (0, -1, 501, 1.5, True, '20'):
            with self.subTest(size=size):
                with self.assertRaises(ValueError):
                    list(numberdb.list_tables(page_size=size, client=client))
        self.assertEqual(self.requests, [])

    def test_metadata_accepts_numeric_ids_and_t_numbers(self):
        for identifier in (12, '12', 'T12', 't12', 0, '0', 'T0', 't0'):
            with self.subTest(identifier=identifier):
                expected = 'T%d' % int(str(identifier).lstrip('Tt'))
                payload = {'tid': expected, 'metadata': {'Definition': 'An indexed family.'}}
                client = self.client([payload])
                self.assertEqual(numberdb.table_metadata(identifier, client=client), payload)
                self.assertEqual(urlsplit(self.requests[0].full_url).path,
                                 '/api/table/%s/metadata' % expected)

    def test_integer_like_page_sizes_work_for_sage_callers(self):
        class IntegerLike:
            def __index__(self):
                return 2

        client = self.client([{'tables': [], 'next_after': None}])
        self.assertEqual(list(numberdb.list_tables(page_size=IntegerLike(), client=client)), [])
        self.assertEqual(parse_qs(urlsplit(self.requests[0].full_url).query)['limit'], ['2'])

    def test_invalid_ids_are_not_interpolated_into_urls(self):
        client = self.client([])
        for identifier in ('../keys', 'T1?draft=1', 'T', 'TT12', -1, True, '9' * 50):
            with self.subTest(identifier=identifier):
                with self.assertRaises(ValueError):
                    numberdb.table_metadata(identifier, client=client)

    def test_related_tables_preserves_public_summaries_and_index_status(self):
        payload = {'tid': 'T12', 'status': 'ready', 'recommendations': [
            {'tid': 'T13', 'title': 'Elliptic curves', 'url': '/T13'}]}
        client = self.client([payload])
        self.assertEqual(numberdb.related_tables('t12', limit=3, client=client), payload)
        url = urlsplit(self.requests[0].full_url)
        self.assertEqual(url.path, '/api/table/T12/related')
        self.assertEqual(parse_qs(url.query), {'limit': ['3']})

    def test_related_tables_rejects_invalid_ids_and_limits_without_requests(self):
        client = self.client([])
        for identifier in ('../keys', 'T1?draft=1', 'TT12', -1, True, '9' * 50):
            with self.assertRaises(ValueError):
                numberdb.related_tables(identifier, client=client)
        for limit in (True, 0, 13, '3', 1.5):
            with self.assertRaises(ValueError):
                numberdb.related_tables('T12', limit=limit, client=client)
        self.assertEqual(self.requests, [])
        self.assertEqual(self.requests, [])

    def test_helpers_follow_the_configured_default_client(self):
        client = self.client([{'tables': [], 'next_after': None}, {'metadata': {}}])
        with patch.object(numberdb, '_default_client', client):
            self.assertEqual(list(numberdb.list_tables()), [])
            self.assertEqual(numberdb.table_metadata('T12'), {'metadata': {}})

    def test_discovery_functions_are_exported(self):
        for name in ('list_tables', 'table_metadata'):
            self.assertIn(name, numberdb.__all__)
