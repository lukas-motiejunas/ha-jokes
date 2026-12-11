"""Project rules enforced by tests instead of memory (vow: rules belong in compilers)."""

import re
from pathlib import Path

from ha import config, db

SRC = config.ROOT / "src" / "ha"


def _py_files():
    return [p for p in SRC.rglob("*.py")]


def test_only_claude_client_spawns_the_cli():
    pattern = re.compile(r"""which\(\s*["']claude["']|["']claude["']\s*,\s*["']-p["']""")
    offenders = [p.name for p in _py_files() if pattern.search(p.read_text(encoding="utf-8")) and p.name != "claude_client.py"]
    assert offenders == [], "only claude_client.py may start the claude CLI"


def test_source_files_are_ascii():
    # Raw unicode in source gets rewritten by editors and the scrub hook (invisible spaces
    # in normalise.py would silently change the regex). Use \\uXXXX escapes instead.
    roots = [SRC, config.ROOT / "tests"]
    bad = []
    for root in roots:
        for p in root.rglob("*"):
            if p.suffix in {".py", ".html", ".js", ".css", ".sql"} and p.is_file():
                if any(ord(c) > 127 for c in p.read_text(encoding="utf-8")):
                    bad.append(str(p.relative_to(config.ROOT)))
    assert bad == []


def test_migrations_are_append_only(tmp_path, monkeypatch):
    conn = db.connect(tmp_path / "m.sqlite3")
    db.migrate(conn)
    conn.execute("UPDATE schema_migrations SET sha256 = 'tampered'")
    conn.commit()
    try:
        db.migrate(conn)
        raise AssertionError("a changed migration must be refused")
    except db.MigrationChanged:
        pass


def test_rate_template_has_no_source_variables():
    html = (SRC / "templates" / "rate.html").read_text(encoding="utf-8")
    for word in ("source", ".label", "kind", "batch", "joke_id"):
        assert word not in re.sub(r"\{#.*?#\}", "", html, flags=re.S), word
