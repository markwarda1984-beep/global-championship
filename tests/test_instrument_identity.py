import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from global_expansion_97 import security_class, select, universe


class InstrumentIdentity(unittest.TestCase):
    def test_exchange_descriptions(self):
        for title in ('Blue Water Acquisition Corp. III - Warrant.',
                      'Occidental Petroleum Corporation Warrants ',
                      'Hub Cyber Security Ltd. - Warrant expiring 2/27/28',
                      'Example Warrants entitling holders to buy shares'):
            with self.subTest(title=title):
                self.assertEqual(security_class(title), 'WARRANT')
        for title in ('iPath Select MLP ETN', 'Example ETNs due 2038',
                      'iPath Series B Carbon Exchange-Traded Notes'):
            self.assertEqual(security_class(title), 'DEBT_SECURITY')
        self.assertEqual(security_class('Units, each consisting of shares and warrants'),
                         'RIGHT_OR_COMPOSITE_UNIT')
        self.assertEqual(security_class('Warrantee Inc. Common Stock'), 'EQUITY')
        self.assertEqual(security_class('Example ETN', explicit_etf=True), 'ETF')

    def test_missing_title_is_quarantined_only_on_supported_venues(self):
        class Directory:
            def get(self, url, ttl):
                if url.endswith('otherlisted.txt'):
                    return ('ACT Symbol|Security Name|Exchange|Test Issue|ETF\n'
                            'ABC.WT|ABC Common Stock|N|N|N\n'
                            'XYZ.WT|XYZ Warrants |N|N|N\n')
                if url.endswith('company_tickers_exchange.json'):
                    return json.dumps(dict(fields=['ticker','name','exchange','cik'],
                        data=[[t,'Example','NYSE',1] for t in
                              ('IAUX','IAUX-WT','NE-WTA','ABC-WT','XYZ-WT','WT','BRK-B')]
                             + [['OTC-WT','Example','OTC',2]]))
                raise RuntimeError('offline')

        with TemporaryDirectory() as tmp:
            client = Directory()
            client.root = Path(tmp)
            rows, _ = universe(client, [])
        kinds = {r['ticker']:r['security_type'] for r in rows}
        self.assertEqual(len(kinds), 8)
        self.assertEqual(kinds['XYZ-WT'], 'WARRANT')
        for t in ('IAUX-WT','NE-WTA'):
            self.assertEqual(kinds[t], 'UNVERIFIED_WARRANT_SUFFIX')
        self.assertEqual({r['ticker'] for r in select(rows, [], [], 20)},
                         {'IAUX','ABC-WT','WT','BRK-B','OTC-WT'})
