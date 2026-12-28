import re
from pathlib import Path

from hpthub.http import USER_AGENT

ROOT = Path(__file__).resolve().parent.parent


def text_files(root):
    extensions = {".py", ".yml", ".md", ".html", ".js", ".mjs", ".css", ".sh"}
    return [p for p in root.rglob("*") if p.suffix in extensions and p.is_file()
            and not {".venv", ".git", "data"}.intersection(p.relative_to(root).parts)]


def test_text_sources_are_relative_to_the_checkout(tmp_path):
    root = tmp_path / "data" / "checkout"
    root.mkdir(parents=True)
    sources = [root / f"source.{ext}" for ext in ("py", "js", "mjs", "css", "sh")]
    for p in sources:
        p.touch()
    (root / "data").mkdir()
    (root / "data" / "published.js").touch()
    assert set(text_files(root)) == set(sources)


def test_the_crawler_user_agent_links_to_this_repo():
    assert "https://github.com/Moqri-Lab/hospitals" in USER_AGENT


def test_no_file_points_to_the_old_repo_name():
    old_name = "moqri/" + "hpt-hub"  # built in two parts so this file does not match itself
    stale = [str(p.relative_to(ROOT)) for p in text_files(ROOT) if old_name in p.read_text(errors="ignore")]
    assert stale == []


def test_the_home_page_has_a_description_and_open_graph_tags():
    html = (ROOT / "index.html").read_text()
    head = html.split("</head>")[0]
    for tag in ('name="description"', 'property="og:title"', 'property="og:description"', 'property="og:url"'):
        assert tag in head, tag


def test_folder_listing_pages_are_built_for_pages_and_not_committed():
    # scripts/dir_index.py writes data/**/index.html for GitHub Pages. The Pages build makes them in its own
    # copy, so committing them only adds a changing file to every bot commit.
    assert "dir_index.py" in (ROOT / "scripts" / "build_pages.sh").read_text()
    assert "data/**/index.html" in (ROOT / ".gitignore").read_text()
    for workflow in (ROOT / ".github" / "workflows").glob("*.yml"):
        runs_it = [line for line in workflow.read_text().splitlines() if re.search(r"python3?\s+\S*dir_index", line)]
        assert runs_it == [], workflow.name
    if not (ROOT / ".git").exists():
        return
    import shutil
    import subprocess
    if shutil.which("git") is None:
        return
    tracked = subprocess.run(["git", "ls-files", "data"], capture_output=True, text=True, cwd=ROOT, check=True).stdout.split()
    assert [p for p in tracked if p.endswith("/index.html") or p == "data/index.html"] == []
