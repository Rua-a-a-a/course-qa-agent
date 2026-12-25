"""Prepare verified page images and optionally run local OCR; never imports into KB."""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import subprocess
from pathlib import Path

EXPECTED_SHA256 = "0ef0eaa66e76ad946d732c8824bb9faf1ca65e7aac427d913bf6a752e7457258"
RANGES = ((4, "形式化说明技术", 91, 105),
          (5, "总体设计", 107, 131),
          (6, "详细设计", 133, 159))
DEFAULT_OUTPUT = Path("data/ocr/ch4_6")
PILOT = {75, 91, 117}


def sha256(path: Path) -> str:
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def page_map() -> list[dict]:
    rows = []
    for chapter_no, chapter_title, first, last in RANGES:
        for pdf_page in range(first, last + 1):
            printed_page = pdf_page - 16
            page_id = f"ch{chapter_no}_p{printed_page:02d}"
            rows.append(dict(chapter_no=chapter_no, chapter_title=chapter_title,
                             printed_page=printed_page, pdf_file_page_index=pdf_page-1,
                             pdf_display_page=pdf_page, page_id=page_id,
                             image=f"pages/{page_id}.png",
                             raw_text=f"raw/{page_id}.txt"))
    return rows


def atomic_text(path: Path, data: str) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(data, encoding="utf-8")
    tmp.replace(path)


def prepare(pdf: Path, output: Path, dpi: int) -> None:
    import fitz
    if not pdf.is_file() or sha256(pdf) != EXPECTED_SHA256:
        raise ValueError("PDF hash mismatch: use the exact original 364-page PDF.")
    if output.exists():
        raise ValueError(f"Output exists: {output}. Use a new empty path; do not overwrite.")
    with fitz.open(pdf) as doc:
        if len(doc) != 364:
            raise ValueError("Unexpected PDF page count.")
        rows = page_map()
        output.mkdir(parents=True)
        (output / "pages").mkdir()
        (output / "raw").mkdir()
        for row in rows:
            page = doc[row["pdf_file_page_index"]]
            pix = page.get_pixmap(dpi=dpi, colorspace=fitz.csGRAY, alpha=False)
            target = output / row["image"]
            pix.save(target)
            row["image_sha256"] = sha256(target)
            row["pdf_text_layer_chars"] = len(page.get_text().strip())
            print(f"PREPARED: {row['page_id']} (PDF {row['pdf_display_page']})", flush=True)
        manifest = dict(source_file=pdf.name, source_pdf_sha256=EXPECTED_SHA256,
                        source_page_count=len(doc), rendered_dpi=dpi,
                        omitted_blank_pdf_pages=[106, 132, 160], pages=rows)
        atomic_text(output / "page_manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2) + "\n")
    print(f"PAGE PREPARATION COMPLETE: {len(rows)} pages; {output}")


def load_manifest(output: Path) -> list[dict]:
    manifest = json.loads((output / "page_manifest.json").read_text(encoding="utf-8"))
    if manifest["source_pdf_sha256"] != EXPECTED_SHA256:
        raise ValueError("Manifest source hash mismatch.")
    rows = manifest["pages"]
    if [{k: row[k] for k in expected} for row, expected in zip(rows, page_map())] != page_map() or len(rows) != 67:
        raise ValueError("Manifest page map mismatch.")
    for row in rows:
        if sha256(output / row["image"]) != row["image_sha256"]:
            raise ValueError(f"Image hash mismatch: {row['page_id']}")
    return rows


def check_tesseract(executable: str) -> str:
    resolved = shutil.which(executable)
    if not resolved:
        raise ValueError("Tesseract not found. If using another OCR tool, use prepared PNG pages instead.")
    result = subprocess.run([resolved, "--list-langs"], capture_output=True,
                            text=True, encoding="utf-8", errors="replace", timeout=30, check=True)
    langs = set((result.stdout + "\n" + result.stderr).splitlines())
    if not {"chi_sim", "eng"}.issubset({s.strip() for s in langs}):
        raise ValueError("Tesseract requires BOTH chi_sim and eng language packs; refusing English-only OCR.")
    return resolved


def run_ocr(output: Path, executable: str, pilot: bool) -> None:
    rows = load_manifest(output)
    executable = check_tesseract(executable)
    selected = [r for r in rows if not pilot or r["printed_page"] in PILOT]
    for r in selected:
        raw = output / r["raw_text"]
        if raw.exists() and raw.read_text(encoding="utf-8").strip():
            print(f"EXISTING: {r['page_id']}", flush=True)
            continue
        result = subprocess.run([executable, str(output / r["image"]), "stdout",
                                 "-l", "chi_sim+eng", "--psm", "3"],
                                capture_output=True, encoding="utf-8", errors="strict",
                                timeout=300, check=True)
        content = result.stdout.strip()
        if not content:
            raise ValueError(f"OCR produced empty text: {r['page_id']}. Review source image.")
        atomic_text(raw, content + "\n")
        print(f"OCR: {r['page_id']} ({len(content)} chars)", flush=True)
    print(f"{'PILOT' if pilot else 'RAW'} OCR COMPLETE: {len(selected)} pages; NOT reviewed.")


def draft(output: Path) -> None:
    rows = load_manifest(output)
    blocks = []
    report = []
    for row in rows:
        path = output / row["raw_text"]
        content = path.read_text(encoding="utf-8").strip() if path.is_file() else ""
        count = len(re.findall(r"[\u3400-\u9fff]", content))
        report.append(dict(page_id=row["page_id"], raw_exists=bool(content),
                           chinese_chars=count, review_status="pending_review",
                           flags=(["missing_raw"] if not content else []) +
                                 (["low_chinese_count"] if count < 30 else [])))
        if content:
            # Preserve raw OCR. The reviewer removes headers, checks formulae and diagrams.
            blocks.append(f"[印刷页码：{row['printed_page']}]\n{content}")
    atomic_text(output / "ocr_review_status.json", json.dumps(report, ensure_ascii=False, indent=2)+"\n")
    if len(blocks) != len(rows):
        raise ValueError(f"Raw pages incomplete: {len(blocks)}/{len(rows)}. See ocr_review_status.json.")
    target = output / "textbook_ch4_6_OCR_DRAFT.md"
    if target.exists():
        raise ValueError(f"Draft exists: {target}; refusing to overwrite possible manual edits.")
    atomic_text(target, "\n\n".join(blocks)+"\n")
    print(f"OCR DRAFT READY: {len(blocks)} pages; pending manual review. DO NOT PUBLISH.")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    sub = parser.add_subparsers(dest="action", required=True)
    prep = sub.add_parser("prepare")
    prep.add_argument("--pdf", type=Path, required=True)
    prep.add_argument("--dpi", type=int, choices=[250, 300, 350], default=300)
    ocr = sub.add_parser("ocr")
    ocr.add_argument("--tesseract", default="tesseract")
    ocr.add_argument("--pilot", action="store_true")
    sub.add_parser("draft")
    args = parser.parse_args()
    try:
        if args.action == "prepare":
            prepare(args.pdf, args.output, args.dpi)
        elif args.action == "ocr":
            run_ocr(args.output, args.tesseract, args.pilot)
        else:
            draft(args.output)
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as exc:
        parser.exit(1, f"ERROR: {exc}\n")


if __name__ == "__main__":
    main()
