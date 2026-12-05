#!/usr/bin/env python3
"""Extract the text of course files, page by page.

Usage: extract.py --out DIR FILE...

Writes DIR/<stem>.txt with "=== page N ===" markers and DIR/index.json.
Supports pdf (needs pdfinfo and pdftotext), pptx, docx, txt and md.
"""

import argparse
import json
import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path
from xml.etree import ElementTree

if sys.version_info < (3, 10):
    found = "{}.{}".format(*sys.version_info[:2])
    sys.exit(f"error: study-guide needs Python 3.10 or later (this is {found})")

MIN_PAGE_CHARS = 40
SLIDE_NAME = re.compile(r"ppt/slides/slide(\d+)\.xml")


def run_tool(name: str, *args: str) -> str:
    if not shutil.which(name):
        raise RuntimeError(f"{name} not found on PATH (install poppler)")
    done = subprocess.run([name, *args], capture_output=True)
    if done.returncode != 0:
        detail = done.stderr.decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"{name} failed: {detail}")
    return done.stdout.decode("utf-8", errors="replace")


def pdf_pages(path: Path) -> list[str]:
    source = str(path.resolve())
    info = run_tool("pdfinfo", source)
    found = re.search(r"^Pages:\s+(\d+)", info, re.MULTILINE)
    if not found:
        raise RuntimeError(f"pdfinfo gave no page count for {path.name}")
    count = int(found.group(1))
    # pdftotext ends every page with a form feed.
    pages = run_tool("pdftotext", "-enc", "UTF-8", "-layout", source, "-").split("\f")
    return (pages + [""] * count)[:count]


def collect_text(element: ElementTree.Element, parts: list[str]) -> None:
    """Append the text under an Office XML element, in document order."""
    name = element.tag.rpartition("}")[2]
    # Fallback repeats the content of its Choice sibling; pPr holds only formatting.
    if name in ("Fallback", "pPr"):
        return
    if name == "t":
        parts.append(element.text or "")
    if name in ("tab", "br"):
        parts.append("\t" if name == "tab" else "\n")
    for child in element:
        collect_text(child, parts)
    if name == "p":
        parts.append("\n")


def xml_text(archive: zipfile.ZipFile, member: str) -> str:
    parts: list[str] = []
    collect_text(ElementTree.fromstring(archive.read(member)), parts)
    return "".join(parts)


def pptx_pages(path: Path) -> list[str]:
    with zipfile.ZipFile(path) as archive:
        matches = filter(None, map(SLIDE_NAME.fullmatch, archive.namelist()))
        slides = sorted(matches, key=lambda match: int(match.group(1)))
        if not slides:
            raise ValueError(f"no slides found in {path.name}")
        return [xml_text(archive, match.string) for match in slides]


def docx_pages(path: Path) -> list[str]:
    # A docx has no fixed pages, so the whole document is page 1.
    with zipfile.ZipFile(path) as archive:
        return [xml_text(archive, "word/document.xml")]


def plain_pages(path: Path) -> list[str]:
    return [path.read_text(encoding="utf-8-sig")]


READERS = {
    "pdf": pdf_pages,
    "pptx": pptx_pages,
    "docx": docx_pages,
    "txt": plain_pages,
    "md": plain_pages,
}


def kind_of(path: Path) -> str:
    kind = path.suffix.lower().lstrip(".")
    if kind not in READERS:
        supported = ", ".join(READERS)
        raise ValueError(f"unsupported file type: {path.name} (supported: {supported})")
    if not path.is_file():
        raise ValueError(f"file not found: {path}")
    return kind


def check_targets(paths: list[Path], out: Path) -> None:
    """Refuse runs where one output would replace another output or a source file."""
    seen: dict[str, str] = {}
    for path in paths:
        key = path.stem.casefold()
        if key in seen:
            raise ValueError(
                f"{seen[key]} and {path.name} would both write {path.stem}.txt; "
                "rename one or extract them into different folders"
            )
        seen[key] = path.name
        target = out / f"{path.stem}.txt"
        if target.exists() and any(target.samefile(source) for source in paths):
            raise ValueError(f"output would overwrite the source file {target.name}")


def read_pages(path: Path, kind: str) -> list[str]:
    try:
        return READERS[kind](path)
    except (zipfile.BadZipFile, KeyError, ElementTree.ParseError) as error:
        raise ValueError(f"cannot read {path.name} as {kind}: {error}") from error
    except UnicodeDecodeError as error:
        raise ValueError(f"{path.name} is not valid UTF-8: {error}") from error
    except RuntimeError as error:
        raise RuntimeError(f"{path.name}: {error}") from error


def is_empty(page: str) -> bool:
    return len("".join(page.split())) < MIN_PAGE_CHARS


def extract(paths: list[Path], out: Path) -> list[dict]:
    """Write one text file per source plus index.json, and return the index."""
    paths = [Path(path) for path in paths]
    out = Path(out)
    kinds = [kind_of(path) for path in paths]
    check_targets(paths, out)
    # Read everything before writing, so a bad file leaves no partial output.
    documents = [read_pages(path, kind) for path, kind in zip(paths, kinds)]

    out.mkdir(parents=True, exist_ok=True)
    index = []
    for path, kind, pages in zip(paths, kinds, documents):
        text = "".join(
            f"=== page {number} ===\n{page.strip(chr(10) + chr(12))}\n\n"
            for number, page in enumerate(pages, 1)
        )
        (out / f"{path.stem}.txt").write_text(text, encoding="utf-8")
        empty = [number for number, page in enumerate(pages, 1) if is_empty(page)]
        index.append(
            {"file": path.name, "kind": kind, "pages": len(pages), "empty_pages": empty}
        )
    (out / "index.json").write_text(
        json.dumps(index, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return index


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Extract the text of course files.")
    parser.add_argument("--out", required=True, type=Path, help="output folder")
    parser.add_argument("files", nargs="+", type=Path, help="pdf, pptx, docx, txt or md")
    try:
        args = parser.parse_args(argv)
    except SystemExit as stop:
        # argparse exits 2 on bad usage; every error of this CLI exits 1.
        return 1 if stop.code else 0
    try:
        index = extract(args.files, args.out)
    except (ValueError, RuntimeError, OSError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    for entry in index:
        empty = ", ".join(map(str, entry["empty_pages"])) or "none"
        print(f"{entry['file']}: {entry['pages']} pages, empty: {empty}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
