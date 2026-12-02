"""Search the portable textbook passages using Chinese character bigrams."""

import hashlib
import json
import math
import re
import unicodedata
from collections import Counter, defaultdict
from functools import lru_cache
from pathlib import Path


def normalized(value):
    return re.sub(r"[^\w\u3400-\u9fff]", "", unicodedata.normalize("NFKC", value).casefold())


def terms(value):
    runs = re.findall(
        r"[\u3400-\u9fff]+|[a-z0-9]+", unicodedata.normalize("NFKC", value).casefold()
    )
    return {
        term
        for run in runs
        for term in (
            [run[i:i + 2] for i in range(len(run) - 1)]
            if "\u3400" <= run[0] <= "\u9fff" and len(run) > 1 else [run]
        )
    }


class TextbookIndex:
    def __init__(self, manifest, passages, version):
        self.title = manifest["title"]
        self.version = version
        self.passages = passages
        self.postings = defaultdict(list)
        self.headings = []
        self.texts = []
        self.section_titles = []
        for index, passage in enumerate(passages):
            headings = " ".join(" ".join(path) for path in passage["sections"])
            self.headings.append(normalized(headings))
            self.texts.append(normalized(passage["text"]))
            self.section_titles.append({
                normalized(re.sub(r"^第.{1,3}节\s*", "", path[-1]))
                for path in passage["sections"]
            })
            for token in terms(headings + " " + passage["text"]):
                self.postings[token].append(index)

    def search(self, query, anchors=(), limit=6):
        scores = Counter()
        anchors = tuple(dict.fromkeys(
            term for value in anchors if len(term := normalized(value)) >= 3
        ))
        matches = Counter()
        for token in terms(" ".join((query, *anchors))):
            positions = self.postings.get(token, ())
            if not positions or len(positions) > len(self.passages) / 3:
                continue
            weight = math.log((len(self.passages) + 1) / len(positions))
            for position in positions:
                scores[position] += weight
                matches[position] += 1
        anchored = set()
        for position, heading in enumerate(self.headings):
            for rank, anchor in enumerate(anchors):
                if anchor in self.section_titles[position]:
                    weight = 55
                elif anchor in heading:
                    weight = 28
                elif anchor in self.texts[position]:
                    weight = 20
                else:
                    continue
                anchored.add(position)
                scores[position] += weight / (1 + 0.3 * rank)
        selected = []
        pages = Counter()
        for position, _ in sorted(scores.items(), key=lambda pair: (-pair[1], pair[0])):
            passage = self.passages[position]
            page = passage["pdf_page"]
            relevant = position in anchored if anchors else matches[position] >= 3
            if not relevant or pages[page] >= 2:
                continue
            pages[page] += 1
            selected.append(passage)
            if len(selected) == limit:
                break
        return selected

    def topics_mentioned(self, value):
        query = normalized(value)
        topics = sorted(
            {title for titles in self.section_titles for title in titles if len(title) >= 3},
            key=lambda title: (-len(title), title),
        )
        found = []
        for topic in topics:
            if topic in query and not any(topic in match for match in found):
                found.append(topic)
        return found

    def citation(self, passage):
        return {
            "id": passage["id"],
            "title": self.title,
            "sections": passage["sections"],
            "pdf_page": passage["pdf_page"],
            "print_page": passage["print_page"],
            "table_or_figure": passage.get("table_or_figure", False),
            "excerpt": passage["text"],
        }


def load_textbook(directory):
    directory = Path(directory)
    manifest_path = directory / "manifest.json"
    return _load_textbook(directory, manifest_path.stat().st_mtime_ns)


@lru_cache(maxsize=2)
def _load_textbook(directory, _manifest_mtime):
    manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
    if manifest["schema_version"] != 1:
        raise ValueError("Unsupported textbook schema version")
    filename = "passages.jsonl"
    description = manifest["data"][filename]
    data = (directory / filename).read_bytes()
    version = hashlib.sha256(data).hexdigest()
    if description["sha256"] != version:
        raise ValueError("Textbook passage checksum mismatch")
    passages = [json.loads(line) for line in data.splitlines()]
    if not passages or len(passages) != description["records"] or len({
        passage["id"] for passage in passages
    }) != len(passages):
        raise ValueError("Invalid textbook passage count or identifier")
    return TextbookIndex(manifest, passages, version)
