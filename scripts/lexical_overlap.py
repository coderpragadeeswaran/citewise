"""Lexical overlap between each eval question and its evidence passage.

overlap = |content words(question) & content words(evidence passage)| / |content words(question)|
  content words: lowercased, stop words removed, light stemming, codes like LS-204 kept as one word
  evidence passage: the full source sentence(s) containing each text evidence string; for figure evidence the
  figure chunk text (vision card) from the document store.

Realistic and paraphrase questions must stay at or below 0.35 (they are meant to avoid the documents' wording).
Run:  python scripts/lexical_overlap.py          (exit code 1 if any realistic/paraphrase question is above 0.35)
"""
from __future__ import annotations

import json
import re
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app import config  # noqa: E402
from app.textnorm import lexical_overlap  # noqa: E402

LIMIT = 0.35
FIG_ID = re.compile(r"^[a-z0-9_]+_fig\d+$")


def load(name):
    p = config.EVAL_DIR / name
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()] if p.exists() else []


def sentence_around(text: str, ev: str) -> str:
    i = text.find(ev)
    if i < 0:
        return ev
    start = max(text.rfind(". ", 0, i) + 2, text.rfind("\n", 0, i) + 1, 0)
    ends = [j for j in (text.find(". ", i + len(ev) - 1), text.find("\n", i + len(ev))) if j >= 0]
    end = min(ends) + 1 if ends else len(text)
    return text[start:end]


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    md = {p.stem: p.read_text(encoding="utf-8") for p in (config.DOCS_DIR / "md").glob("*.md")}
    fig_text = {}
    for p in config.DOC_STORE.glob("*.json"):
        rec = json.loads(p.read_text(encoding="utf-8"))
        for c in rec["chunks"]:
            if c["type"] == "figure":
                fig_text[c["figure_id"]] = c["text"]
    rows = []
    for setname, qs in (("main", load("questions.jsonl")), ("realistic", load("questions_realistic.jsonl"))):
        for q in qs:
            if not q["evidence"]:
                continue
            passage = " ".join(fig_text.get(e, e) if FIG_ID.match(e) else sentence_around(md.get(q["doc_id"], ""), e)
                               for e in q["evidence"])
            rows.append({"set": setname, "id": q["id"], "type": q["type"], "question": q["question"],
                         "overlap": lexical_overlap(q["question"], passage)})
    by = defaultdict(list)
    for r in rows:
        by[(r["set"], r["type"])].append(r["overlap"])
    print(f"{'set':10s} {'type':13s} {'n':>3s} {'avg overlap':>11s} {'max':>6s}")
    for (s, t), v in sorted(by.items()):
        print(f"{s:10s} {t:13s} {len(v):3d} {sum(v) / len(v):11.3f} {max(v):6.3f}")
    for s in ("main", "realistic"):
        v = [r["overlap"] for r in rows if r["set"] == s]
        print(f"{s:10s} {'ALL':13s} {len(v):3d} {sum(v) / len(v):11.3f} {max(v):6.3f}")
    bad = [r for r in rows if (r["set"] == "realistic" or r["type"] == "paraphrase") and r["overlap"] > LIMIT]
    if bad:
        print(f"\n{len(bad)} realistic/paraphrase question(s) above {LIMIT}:")
        for r in bad:
            print(f"  {r['id']} ({r['type']}) {r['overlap']:.2f}: {r['question']}")
        return 1
    print(f"\nOK: every realistic/paraphrase question has overlap <= {LIMIT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
