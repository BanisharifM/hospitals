import sys
from types import SimpleNamespace

import pandas as pd
import pytest

from scripts import find_websites as sites


@pytest.mark.parametrize('statuses,new,expected', [([410, 410], '', ''), ([410, None], '', 'prior.org'),
                                                 ([410, 410], 'new.org', 'new.org')])
def test_retry_reconciles_only_the_verified_prior_domain(tmp_path, monkeypatch, statuses, new, expected):
    registry = tmp_path / 'data/registry'
    registry.mkdir(parents=True)
    monkeypatch.setattr(sites, 'REG_DIR', registry)
    monkeypatch.setattr(sites, 'ROOT', tmp_path)
    monkeypatch.setattr(sites, 'cross_matches', lambda targets: {})
    monkeypatch.setattr(sys, 'argv', ['find_websites', '--workers', '1'])
    pd.DataFrame([dict(ccn='000001', name='Test', city='Salem', state='OR', domains='prior.org', hpt_exempt='False')]).to_csv(registry / 'hospitals.csv', index=False)
    pd.DataFrame([dict(ccn='000001', match_status='not-listed')]).to_csv(tmp_path / 'data/catalog.csv', index=False)
    ev = registry / 'inferred_websites.csv'
    pd.DataFrame([dict(ccn='000001', domain='prior.org')]).to_csv(ev, index=False)
    leads = registry / 'domain_leads.csv'
    pd.DataFrame([dict(ccn='000001', domains=d, source=s) for s, d in [('inferred', 'prior.org'), ('osm', 'other.org')]]).to_csv(leads, index=False)
    seen = []
    def get(sess, url, limit):
        seen.append(url)
        return SimpleNamespace(status=statuses[len(seen) - 1])
    monkeypatch.setattr(sites, '_get', get)
    def check(*args):
        with leads.open('a') as f:
            f.write('000002,newlead.org,manual\n')
        return dict(domain=new, method='guess', evidence='address') if new else None
    monkeypatch.setattr(sites, 'check', check)
    sites.main()
    assert set(seen) == {'https://www.prior.org/', 'https://prior.org/'}
    records = pd.read_csv(leads).set_index('source')['domains'].to_dict()
    assert records.pop('manual') == 'newlead.org'
    assert records.pop('osm') == 'other.org'
    assert records.get('inferred', '') == expected
    assert list(pd.read_csv(ev)['domain']) == ([expected] if expected else [])
