import io
import sys
import unittest
from pathlib import Path
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import RateBook, compare, parse_text, batch_compare
from reports import csv_report, html_report, docx_report, batch_csv

HEADER = 'Carrier,Orig_Port,Dest_Port,Min_Weight_Quant,Max_Weight_Quant,Service_Level,Min_Cost,Rate,Mode_DSC,TPT_Day_Count,Carrier_Type\n'
ROW = 'A,PORT08,PORT09,0,99.99,DTD,10,0.5,AIR,2,T\n'


class DecisionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.book = RateBook((Path(__file__).resolve().parents[1] / 'data/FreightRates.csv').read_bytes())

    def order(self, **kwargs):
        return {'weight': '800', 'origin': 'PORT08', 'destination': 'PORT09', **kwargs}

    def test_source_rows(self):
        self.assertEqual((self.book.row_count, len(self.book.quotes), self.book.duplicates), (6, 5, 1))

    def test_demo_unconstrained(self):
        r = compare(self.book, self.order())
        self.assertEqual(r['recommendation']['cost'], '80.00')
        self.assertEqual(r['recommendation']['line'], 2)
        self.assertEqual(r['matched_count'], 3)

    def test_demo_deadline(self):
        r = compare(self.book, self.order(max_days='3'))
        self.assertEqual((r['recommendation']['carrier'], r['recommendation']['cost']), ('DEMO_AIR', '280.00'))
        self.assertEqual(r['eligible_count'], 1)

    def test_unsatisfied_deadline(self):
        r = compare(self.book, self.order(max_days='1'))
        self.assertIsNone(r['recommendation'])
        self.assertEqual(r['status'], 'no_deadline')
        self.assertEqual(r['fastest_alternative']['days'], '2')

    def test_minimum_floor(self):
        r = compare(RateBook(HEADER + ROW), self.order(weight='2'))
        self.assertEqual(r['recommendation']['cost'], '10.00')
        self.assertTrue(r['recommendation']['minimum_applied'])

    def test_round_half_up(self):
        b = RateBook(HEADER + ROW.replace('10,0.5', '0,1.005'))
        self.assertEqual(compare(b, self.order(weight='1'))['recommendation']['cost'], '1.01')

    def test_closed_lower(self):
        b = RateBook(HEADER + ROW.replace('0,99.99', '5,9.99'))
        self.assertEqual(compare(b, self.order(weight='5'))['status'], 'ok')

    def test_closed_upper(self):
        self.assertEqual(compare(RateBook(HEADER + ROW), self.order(weight='99.99'))['status'], 'ok')

    def test_no_weight_extrapolation(self):
        self.assertEqual(compare(RateBook(HEADER + ROW), self.order(weight='100'))['status'], 'no_weight')

    def test_no_route(self):
        self.assertEqual(compare(self.book, self.order(origin='PORT99'))['status'], 'no_route')

    def test_port_normalization(self):
        self.assertEqual(compare(self.book, self.order(origin=' port08 ', destination='port09'))['status'], 'ok')

    def test_weight_zero(self):
        with self.assertRaises(ValueError): compare(self.book, self.order(weight='0'))

    def test_weight_negative(self):
        with self.assertRaises(ValueError): compare(self.book, self.order(weight='-1'))

    def test_weight_precision(self):
        with self.assertRaises(ValueError): compare(self.book, self.order(weight='4.995'))

    def test_weight_nan(self):
        with self.assertRaises(ValueError): compare(self.book, self.order(weight='NaN'))

    def test_weight_infinite(self):
        with self.assertRaises(ValueError): compare(self.book, self.order(weight='Infinity'))

    def test_boolean_weight(self):
        with self.assertRaises(ValueError): compare(self.book, self.order(weight=True))

    def test_negative_deadline(self):
        with self.assertRaises(ValueError): compare(self.book, self.order(max_days='-1'))

    def test_zero_deadline(self):
        r = compare(RateBook(HEADER + ROW.replace('AIR,2', 'AIR,0')), self.order(weight='2', max_days='0'))
        self.assertEqual(r['status'], 'ok')
        self.assertTrue(any('0天' in w for w in r['warnings']))

    def test_equal_price_fastest(self):
        b = RateBook(HEADER + ROW + ROW.replace('A,PORT', 'B,PORT').replace('AIR,2', 'AIR,1'))
        self.assertEqual(compare(b, self.order(weight='2'))['recommendation']['carrier'], 'B')

    def test_duplicate_removal(self):
        b = RateBook(HEADER + ROW + ROW)
        self.assertEqual((len(b.quotes), b.duplicates), (1, 1))

    def test_different_service_retained(self):
        b = RateBook(HEADER + ROW + ROW.replace('DTD', 'DTP'))
        self.assertEqual(len(b.quotes), 2)

    def test_invalid_rate(self):
        with self.assertRaises(ValueError): RateBook(HEADER + ROW.replace('10,0.5', '10,-0.5'))

    def test_invalid_interval(self):
        with self.assertRaises(ValueError): RateBook(HEADER + ROW.replace('0,99.99', '100,99.99'))

    def test_missing_header(self):
        with self.assertRaises(ValueError): RateBook('Carrier,Rate\nA,1\n')

    def test_empty_file(self):
        with self.assertRaises(ValueError): RateBook(HEADER)

    def test_extra_column(self):
        with self.assertRaises(ValueError): RateBook(HEADER + ROW.rstrip('\n') + ',extra\n')

    def test_csv_bad_numeric(self):
        with self.assertRaises(ValueError): RateBook(HEADER + ROW.replace('10,0.5', 'nan,0.5'))

    def test_natural_chinese(self):
        self.assertEqual(parse_text('800公斤从PORT08送至PORT09，最多3天')['max_days'], '3')

    def test_natural_direction_reverse(self):
        r = parse_text('目的港PORT09，货物800千克，起运港PORT08，不超过3天')
        self.assertEqual((r['origin'], r['destination']), ('PORT08', 'PORT09'))

    def test_natural_spaces(self):
        self.assertEqual(parse_text('从 PORT08 送至 PORT09，重量800kg，3天内')['max_days'], '3')

    def test_natural_no_direction(self):
        with self.assertRaises(ValueError): parse_text('800kg，PORT08，PORT09')

    def test_natural_negative_weight(self):
        with self.assertRaises(ValueError): parse_text('-3公斤从PORT08送至PORT09')

    def test_natural_negative_deadline(self):
        with self.assertRaises(ValueError): parse_text('800公斤从PORT08送至PORT09，最多-3天')

    def test_natural_ambiguous_deadline(self):
        with self.assertRaises(ValueError): parse_text('800公斤从PORT08送至PORT09，3天')

    def test_natural_multiple_deadlines(self):
        with self.assertRaises(ValueError): parse_text('800公斤从PORT08送至PORT09，最多3天，在2天内')

    def test_batch_isolation(self):
        s = 'order_id,weight,origin,destination,max_days\na,800,PORT08,PORT09,\nb,-1,PORT08,PORT09,\nc,800,PORT08,PORT09,1\n'
        r = batch_compare(self.book, s)
        self.assertEqual((r['success'], r['failed'], r['total_cost']), (1, 2, '80.00'))

    def test_batch_limit(self):
        with self.assertRaises(ValueError): batch_compare(self.book, 'weight,origin,destination\n' + '1,PORT08,PORT09\n' * 201)

    def test_batch_empty(self):
        with self.assertRaises(ValueError): batch_compare(self.book, 'weight,origin,destination\n')

    def test_html_escape(self):
        r = compare(self.book, self.order(order_id='<script>alert(1)</script>'))
        self.assertNotIn(b'<script>', html_report(r))

    def test_export_docx_package(self):
        r = compare(self.book, self.order())
        with ZipFile(io.BytesIO(docx_report(r))) as z:
            self.assertIsNone(z.testzip())
            self.assertIn('80.00'.encode(), z.read('word/document.xml'))

    def test_export_csv_bom(self):
        self.assertTrue(csv_report(compare(self.book, self.order())).startswith(b'\xef\xbb\xbf'))

    def test_batch_formula_injection(self):
        r = batch_compare(self.book, 'order_id,weight,origin,destination\n=1+1,800,PORT08,PORT09\n')
        self.assertIn(b"'=1+1", batch_csv(r))


if __name__ == '__main__': unittest.main(verbosity=2)
