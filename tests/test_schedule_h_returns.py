import csv
import io
import zipfile

import pytest
import requests

from scripts import irs990_schedule_h as irs


def filing(period, name, amended=False):
    group = f'<HospitalFacilitiesGrp><BusinessNameLine1Txt>{name}</BusinessNameLine1Txt></HospitalFacilitiesGrp>' if name else ''
    return (f'<Return><ReturnHeader><TaxPeriodEndDt>{period}</TaxPeriodEndDt><Filer><EIN>123456789</EIN></Filer>'
            f'</ReturnHeader><ReturnData><IRS990><AmendedReturnInd>{int(amended)}</AmendedReturnInd></IRS990>'
            f'<IRS990ScheduleH>{group}</IRS990ScheduleH></ReturnData></Return>')


@pytest.mark.parametrize('later,date,expected', [
    (filing(' 2025-12-31 ', 'Latest'), '', ['Latest']),
    (filing('2025-12-31', ''), '', []),
    (filing('2025-12-31', '')[:-10], '', ['Original']),
    (filing('2024-12-31', 'Correction', True), '', ['Correction']),
    (filing('2024-12-31', 'Later'), '02/01/2026', ['Later']),
    (filing('2024-12-31', 'Undated'), '', []),
    (filing('2024-12-31', 'Conflicting'), '01/01/2026', []),
])
@pytest.mark.parametrize('reverse', [False, True])
def test_select_return_before_emitting_facilities(tmp_path, monkeypatch, capsys, later, date, expected, reverse):
    data = io.BytesIO()
    with zipfile.ZipFile(data, 'w') as z:
        entries = [('1_public.xml', filing('2024-12-31', 'Original')), ('2_public.xml', later)]
        for name, content in reversed(entries) if reverse else entries:
            z.writestr(name, content)
    def get(self, url, **kwargs):
        r = requests.Response()
        r.status_code = 200
        r._content = (f'RETURN_TYPE,XML_BATCH_ID,OBJECT_ID,SUB_DATE\n990,b,1,01/01/2026\n990,b,2,{date}\n'.encode()
                      if url.endswith('.csv') else data.getvalue())
        r._content_consumed = True
        return r
    monkeypatch.setattr(requests.Session, 'get', get)
    monkeypatch.setattr(irs, 'OUT', tmp_path / 'rows.csv')
    monkeypatch.setattr(irs.tempfile, 'tempdir', str(tmp_path))
    irs.main(['2026'])
    with irs.OUT.open() as f:
        assert [row['facility_name'] for row in csv.DictReader(f)] == expected
    if 'Conflicting' in later:
        assert '123456789' in capsys.readouterr().err
