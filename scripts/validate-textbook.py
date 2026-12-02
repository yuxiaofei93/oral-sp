"""Validate the textbook files and representative retrieval queries."""

import argparse
import hashlib
import json
from collections import Counter
from pathlib import Path

from modules.simulation.textbook import load_textbook

RETRIEVAL_CASES = (
    ("复发性阿弗他溃疡", "复发 间歇期 自限性 问诊", 70, 74),
    ("口腔白斑病", "擦除 病理检查 诊断", 111, 116),
    ("口腔扁平苔藓", "双侧 白色条纹 鉴别诊断", 104, 109),
    ("创伤性溃疡", "局部刺激 病史 部位", 81, 83),
    ("口腔念珠菌病", "假膜 刮除 诊断", 44, 49),
    ("天疱疮", "尼氏征 诊断 鉴别", 87, 92),
    ("白塞病", "口腔 溃疡 眼 生殖器", 75, 80),
    ("口腔黏膜病的检查与诊断", "病史采集 检查", 32, 34),
    ("唾液腺恶性肿瘤", "问诊 诊断", None, None),
    ("不存在的虚构疾病", "问诊 诊断", None, None),
)


def require(condition, message):
    if not condition:
        raise ValueError(message)


def validate(directory, pdf):
    manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
    if pdf:
        with pdf.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        require(digest == manifest["source_sha256"], "The source PDF checksum differs.")

    page_data = (directory / "pages.jsonl").read_bytes()
    expected = manifest["data"]["pages.jsonl"]
    require(hashlib.sha256(page_data).hexdigest() == expected["sha256"], "Page checksum differs.")
    pages = {page["pdf_page"]: page for page in map(json.loads, page_data.splitlines())}
    require(
        list(pages) == list(range(1, 228)) and len(pages) == expected["records"],
        "PDF page sequence or count differs.",
    )
    for number, page in pages.items():
        require(page["line_count"] == len(page["lines"]), f"Page {number} line count differs.")
        expected_page = number - 17 if 18 <= number <= 220 else None
        require(page["print_page"] == expected_page, f"Print page differs for PDF {number}.")

    index = load_textbook(directory)
    covered = set()
    for passage in index.passages:
        page = pages[passage["pdf_page"]]
        start, end = passage["line_start"], passage["line_end"]
        require(1 <= start <= end <= page["line_count"], f"Invalid lines for {passage['id']}")
        require(
            passage["print_page"] == page["print_page"]
            and passage["text"] == "\n".join(page["lines"][start - 1:end])
            and all(path in page["sections"] for path in passage["sections"]),
            f"Page content or section differs for {passage['id']}.",
        )
        covered.add(passage["pdf_page"])
    require(covered == set(range(18, 221)), "A numbered textbook page is not indexed.")

    results = []
    for diagnosis, query, first, last in RETRIEVAL_CASES:
        hits = index.search(query, anchors=[diagnosis])[:3]
        hits = [hit["pdf_page"] for hit in hits]
        if first is None:
            require(not hits, f"Unexpected result for {diagnosis}.")
        else:
            in_section = sum(first <= n <= last for n in hits)
            require(
                bool(hits) and first <= hits[0] <= last and in_section >= 2,
                f"Expected PDF pages {first}–{last} for {diagnosis}, got {hits}.",
            )
        results.append({"topic": diagnosis, "top_pdf_pages": hits, "passed": True})

    return {
        "source_sha256": manifest["source_sha256"],
        "passages_sha256": index.version,
        "pdf_pages": len(pages),
        "indexed_print_pages": len(covered),
        "ocr_attempted_pdf_pages": sum(page["ocr_attempted"] for page in pages.values()),
        "preferred_text_sources": dict(Counter(page["source"] for page in pages.values())),
        "passages": len(index.passages),
        "retrieval_checks": results,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--source-pdf", type=Path)
    args = parser.parse_args()
    print(json.dumps(validate(args.directory, args.source_pdf), ensure_ascii=False, indent=2))
