"""Offline contract and certificate checks for polynomial/complex-roots@1."""

import hashlib
import sys
import unittest
from fractions import Fraction
from pathlib import Path
from unittest.mock import patch

CLIENT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CLIENT))

from numberdb import _derived_roots as roots
from numberdb._derived_numeric import parse
from numberdb._polynomial import parse_polynomial
from numberdb._wire import Polynomial


class RootInputTest(unittest.TestCase):
    def test_constants_and_zero_are_not_confused(self):
        for constant in (Polynomial(0, '-1'), Fraction(1, 5), '2*x-2*x+3'):
            self.assertEqual(roots.complex_roots(constant, digits=12), ())
        for zero in (0, 'x-x', parse_polynomial('0')):
            with self.assertRaises(roots.RootEnumerationError) as caught:
                roots.complex_roots(zero, digits=12)
            self.assertEqual(caught.exception.reason, 'inapplicable')

    def test_refuses_before_expensive_expansion_or_solver(self):
        with patch.object(roots, 'parse_polynomial', side_effect=AssertionError), \
                patch.object(roots, '_enumerate', side_effect=AssertionError):
            for text in ('(x+1)^999999999', 'x^(2^10)', '(x^16+1)^16', 'x*y', '0.25*x',
                         '((123456^16)^16)^16', 'x(x)', '__import__("os")', 'x*' * 3000):
                with self.subTest(text=text[:40]), self.assertRaises(roots.RootEnumerationError):
                    roots.complex_roots(text, digits=20)

    def test_wire_arity_grammar_ring_and_limits(self):
        cases = (Polynomial(2, 'x'), Polynomial(0, 'x'), '1/(x+1)', 'x/0', 'x^-2', 'x^17',
                 str(2**256) + '*x', parse_polynomial('x^17'), parse_polynomial('x+y'))
        for value in cases:
            with self.subTest(value=value), self.assertRaises(roots.RootEnumerationError):
                roots.complex_roots(value, digits=10)
        with self.assertRaises(roots.RootEnumerationError):
            roots.complex_roots('x/3', digits=25, coefficient_ring='Z')
        self.assertEqual(roots.complex_roots('(2/2)', digits=25, coefficient_ring='Z'), ())
        with self.assertRaises(roots.RootEnumerationError):
            roots.complex_roots('1', digits=25, coefficient_ring='R')
        for digits in (0, True, roots.MAX_DIGITS + 1, '100'):
            with self.assertRaises(roots.RootEnumerationError):
                roots.complex_roots('1', digits=digits)


class CertifiedRootsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            import importlib.util
            available = importlib.util.find_spec('sage.all')
        except ModuleNotFoundError:
            available = None
        if available is None:
            raise unittest.SkipTest('requires full SageMath QQbar')

    def test_exact_mixed_family_and_multiplicity(self):
        polynomial = '(x-1)^2*(x^2+1)'
        records = roots.complex_roots(polynomial, digits=30)
        expected = {('Z', '1', 2), ('C', '0 + i * -1', 1), ('C', '0 + i * 1', 1)}
        self.assertEqual({(value['type'], value['encoding'], mult) for _, value, mult in records},
                         expected)
        self.assertTrue(all(value['rigour'] == 'exact' for _, value, _ in records))
        self.assertEqual(len({key for key, _, _ in records}), 3)

    def test_key_commits_to_polynomial_and_certified_cell_not_digits(self):
        value = 'x^2-2'
        digest = hashlib.sha256(parse_polynomial(value).canonical_text().encode('ascii')).hexdigest()
        for digits in (1, 60, 200):
            records = roots.complex_roots(value, digits=digits)
            self.assertEqual(records, roots.complex_roots(Polynomial(1, 'y*y-4/2'), digits=digits))
            for key, record, mult in records:
                ((lower, upper),) = parse('R', record['encoding'])
                self.assertEqual((record['type'], record['rigour'], mult), ('R', 'proven', 1))
                self.assertTrue(min(lower**2, upper**2) < 2 < max(lower**2, upper**2))
                self.assertLessEqual(upper-lower, Fraction(1, 10**digits))
                real_cell = 1 if lower > 0 else -2
                certificate = 'polynomial/complex-roots@1:0:%d:0' % real_cell
                cell_sha = hashlib.sha256(certificate.encode('ascii')).hexdigest()
                self.assertEqual(key, 'p%s-r%s' % (digest, cell_sha))
        keys = {key for key, _, _ in roots.complex_roots(value, digits=30)}
        for changed in ('2*x^2-4', '(x^2-2)^2', '(x^2-2)*(x-1)', 'x^2-3'):
            self.assertTrue(keys.isdisjoint(key for key, _, _ in roots.complex_roots(changed, digits=30)))

    def test_rational_and_irrational_coordinates_on_public_wire(self):
        with patch.object(sys, 'path', [str(CLIENT.parents[1])] + sys.path):
            from utils.numbers import parse_complex, parse_real
        polynomial = '(3*x+2)^2*(4*x^2-4*x+3)*(x^2-2)'
        records = roots.complex_roots(polynomial, digits=80)
        self.assertEqual(sum(mult for _, _, mult in records), 6)
        self.assertEqual(sorted(record['type'] for _, record, _ in records), ['C', 'C', 'Q', 'R', 'R'])
        for _, record, mult in records:
            kind, text = record['type'], record['encoding']
            bounds = parse(kind, text)
            if kind == 'C':
                self.assertEqual(parse_complex(text).bounds(), bounds)
                self.assertEqual(bounds[0], (Fraction(1, 2), Fraction(1, 2)))
                lower, upper = bounds[1]
                self.assertTrue(min(lower**2, upper**2) < Fraction(1, 2) < max(lower**2, upper**2))
                self.assertEqual(record['rigour'], 'proven')
            else:
                self.assertEqual(parse_real(text).bounds(), bounds[0])
                if kind == 'Q':
                    self.assertEqual((text, record['rigour'], mult), ('-2/3', 'exact', 2))
        for _, record, _ in roots.complex_roots('25*x^2-10*x+2', digits=5):
            self.assertEqual(record['rigour'], 'exact')
            real, imag = parse_complex(record['encoding']).bounds()
            self.assertEqual(real, (Fraction(1, 5), Fraction(1, 5)))
            self.assertEqual(abs(imag[0]), Fraction(1, 5))
            self.assertEqual(imag[0], imag[1])

    def test_close_roots_are_isolated_even_at_low_requested_precision(self):
        scale = 10**22
        polynomial = '(x^2-2)*((%d*x-1)^2-%d)' % (scale, 2*scale**2)
        low = roots.complex_roots(polynomial, digits=2)
        high = roots.complex_roots(polynomial, digits=40)
        self.assertEqual([key for key, _, _ in low], [key for key, _, _ in high])
        boxes = []
        for (_, coarse, _), (_, fine, _) in zip(low, high):
            ((lower, upper),) = parse('R', coarse['encoding'])
            ((left, right),) = parse('R', fine['encoding'])
            self.assertTrue(lower <= left < right <= upper)
            boxes.append((lower, upper))
        boxes.sort()
        self.assertEqual(len(boxes), 4)
        self.assertTrue(all(first[1] < second[0] for first, second in zip(boxes, boxes[1:])))
        self.assertEqual(float(boxes[-1][0]), float(boxes[-2][0]))
        with patch.object(roots, '_GRID_PLACES', (0,)), self.assertRaises(roots.RootEnumerationError) as caught:
            roots.complex_roots(polynomial, digits=3)
        self.assertEqual(caught.exception.reason, 'uncertified')

    def test_only_typed_univariate_sage_polynomials_over_qq_or_zz(self):
        from sage.all import GF, PolynomialRing, QQ, RealField, ZZ

        baseline = roots.complex_roots('x^3-1', digits=30)
        for ring in (PolynomialRing(ZZ, 't'), PolynomialRing(QQ, 's'), PolynomialRing(QQ, 1, ['v'])):
            self.assertEqual(roots.complex_roots(ring.gen()**3-1, digits=30), baseline)
        for ring in (PolynomialRing(GF(5), 't'), PolynomialRing(RealField(), 't'),
                     PolynomialRing(QQ, ['x', 'y'])):
            with self.assertRaises(roots.RootEnumerationError):
                roots.complex_roots(ring.gen(), digits=30)

    def test_generator_keeps_shared_roots_bound_to_their_own_parents(self):
        from numberdb import Generator

        tree = {'Derived values': {'recipes': {'roots': {
            'using': 'polynomial/complex-roots@1', 'title': 'Complex roots', 'version': 1}}},
            'Data properties': {'type': 'Z[]', 'rigour': 'exact'}, 'Parameters': {'n': {}},
            'Numbers': {'01': 'x-1', '1': '(x-1)^2', '2': '42'}}
        results = Generator().derived_results(tree, digits=50)
        self.assertEqual(len(results), 2)
        for row in results:
            self.assertEqual(row['parents'], {'source': {'n': row['key']['n']}})
            self.assertEqual(row['value'], {'type': 'Z', 'encoding': '1', 'rigour': 'exact'})
            self.assertEqual(row['multiplicity'], 1 if row['key']['n'] == '01' else 2)
        self.assertNotEqual(results[0]['key']['root'], results[1]['key']['root'])
