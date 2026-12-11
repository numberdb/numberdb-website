from html.parser import HTMLParser

import yaml
from django.template.loader import render_to_string
from django.test import TestCase

from .models import Table, TableData
from .views import build_preview_context


class Permalinks(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.links = []
        self.focused = []
        self.continuations = []
        self.table_path = None
        self.navigation_script = False
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        classes = attrs.get('class', '').split()
        if 'data-entry-table' in attrs:
            self.table_path = attrs['data-entry-table']
        if 'data-entry-continuation' in attrs:
            self.continuations.append(attrs['data-entry-continuation'])
        if tag == 'script' and attrs.get('src', '').endswith('/js/entry-permalinks.js'):
            self.navigation_script = True
        if tag == 'a' and 'entry-permalink' in classes:
            self.links.append(attrs)
        if 'table-block-focused' in classes:
            self.focused.append(attrs.get('id'))


class EntryPermalinkTest(TestCase):
    def setUp(self):
        self.table = Table.objects.create(tid='T816', tid_int=816, title='Link test',
                                          url='Link_test', published=True)

    def document(self, numbers, parameters=None, display=None, data_type=None, section='Numbers'):
        tree = {'Title': self.table.title, section: numbers}
        if data_type:
            tree['Data properties'] = {'type': data_type}
        if parameters:
            tree['Parameters'] = parameters
        if display:
            tree['Display properties'] = display
        document = yaml.safe_dump(tree, sort_keys=False)
        TableData.objects.update_or_create(table=self.table, defaults={
            'raw_yaml': document, 'full_yaml': document})
        return document

    def page(self, path='/Link_test'):
        response = self.client.get(path)
        self.assertEqual(response.status_code, 200)
        return Permalinks(response.content.decode())

    def test_links_use_stable_tid_and_raw_keys_and_round_trip(self):
        self.document({'free & +': {'1/2': '3'}}, {
            'process': {'type': 'Symbolic', 'values': {'free & +': 'free endpoint'}},
            'scale': {'type': 'Q'}})
        page = self.page()
        self.assertEqual(page.table_path, '/T816')
        self.assertTrue(page.navigation_script)
        link, = page.links
        self.assertEqual(link['href'], '/T816?entry=process=free%20%26%20%2B,scale=1%2F2')
        self.assertEqual(link['title'], 'Link to this number')
        self.assertIn('1/2', link['aria-label'])
        self.assertEqual(self.page(link['href']).focused, ['free & +,1/2'])

    def test_grouped_coordinates_follow_nesting_not_declaration_order(self):
        self.document({'1': {'2, 3': '5'}, '3': {'1, 2': '7'}},
                      {name: {'type': 'Z'} for name in ('first', 'second', 'third')},
                      {'group parameters': [['third'], ['first', 'second']]})
        link = self.page().links[0]['href']
        self.assertEqual(link, '/T816?entry=third=1,first=2,second=3')
        self.assertEqual(self.page(link).focused, ['1,2,3'])
        self.assertEqual(self.page('/T816?entry=first=2,second=3,third=1').focused, ['1,2,3'])

    def test_constant_and_unaddressable_list(self):
        self.document(['42'])
        self.assertEqual([link['href'] for link in self.page().links], ['/T816'])
        self.document(['42', '17'])
        self.assertEqual(self.page().links, [])

    def test_multi_valued_entry_shares_one_link(self):
        self.document({'0': ['5', '9']}, {'n': {'type': 'Z'}})
        link, = self.page().links
        self.assertEqual(link['title'], 'Link to these numbers')
        page = self.page(link['href'])
        self.assertEqual(page.focused, ['0', None])
        self.assertEqual(page.continuations, ['0'])

    def test_polynomial_ring_determines_label_even_for_constant_polynomials(self):
        for ring in ('Z[]', 'Q[]'):
            with self.subTest(ring=ring):
                self.document({'0': '1', '1': ['x', 'x+1']}, {'n': {'type': 'Z'}}, data_type=ring)
                single, shared = self.page().links
                self.assertEqual(single['title'], 'Link to this polynomial')
                self.assertEqual(shared['title'], 'Link to these polynomials')
                self.assertEqual(single['aria-label'], single['title'] + ': 0')
                self.assertEqual(shared['aria-label'], shared['title'] + ': 1')

    def test_stale_entry_warning_keeps_native_navigation(self):
        self.document({'0': '13'}, {'n': {'type': 'Z'}})
        stale = self.page('/T816?entry=n=1')
        self.assertTrue(stale.links)
        self.assertFalse(stale.navigation_script)
        self.assertEqual(self.page(stale.links[0]['href']).focused, ['0'])

    def test_untyped_legacy_data_uses_entry_labels(self):
        self.document({'1': '5', '2': ['7', '9']}, {'n': {'type': 'Z'}}, section='Data')
        single, shared = self.page().links
        self.assertEqual(single['title'], 'Link to this entry')
        self.assertEqual(shared['title'], 'Link to these entries')
        self.assertEqual(self.page(shared['href']).focused, ['2', None])

    def test_legacy_comma_value_keeps_its_positional_address(self):
        self.document({'pair,word': '1'}, {'name': {'type': 'Symbolic'}})
        link, = self.page().links
        self.assertEqual(link['href'], '/T816?entry=pair,word')
        self.assertEqual(self.page(link['href']).focused, ['pair,word'])

    def test_preview_does_not_offer_a_link_to_an_unsaved_value(self):
        document = self.document({'3': '5'}, {'n': {'type': 'Z'}})
        html = render_to_string('includes/table-snippet.html', build_preview_context(document))
        preview = Permalinks(html)
        self.assertEqual(preview.links, [])
        self.assertFalse(preview.navigation_script)
