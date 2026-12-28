# Hospital Price Transparency Hub

**Website: [moqri-lab.org/hospitals](https://moqri-lab.org/hospitals/)**

An open, research-oriented catalog of where every US hospital publishes its
price transparency files.

For each CMS-certified hospital, the catalog lists:

- **Hospital info** from CMS: CCN, name, address, type, ownership, bed count
- **Every field of its `cms-hpt.txt`**: location name, source page URL,
  price-file (MRF) URL, and whether a contact is listed (`has_contact`; the
  names and emails themselves are not republished, see each hospital's own `cms-hpt.txt`)
- **Price-file metadata**: format, size, last-modified date and HTTP status,
  taken from an HTTP `HEAD` request, and the date the hospital writes in the
  file itself (`last_updated_on`), read from its first 16 KB

**A complete, curated list of every CMS hospital**, its website and its
`cms-hpt.txt`, with a direct link to each price file and its format, size and
date. It is all in one place, so researchers can bulk-download exactly the
files they need.

| Output | What it is |
|---|---|
| [`CATALOG.md`](CATALOG.md) | Crawled hospitals as a readable table |
| [`data/catalog.csv`](data/catalog.csv) | Full catalog, one row per hospital × price file |
| [`data/ccn_ein.csv`](data/ccn_ein.csv) | CCN to EIN crosswalk, read from price-file names (`<EIN>_<name>_standardcharges`) |
| [moqri-lab.org/hospitals](https://moqri-lab.org/hospitals/) | Map and searchable table ([`index.html`](index.html)); methods on the [About tab](https://moqri-lab.org/hospitals/about.html) |
| [`data/registry/hospitals.csv`](data/registry/hospitals.csv) | All 6,166 active Medicare-certified hospitals (5,823 covered by the price transparency rule; 195 exempt: federal and tribally operated; 148 state psychiatric hospitals possibly exempt, not yet verified), by state and then name |
| [`data/discovery/`](data/discovery) | Raw crawl results: domains checked, every `cms-hpt.txt` entry |

## Sources

| What | Source | Link |
|---|---|---|
| Hospital list (6,166 hospitals with an active Medicare certification, 5,823 of them covered by the rule: acute, critical access, psychiatric, rehab, long-term acute care, children's, rural emergency, plus federal VA/military), with bed count (`BED_CNT`) | CMS Provider of Services, hospital extract, Q3 2026 (2026-07-01 to 2026-09-30), `PGM_TRMNTN_CD` = 00 | [search](https://data.cms.gov/search?keywords=Provider%20of%20Services%20File) · [CSV](https://data.cms.gov/sites/default/files/2026-10/e5a8afbb-a1f4-4d3b-bdb9-3968e194da0e/Hospital_and_other.DATA.Q3_2026.csv) |
| Names, addresses, type and ownership (where listed) | CMS Hospital General Information, data.cms.gov dataset `xubh-q36u`, July 2026 release. It leaves out rehab, long-term acute care and the 11 cancer hospitals, so it is used only to clean up names. | [dataset](https://data.cms.gov/provider-data/dataset/xubh-q36u) · [dictionary](https://data.cms.gov/provider-data/sites/default/files/data_dictionaries/hospital/HOSPITAL_Data_Dictionary.pdf) |
| Price-file links, locations, contacts | Each hospital's own `cms-hpt.txt` (required by CMS since January 2024) | [45 CFR 180](https://www.ecfr.gov/current/title-45/subtitle-A/subchapter-E/part-180) · [CMS HPT](https://www.cms.gov/priorities/key-initiatives/hospital-price-transparency) · [CMS spec](https://github.com/CMSgov/hospital-price-transparency) |
| cms-hpt.txt when the live site refuses automated access | Latest public archive copy: [Internet Archive](https://web.archive.org) or [Common Crawl](https://commoncrawl.org), dated and linked in the catalog (`hpt_txt_source`, `hpt_txt_url`); bot protection is never bypassed. The refusal itself is recorded in `hpt_txt_access_issue` (CMS requires the file for automated discovery, 45 CFR 180.50). | — |
| Price-file format, size, date | HTTP `HEAD` of each price-file URL (no download); `last_updated_on` from the file's first 16 KB | — |
| Website leads (candidates only, verified live) | Health-system name rules; official websites (P856) from Wikidata (CC0); hospital `website` tags from OpenStreetMap (© OpenStreetMap contributors, ODbL); hostnames from DoltHub/TPAFS transparency-data (CC BY-SA 4.0) and nathansutton/hospital-price-transparency (Apache-2.0) | [rules](data/registry/system_domains.csv) · [Wikidata](https://www.wikidata.org) · [matches](data/registry/wikidata_hospitals.csv) · [OpenStreetMap](https://www.openstreetmap.org/copyright) · [OSM matches](data/registry/osm_hospitals.csv) · [inferred](data/registry/inferred_websites.csv) · [TPAFS](https://github.com/TPAFS/transparency-data) · [nathansutton](https://github.com/nathansutton/hospital-price-transparency) |

**Beds are per CCN.** CMS reports beds for each certification number, and one
CCN can cover several campuses (AdventHealth Orlando's 3,289 beds span
multiple campuses). The catalog's `n_campuses` column counts the distinct
`cms-hpt.txt` location names attached to each CCN. Crawls go through hospitals alphabetically by name.

VA, DoD and Indian Health Service hospitals, and hospitals run by a tribe or
tribal organization, are marked `hpt_exempt`: 45 CFR 180.30(b) deems federal
hospitals and hospitals operated by an Indian Health Program compliant. The
tribally run ones are listed, each with a source, in
[`data/registry/indian_health_programs.csv`](data/registry/indian_health_programs.csv).
Exempt hospitals are skipped by default when crawling.

No official source lists hospital websites. The domain for each hospital
comes from [`data/registry/system_domains.csv`](data/registry/system_domains.csv)
(health-system rules) or [`data/registry/domains.csv`](data/registry/domains.csv)
(per-CCN overrides). A domain counts only when its `cms-hpt.txt` loads and one
of its `location-name` entries matches the CMS hospital name (`match_status`:
`matched`, `low-confidence`, `no-hpt-txt`, `no-domain`).

### Leads from existing databases

Existing open datasets are used only as **leads** for website domains
([`data/registry/domain_leads.csv`](data/registry/domain_leads.csv), built by
`scripts/import_domain_leads.py`). A lead never goes into the catalog by
itself: it is kept only if the hospital's own live `cms-hpt.txt` confirms it.
Current lead sources: the "official website" (P856) of US hospital items in
[Wikidata](https://www.wikidata.org), the open knowledge base behind Wikipedia
(CC0), fetched from the [Wikidata Query Service](https://query.wikidata.org) and
matched to a CMS hospital by name plus city or ZIP (each match, with its
Wikidata link, is in
[`data/registry/wikidata_hospitals.csv`](data/registry/wikidata_hospitals.csv));
hostnames from the DoltHub/TPAFS
[transparency-data](https://github.com/TPAFS/transparency-data) hospital links
(CC-BY-SA-4.0) and from
[nathansutton/hospital-price-transparency](https://github.com/nathansutton/hospital-price-transparency)
(Apache-2.0).

**OpenStreetMap.** Hospitals (`amenity=hospital` or `healthcare=hospital`) in the
US and Puerto Rico that carry a `website` tag in
[OpenStreetMap](https://www.openstreetmap.org), © OpenStreetMap contributors,
available under the [Open Database License (ODbL)](https://www.openstreetmap.org/copyright).
They are fetched from the [Overpass API](https://overpass-api.de) and matched to a
CMS hospital by name within 25 km of the hospital's ZIP code (ZIP locations from
the [Census ZCTA gazetteer](https://www.census.gov/geographies/reference-files/time-series/geo/gazetteer-files.html))
or by the OSM address ZIP; ambiguous matches are dropped. Each match, with its
OSM object link, is in [`data/registry/osm_hospitals.csv`](data/registry/osm_hospitals.csv)
(`python scripts/import_domain_leads.py osm`).

**Inferred websites.** For hospitals no source covers, `scripts/find_websites.py`
proposes websites from another site's cms-hpt.txt that lists the hospital, or
from domains built from its name, and keeps one only if its home page shows the
hospital's street address (or ZIP and city), or it lists the hospital's exact
name and already serves hospitals in the same state. Evidence for each is in
[`data/registry/inferred_websites.csv`](data/registry/inferred_websites.csv).

### Confidence

`confidence` (0-100) in `data/catalog.csv` says how sure the catalog is that a
price file belongs to the CMS hospital. Base, by match method: name match =
name similarity x 100; reviewed by Claude (`matched-manual`) = 85; only entry
naming the hospital's city (`matched-city`) = 70; only hospital on that website
(`matched-sole`) = 65; `low-confidence` = similarity x 60. Plus 5 for each extra
independent source giving the same website (up to +15); minus 10 if the
cms-hpt.txt came from a public archive, minus 5 if from a saved copy.
`confidence_level`: high >= 80, medium 60-79, low < 60. See `hpthub/site.py`.

## Run it

```bash
pip install -e .
python -m hpthub cms-download          # refresh CMS files into data/cms/
python -m hpthub registry              # build data/registry/hospitals.csv
python -m hpthub discover --limit 100  # crawl cms-hpt.txt for the 100 largest
python -m hpthub site                  # write data/catalog.csv, CATALOG.md, data.json
```

The **discover** GitHub Action runs this weekly and on demand
(Actions → discover → Run workflow, with a `limit`).
Discovery publishes to GitHub Pages by default. For installations without Pages,
set the repository variable `DISABLE_DISCOVERY_PAGES` to `true` to skip publication.

### Download hospital price files

The downloader retrieves machine-readable files (MRFs) for
selected hospitals using their CMS Certification Numbers (CCNs).
It reads matched URLs from `data/discovery/hospital_mrfs.csv`.

Preview the selected files without downloading them:

```bash
python -m hpthub download --ccn 042012 220119 --dry-run
```

Download files for one or more hospitals:

```bash
python -m hpthub download --ccn 042012 220119
```

Preserve leading zeros when entering CCNs.

#### Storage and verification

By default, files are saved to `~/hospital-downloads/`, outside
the repository.

Use `--out` to specify a custom download directory, including
an external storage drive:

```bash
python -m hpthub download --ccn 042012 220119 --out "D:/hospital-downloads"
```

Each download directory maintains its own manifest, partial
downloads, and resume metadata.

Each download attempt is recorded in `manifest.csv`, including
the CCN, source URL, local path, file size, SHA-256 checksum,
HTTP status, elapsed time and any errors.

Running the same command again verifies previously downloaded
files against their recorded SHA-256 checksums and skips intact
copies. Local verification does not detect remote changes at
an unchanged URL.

#### Disk space protection

Before downloading, the downloader checks available disk space
against the reported Content-Length, when available, while
reserving a safety margin of 5 GB by default. Use `--min-free-gb`
to change it, for example on a laptop with little free space:

```bash
python -m hpthub download --ccn 042012 --min-free-gb 1
```

Available disk space is checked again approximately every 1 GB
written, or sooner when approaching the safety margin. This
includes decompressed data from gzip-encoded HTTP responses.

If a disk space check fails, the downloader stops the transfer
and records the failure in the manifest. When the server supports
resuming (it sent an ETag and accepts byte ranges), the partial
file is kept, so the next run can continue after you free up
space. Otherwise the partial file is removed.

#### Interrupted downloads

The downloader supports resuming partial transfers when the
server advertises byte-range support and provides a strong ETag.
It validates the returned byte range before appending data.

Gzip-encoded HTTP responses are decoded during download and
restart from the beginning if interrupted. ZIP archives are
preserved without extraction.

#### Resource usage

Downloads run sequentially using the project's existing HTTP
session and retry policy. Files are streamed to disk in 1 MiB
chunks to limit memory usage.

Individual hospital files can reach tens of gigabytes. Ensure
sufficient disk space before downloading large collections.
Actual downloads are restricted to local execution and are
disabled in GitHub Actions.

## Contributing

To fix a missing or wrong hospital website, add a row `ccn,domains` to
`data/registry/domains.csv` and open a PR. The next crawl verifies it.

Code is MIT-licensed. CMS data is public domain.

### Domain registry validation

Run the following command to check the domain registry
for potential data quality issues:

    python scripts/validate_domains.py

The script checks for duplicate CCNs, invalid CCN
formatting, missing domains, missing source information,
and unmatched hospital identifiers.

Structural problems are reported as errors. Unmatched
CCNs and missing source information are reported as
warnings requiring further review.

The script does not modify registry data and requires
no additional Python dependencies.
