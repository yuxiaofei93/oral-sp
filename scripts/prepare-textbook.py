"""Create portable, page-addressable textbook data from the source PDF and optional OCR."""

import argparse
import hashlib
import json
import re
import unicodedata
from pathlib import Path

from pypdf import PdfReader

TITLE = "口腔黏膜病学（第5版）"
BOOK_ID = "oral-mucosal-diseases-5"
CORRECTIONS = {
    "口腔扁平苔薛": "口腔扁平苔藓",
    "扁平苔薛样": "扁平苔藓样",
    "口腔黏膜下纤维性:变": "口腔黏膜下纤维性变",
    "良性淋巴组织增生性J唇炎": "良性淋巴组织增生性唇炎",
    "特发性血小板减少性紫瘢": "特发性血小板减少性紫癜",
}


def clean_text(value):
    value = unicodedata.normalize("NFKC", value)
    value = "".join(char for char in value if char.isprintable() or char.isspace())
    value = re.sub(r"(?<=[\u3400-\u9fff])[ \t]+(?=[\u3400-\u9fff])", "", value)
    return re.sub(r"[ \t]+", " ", value).strip()


def clean_heading(value):
    value = clean_text(value).rstrip(" '")
    for original, corrected in CORRECTIONS.items():
        value = value.replace(original, corrected)
    return value


def read_outline(reader, entries, parent=()):
    records = []
    heading = parent
    for entry in entries:
        if isinstance(entry, list):
            records.extend(read_outline(reader, entry, heading))
        else:
            heading = (*parent, clean_heading(entry.title))
            records.append({
                "path": list(heading), "pdf_page": reader.get_destination_page_number(entry) + 1
            })
    return records


def page_sections(outline, page):
    top = [record for record in outline if len(record["path"]) == 1]
    chapter = next(record for record in reversed(top) if record["pdf_page"] <= page)
    branches = [
        record for record in outline
        if len(record["path"]) == 2 and record["path"][0] == chapter["path"][0]
    ]
    sections = [record["path"] for record in branches if record["pdf_page"] == page]
    previous = [record["path"] for record in branches if record["pdf_page"] < page]
    if previous:
        sections.insert(0, previous[-1])
    return sections or [chapter["path"]]


def body_lines(raw, ocr, print_page, headings):
    if ocr:
        candidates = [
            line["text"] for line in ocr
            if 0.025 <= line["box"][1] <= 0.975
            and (line["box"][1] > 0.12 or clean_text(line["text"]) not in headings)
        ]
    else:
        candidates = raw.splitlines()
    lines = []
    for value in candidates:
        value = clean_text(value)
        value = re.sub(r"口腔[粘點豬䴴貊勃]膜", "口腔黏膜", value)
        value = re.sub(r"遗疡|凌疡|渍疡|漬瘍|潰瘍", "溃疡", value)
        value = re.sub(r"钓(?=病因|治疗|发生|诊断|鉴别|临床|发病|表现|疗效)", "的", value)
        if not value or value == str(print_page) or not re.search(r"[\w\u3400-\u9fff]", value):
            continue
        lines.append(value)
    return lines


def section_ranges(sections, lines):
    if len(sections) == 1:
        return [(0, len(lines), sections)]
    transitions = []
    for section in sections[1:]:
        title = clean_heading(section[-1])
        position = next((
            index for index, line in enumerate(lines) if clean_heading(line).startswith(title)
        ), None)
        if position is not None:
            transitions.append((position, section))
    if len(transitions) != len(sections) - 1:
        return [(0, len(lines), sections)]
    boundaries = [(0, sections[0]), *sorted(transitions), (len(lines), None)]
    return [
        (start, boundaries[index + 1][0], [section])
        for index, (start, section) in enumerate(boundaries[:-1])
    ]


def split_lines(lines, target=460, overlap=85):
    start = 0
    while start < len(lines):
        end, size = start, 0
        while end < len(lines) and size < target:
            size += len(lines[end]) + 1
            end += 1
        if end == len(lines):
            yield start, end, "\n".join(lines[start:end])
            break
        yield start, end, "\n".join(lines[start:end])
        next_start, size = end, 0
        while next_start - 1 > start and size < overlap:
            next_start -= 1
            size += len(lines[next_start]) + 1
        start = next_start


