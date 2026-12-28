import re
from html.parser import HTMLParser
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
LINK = '<link rel="preload" href="data.json" as="fetch" crossorigin>'
HOME = '<script type="module" src="assets/js/home.js"></script>'


class PreloadOrder(HTMLParser):
    preloaded = False
    consumer = False
    inline_script = False

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "link" and (a.get("rel"), a.get("href"), a.get("as")) == ("preload", "data.json", "fetch"):
            self.preloaded = a.get("crossorigin") in (None, "", "anonymous") and "crossorigin" in a
        if tag == "script":
            deferred = a.get("type") == "module" or ("src" in a and "defer" in a)
            self.inline_script = "src" not in a and not deferred
            home = a.get("src") == "assets/js/home.js"
            self.consumer |= home
            blocking = "src" in a and not deferred and "async" not in a
            if blocking or (home and "async" in a):
                assert self.preloaded, "external script can execute before the preload"

    def handle_data(self, data):
        if self.inline_script and re.search(r"""\bfetch\(\s*['"](?:\./)?data\.json['"]""", data):
            assert self.preloaded, "page code can execute before the preload"

    def handle_endtag(self, tag):
        if tag == "script":
            self.inline_script = False


def check_preload(html):
    order = PreloadOrder()
    order.feed(html.split("</head>")[0])
    assert order.preloaded and order.consumer


def test_the_home_page_starts_downloading_data_json_before_the_scripts_run():
    check_preload((ROOT / "index.html").read_text())


def test_module_discovery_does_not_execute_the_page():
    check_preload("<script>initTheme()</script>" + HOME + LINK)


@pytest.mark.parametrize("script", ['<script src="blocking.js"></script>',
                                    '<script src="assets/js/home.js"></script>',
                                    '<script>fetch("data.json")</script>'])
def test_a_blocking_script_before_the_link_delays_preload(script):
    with pytest.raises(AssertionError, match="before the preload"):
        check_preload(script + LINK + HOME)
