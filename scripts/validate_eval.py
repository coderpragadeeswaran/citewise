"""Validate data/eval/questions.jsonl and data/eval/questions_realistic.jsonl.

Checks
1. schema: required fields, known type, unique ids
2. every TEXT evidence string appears verbatim (exact substring) in
   a) the markdown source  data/docs/md/<doc_id>.md   and
   b) the text the system actually extracts from the PDF (app.ingest.load_pdf -> assemble)
   (scanned questions: checked against the scan's source; the PDF has no text layer by design)
3. every FIGURE evidence id exists in data/docs/figures/manifest.json for the same doc
4. figure questions are figure-only: at least one must_include phrase does NOT occur in the document text
5. must_include phrases occur in gold_answer; unanswerable questions have no evidence
6. realistic questions also carry "language" and "style": "realistic"; ids are unique across both files

Run:  python scripts/validate_eval.py
"""
from __future__ import annotations

import json
import re
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.ingest import assemble, load_pdf  # noqa: E402

TYPES = {"factual", "numeric", "exception", "multi_hop", "paraphrase", "keyword_code", "figure", "scanned",
         "unanswerable"}
FIELDS = {"id", "doc_id", "question", "type", "gold_answer", "must_include", "evidence"}
FIG_ID = re.compile(r"^[a-z0-9_]+_fig\d+$")


def contains_phrase(text: str, phrase: str) -> bool:
    pat = r"(?<![\w$])" + re.escape(phrase) + r"(?![\w])"
    return re.search(pat, text, flags=re.I) is not None


def main() -> int:
    qs = []
    for name in ("questions.jsonl", "questions_realistic.jsonl"):
        qpath = ROOT / "data" / "eval" / name
        if qpath.exists():
            for line in qpath.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    q = json.loads(line)
                    q["_file"] = name
                    qs.append(q)
    manifest = json.loads((ROOT / "data" / "docs" / "figures" / "manifest.json").read_text(encoding="utf-8"))
    md_text, pdf_text = {}, {}
    errors: list[str] = []

    def src(doc_id: str) -> tuple[str, str | None]:
        if doc_id not in md_text:
            md_text[doc_id] = (ROOT / "data" / "docs" / "md" / f"{doc_id}.md").read_text(encoding="utf-8")
            pdf = ROOT / "data" / "docs" / f"{doc_id}.pdf"
            loaded = load_pdf(pdf)
            pdf_text[doc_id] = assemble(loaded.blocks)[0] if loaded.blocks else None
        return md_text[doc_id], pdf_text[doc_id]

    seen = set()
    n_text_ev = n_fig_ev = 0
    for q in qs:
        qid = q.get("id", "?")
        missing = FIELDS - q.keys()
        if missing:
            errors.append(f"{qid}: missing fields {missing}")
            continue
        if qid in seen:
            errors.append(f"{qid}: duplicate id")
        if q["_file"] == "questions_realistic.jsonl":
            if q.get("style") != "realistic" or not q.get("language"):
                errors.append(f"{qid}: realistic question needs language + style='realistic'")
        seen.add(qid)
        if q["type"] not in TYPES:
            errors.append(f"{qid}: unknown type {q['type']}")
        md, pdf = src(q["doc_id"])
        for m in q["must_include"]:
            if m.lower() not in q["gold_answer"].lower():
                errors.append(f"{qid}: must_include '{m}' not in gold_answer")
        if q["type"] == "unanswerable":
            if q["evidence"]:
                errors.append(f"{qid}: unanswerable question has evidence")
            continue
        if not q["evidence"]:
            errors.append(f"{qid}: no evidence")
        for ev in q["evidence"]:
            if FIG_ID.match(ev):
                n_fig_ev += 1
                if ev not in manifest:
                    errors.append(f"{qid}: figure '{ev}' not in manifest")
                elif manifest[ev]["doc_id"] != q["doc_id"]:
                    errors.append(f"{qid}: figure '{ev}' belongs to {manifest[ev]['doc_id']}")
                continue
            n_text_ev += 1
            if ev not in md:
                errors.append(f"{qid}: evidence not verbatim in {q['doc_id']}.md: {ev!r}")
            if pdf is not None and ev not in pdf:
                errors.append(f"{qid}: evidence not verbatim in extracted PDF text: {ev!r}")
            if pdf is None and q["type"] != "scanned":
                errors.append(f"{qid}: PDF has no text layer but question is not type 'scanned'")
        if q["type"] == "figure":
            absent = [m for m in q["must_include"] if not contains_phrase(md, m)]
            if not absent:
                errors.append(f"{qid}: figure question but every must_include phrase is in the text: "
                              f"{q['must_include']}")

    counts = Counter(q["type"] for q in qs)
    n_real = sum(q["_file"] == "questions_realistic.jsonl" for q in qs)
    print(f"{len(qs)} questions ({len(qs) - n_real} main + {n_real} realistic) | text evidence: {n_text_ev} | figure evidence: {n_fig_ev}")
    print("by type: " + ", ".join(f"{t}={counts.get(t, 0)}" for t in sorted(TYPES)))
    if errors:
        print(f"\nFAILED with {len(errors)} error(s):")
        for e in errors:
            print("  - " + e)
        return 1
    print("OK: every text evidence string appears verbatim in the markdown source and in the extracted PDF text;")
    print("    every figure evidence id exists; every figure question needs a fact that is absent from the text.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
