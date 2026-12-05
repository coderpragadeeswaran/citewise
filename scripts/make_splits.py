"""Stratified dev/test split of both eval sets -> data/eval/splits.json.

Strata = (question set, language group (en / multilingual), type, doc_id). Inside each stratum questions are shuffled with a fixed seed and dealt
alternately to dev / test; the starting side alternates between strata so odd-sized strata balance out (~50/50).
ALL tuning uses dev only; final numbers are reported on test.
Run:  python scripts/make_splits.py   (deterministic; rerunning gives the same split)
"""
from __future__ import annotations

import json
import random
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app import config  # noqa: E402

SEED = 42


def main():
    strata = defaultdict(list)
    for setname, fname in (("main", "questions.jsonl"), ("realistic", "questions_realistic.jsonl")):
        for line in (config.EVAL_DIR / fname).read_text(encoding="utf-8").splitlines():
            if line.strip():
                q = json.loads(line)
                lang = "en" if q.get("language", "en") == "en" else "multi"
                strata[(setname, lang, q["type"], q["doc_id"])].append(q["id"])
    rng = random.Random(SEED)
    dev, test = [], []
    flip = 0
    for key in sorted(strata):
        ids = sorted(strata[key])
        rng.shuffle(ids)
        for i, qid in enumerate(ids):
            (dev if (i + flip) % 2 == 0 else test).append(qid)
        flip ^= len(ids) % 2  # odd stratum -> next stratum starts on the other side
    out = {"seed": SEED, "method": "stratified by (set, language group, type, doc_id), alternate assignment after seeded shuffle",
           "dev": sorted(dev), "test": sorted(test)}
    (config.EVAL_DIR / "splits.json").write_text(json.dumps(out, indent=1), encoding="utf-8")
    types = {}
    for (s, lg, t, d), ids in strata.items():
        for qid in ids:
            types[qid] = (s, t if lg == "en" else t + "/" + lg)
    for name, ids in (("dev", dev), ("test", test)):
        c = Counter(types[i] for i in ids)
        print(f"{name}: {len(ids)} questions | " + ", ".join(f"{s[0]}:{t}={n}" for (s, t), n in sorted(c.items())))
    print(f"Wrote {config.EVAL_DIR / 'splits.json'}")


if __name__ == "__main__":
    main()
