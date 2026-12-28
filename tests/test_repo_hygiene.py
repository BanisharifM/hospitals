import os
import re
import shutil
import subprocess
from pathlib import Path

from hpthub.http import USER_AGENT

ROOT = Path(__file__).resolve().parent.parent


def text_files(root):
    extensions = {".py", ".yml", ".md", ".html", ".js", ".mjs", ".css", ".sh"}
    for parent, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d not in {".venv", ".git", "data"}]
        for name in files:
            path = Path(parent, name)
            if path.suffix in extensions and path.is_file():
                yield path


def test_text_sources_are_relative_to_the_checkout(tmp_path, monkeypatch):
    root = tmp_path / "data" / "checkout"
    root.mkdir(parents=True)
    sources = [root / f"source.{ext}" for ext in ("py", "js", "mjs", "css", "sh")]
    for p in sources:
        p.touch()
    (root / "data").mkdir()
    (root / "data" / "published.js").touch()
    scandir = os.scandir

    def scan(path):
        assert Path(path) != root / "data", "entered excluded directory"
        return scandir(path)

    monkeypatch.setattr(os, "scandir", scan)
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
    if shutil.which("git") is None:
        return
    assert tracked_listing_pages() == []


def tracked_listing_pages():
    tracked = subprocess.run(["git", "ls-files", "-z", "data"], capture_output=True, cwd=ROOT, check=True).stdout
    return [os.fsdecode(p) for p in tracked.split(b"\0") if p.endswith(b"/index.html")]


def test_listing_check_handles_unusual_folder_names(tmp_path, monkeypatch):
    folder = tmp_path / "data" / "West\nMercy"
    folder.mkdir(parents=True)
    (folder / "index.html").touch()
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    subprocess.run(["git", "add", "data"], cwd=tmp_path, check=True)
    monkeypatch.setitem(globals(), "ROOT", tmp_path)
    assert tracked_listing_pages() == ["data/West\nMercy/index.html"]
