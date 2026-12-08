from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_the_home_page_starts_downloading_data_json_before_the_scripts_run():
    # as="fetch" with crossorigin matches the page's fetch(); without crossorigin the browser fetches the file twice
    head = (ROOT / "index.html").read_text().split("</head>")[0]
    assert '<link rel="preload" href="data.json" as="fetch" crossorigin>' in head