def write_records(path, records):
    temporary_path = path.with_suffix(path.suffix + ".tmp")
    with temporary_path.open("w", encoding="utf-8") as stream:
        for record in records:
            print(json.dumps(record, ensure_ascii=False), file=stream)
    temporary_path.replace(path)
    with path.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    return {"sha256": digest, "records": len(records)}


def prepare(pdf, output, ocr_path):
    with pdf.open("rb") as stream:
        source_hash = hashlib.file_digest(stream, "sha256").hexdigest()
    reader = PdfReader(pdf)
    if len(reader.pages) != 227:
        raise ValueError("本脚本的印刷页码映射针对当前 227 页的第 5 版 PDF。")
    outline = read_outline(reader, reader.outline)
    if [(row["pdf_page"], row["path"][-1]) for row in outline if len(row["path"]) == 1][2] != (
        18, "第一章口腔黏膜病学导论"
    ):
        raise ValueError("本 PDF 的书签和页码布局与已验证的版本不同。")
    ocr = {}
    if ocr_path:
        with ocr_path.open(encoding="utf-8") as stream:
            rows = [json.loads(line) for line in stream]
        ocr = {row["pdf_page"]: row["lines"] for row in rows}
        if len(ocr) != len(rows) or set(ocr) - set(range(1, len(reader.pages) + 1)):
            raise ValueError("OCR 有重复或无效的 PDF 页号。")

    pages, passages = [], []
    for number, page in enumerate(reader.pages, start=1):
        raw = page.extract_text()
        print_page = number - 17 if 18 <= number <= 220 else None
        sections = page_sections(outline, number) if number >= 14 else []
        # The cover, title pages, front matter and back matter are retained for reuse only.
        candidate = ocr.get(number) or []
        embedded_lines = body_lines(raw, [], print_page, [])
        ocr_lines = body_lines("", candidate, print_page, [node[0] for node in sections])
        prefer_ocr = bool(candidate) and sum(map(len, ocr_lines)) >= max(
            80, int(0.72 * sum(map(len, embedded_lines)))
        )
        lines = ocr_lines if prefer_ocr else embedded_lines
        pages.append({
            "pdf_page": number,
            "print_page": print_page,
            "sections": sections,
            "source": "apple_vision" if prefer_ocr else "embedded",
            "ocr_attempted": number in ocr,
            "line_count": len(lines),
            "lines": lines,
            "embedded_text": raw,
            "ocr_lines": candidate,
        })
        if print_page is None:
            continue
        passage_number = 0
        for offset, end_of_section, passage_sections in section_ranges(sections, lines):
            for start, end, value in split_lines(lines[offset:end_of_section]):
                if len(value) < 30:
                    continue
                passage_number += 1
                passages.append({
                    "id": f"{BOOK_ID}-p{number:03d}-{passage_number:02d}",
                    "pdf_page": number,
                    "print_page": print_page,
                    "sections": passage_sections,
                    "line_start": offset + start + 1,
                    "line_end": offset + end,
                    "table_or_figure": bool(re.search(r"(?:^|\n)[表图]\s*\d+[-–]", value)),
                    "text": value,
                })

    output.mkdir(parents=True, exist_ok=True)
    manifest = {
        "schema_version": 1,
        "id": BOOK_ID,
        "title": TITLE,
        "edition": 5,
        "editor": "陈谦明",
        "isbn": "978-7-117-29389-1",
        "source_sha256": source_hash,
        "pdf_page_count": len(pages),
        "outline": outline,
        "data": {
            "pages.jsonl": write_records(output / "pages.jsonl", pages),
            "passages.jsonl": write_records(output / "passages.jsonl", passages),
        },
    }
    write_records(output / "manifest.json", [manifest])
    print(f"PDF {len(pages)} 页 · OCR 优先 {sum(p['source'] == 'apple_vision' for p in pages)} 页"
          f" · 检索片段 {len(passages)} 条")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pdf", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--ocr", type=Path, help="JSONL generated by textbook-ocr.swift")
    args = parser.parse_args()
    prepare(args.pdf, args.output, args.ocr)
