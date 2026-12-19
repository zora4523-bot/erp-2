"""Check local OINK output without making outbound HTTP requests."""

import json
from collections import defaultdict
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urljoin, urlsplit

DOCS = Path(__file__).resolve().parents[1] / "docs"
OUT = DOCS / "public"
BASE = "http://127.0.0.1:1313"


class Links(HTMLParser):
    def __init__(self):
        super().__init__()
        self.refs = []
        self.ids = set()

    def handle_starttag(self, tag, attrs):
        data = dict(attrs)
        if data.get("id"):
            self.ids.add(data["id"])
        if tag in ("a", "link", "img", "script", "source", "iframe", "video"):
            attr = "href" if tag in ("a", "link") else "src"
            if data.get(attr):
                self.refs.append(data[attr])


def check():
    pages = {}
    problems = defaultdict(set)
    count = 0
    for f in OUT.rglob("*.html"):
        parser = Links()
        parser.feed(f.read_text(encoding="utf8"))
        pages[f.resolve()] = parser
    for source, links in pages.items():
        route = "/" + source.relative_to(OUT).as_posix()
        for href in links.refs:
            if href in ("", "#"):
                continue
            addr = urlsplit(urljoin(BASE + route, href))
            if addr.scheme not in ("http", "https") or addr.hostname not in (
                "localhost",
                "127.0.0.1",
            ):
                continue
            if addr.port != 1313:
                continue
            dest = (OUT / unquote(addr.path).lstrip("/")).resolve()
            if not dest.is_relative_to(OUT):
                problems[href].add(route)
                continue
            if dest.is_dir():
                dest = dest / "index.html"
            count += 1
            if not dest.is_file():
                problems[href].add(route)
            elif dest in pages and addr.fragment and unquote(addr.fragment) not in pages[dest].ids:
                problems[href].add(route)
    for spec in ["erp", "identity"]:
        rel = Path("openapi") / (spec + ".json")
        if (OUT / rel).read_bytes() != (DOCS / "static" / rel).read_bytes():
            raise RuntimeError(f"Published OpenAPI mismatch for {spec}")
    local_index = list(OUT.glob("offline-search-index.zh.*.json"))
    if len(local_index) != 1 or not json.loads(local_index[0].read_text()):
        raise RuntimeError("Expected a single non-empty local search index")
    if not (OUT / "llms.txt").is_file():
        raise RuntimeError("llms.txt missing")
    for f in (DOCS / "content").rglob("*.md"):
        rel = f.relative_to(DOCS / "content")
        target = rel.parent if f.stem == "_index" else rel.with_suffix("")
        for ext in ["html", "md"]:
            if not (OUT / target / ("index." + ext)).is_file():
                problems[str(target) + "/index." + ext].add(str(rel))
    if problems:
        for ref, locations in sorted(problems.items()):
            print("missing", ref, "from", sorted(locations)[0])
        raise SystemExit(1)
    print(f"{len(pages)} HTML files, {count} local links or assets, both OpenAPI files and search OK")


if __name__ == "__main__":
    check()
