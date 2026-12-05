"""Colored terminal demo of one citewise conversation (real Gemini; cached turns are free).

    python scripts/demo_ask.py                 # the 7-turn demo session
    python scripts/demo_ask.py --style simple  # brief | detailed | simple
    python scripts/demo_ask.py --no-color

Prints, per turn: the two answer layers, citations with verification labels and pinpoint evidence, faithfulness,
the model used (or the quota fallback), and per-stage timings. A plain-text copy goes to eval/demo_output.txt.
"""
from __future__ import annotations

import argparse
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

TURNS = [
    ("greeting", "hi! what can you help me with?"),
    ("doc question", "How much does Meridian charge for an overdraft?"),
    ("follow-up", "and what about for kids?"),
    ("figure", "Which trial site has signed up the most patients so far?"),
    ("scanned doc", "where do we gather if the fire alarm goes off at the depot?"),
    ("out of documents", "what's a good way to build an emergency savings fund?"),
    ("Tanglish", "depot la racking aisle kulla forklift evlo speed la pogalam?"),
]

C = {"b": "\033[1m", "dim": "\033[2m", "g": "\033[32m", "y": "\033[33m", "r": "\033[31m", "c": "\033[36m",
     "m": "\033[35m", "bl": "\033[34m", "x": "\033[0m"}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--style", default="brief", choices=["brief", "detailed", "simple"])
    ap.add_argument("--no-color", action="store_true")
    args = ap.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    os.system("")  # enable ANSI colors in the Windows console
    col = {} if args.no_color else C
    lines: list[str] = []

    def out(s=""):
        print(s)
        lines.append(re.sub(r"\033\[[0-9;]*m", "", s))

    def k(name):
        return col.get(name, "")

    from app.answer import Engine
    from app.retrieve import warm_up

    eng = Engine()
    eng.llm.discover()
    warm_up(eng.index)
    out(f"{k('b')}citewise demo{k('x')}  |  {eng.llm.budget_line()}")
    sid = None
    for n, (kind, q) in enumerate(TURNS, 1):
        r = eng.ask(q, session_id=sid, style=args.style)
        sid = r["session_id"]
        a = r["answer"]
        out("")
        out(f"{k('b')}{k('bl')}[{n}] {kind}{k('x')}  {k('b')}You:{k('x')} {q}")
        meta = r["llm"]
        model = f"{meta['model']}{' (cache)' if meta['cached'] else ''}" if meta["model"] else "local fallback"
        out(f"{k('dim')}    intent={r['intent']}  language={r['language']}  follow-up retrieval="
            f"{r['follow_up_detected']}  retrieval query: {r['retrieval_query'][:90]}{k('x')}")
        if a.get("banner"):
            out(f"    {k('y')}{k('b')}! {a['banner']}{k('x')}")
        if a["grounded"]:
            out(f"    {k('g')}{k('b')}From your documents{k('x')}")
        for g in a["grounded"]:
            tag = {"supported": f"{k('g')}supported", "weak": f"{k('y')}weak"}.get(g["status"], g["status"])
            fix = f" {k('m')}auto-corrected{k('x')}" if g.get("auto_corrected") else ""
            labels = " ".join(f"[{c['label']}]" for c in g["citations"])
            out(f"      • {g['text']} {k('c')}{labels}{k('x')}  ({tag}{k('x')}{fix})")
            if g.get("english") and g["english"] != g["text"]:
                out(f"        {k('dim')}en: {g['english']}{k('x')}")
            for c in g["citations"][:1]:
                p = c["pinpoint"]
                where = f"{c['doc_id']} p.{p['page']}" + (f" {c['figure_id']}" if c.get("figure_id") else "")
                box = f", {len(p['boxes'])} box(es)" if p.get("boxes") else (f", {p['locate']}" if p.get("locate") else "")
                out(f"        {k('dim')}evidence ({where}, score {c['score']}{box}): \"{p['text'][:150]}\"{k('x')}")
        if a["general"]:
            label = a.get("general_label")
            out(f"    {k('y')}{k('b')}{label}{k('x')}" if label else f"    {k('b')}Reply{k('x')}")
            for g in a["general"]:
                warn = f" {k('r')}({g['warning']}){k('x')}" if g.get("warning") else ""
                out(f"      • {g['text']}{warn}")
        if a.get("needs_clarification"):
            out(f"    {k('m')}? {a['needs_clarification']}{k('x')}")
        if a["follow_ups"]:
            out(f"    {k('dim')}follow-ups: " + " | ".join(a["follow_ups"]) + k("x"))
        t = r["timings_ms"]
        stages = " ".join(f"{s}={t[s]:.0f}" for s in ("understanding", "searching", "fusing", "re-ranking",
                                                       "writing", "verifying") if s in t)
        faith = "n/a" if r["faithfulness"] is None else f"{r['faithfulness']:.2f}"
        out(f"    {k('dim')}faithfulness={faith}  model={model}  timings ms: {stages} total={t['total']:.0f}{k('x')}")
    b = eng.llm.budget()
    out("")
    out(f"{k('b')}Gemini today:{k('x')} {b['used_today']} calls used, {b['remaining_today']} left, "
        f"active model {b['active_model']}, cache hit rate {b['cache']['hit_rate_today']}")
    (ROOT / "eval" / "demo_output.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
