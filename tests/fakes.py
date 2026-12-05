"""Fake Gemini client + clock for offline tests (no network, no quota)."""
from __future__ import annotations

import json

from app.llm import LLM, ModelState, Usage


class FakeAPIError(Exception):
    def __init__(self, code, msg):
        super().__init__(f"{code} {msg}")
        self.code = code


class FakeResp:
    def __init__(self, text):
        self.text = text


class FakeModels:
    """script: model -> list of outcomes (Exception | str | callable(model, contents, config) -> str), consumed in
    order; responder: fallback callable used when a model has no scripted outcome left."""

    def __init__(self, script=None, responder=None, listed=None):
        self.script = script or {}
        self.responder = responder
        self.listed = listed or []
        self.calls = []

    def generate_content(self, model, contents, config):
        self.calls.append({"model": model, "config": config, "contents": contents})
        seq = self.script.get(model, [])
        if seq:
            out = seq.pop(0)
        elif self.responder is not None:
            out = self.responder
        else:
            out = FakeAPIError(404, "NOT_FOUND model")
        if callable(out) and not isinstance(out, Exception):
            out = out(model, contents, config)
        if isinstance(out, Exception):
            raise out
        return FakeResp(out)

    def list(self):
        return self.listed


class FakeModelInfo:
    def __init__(self, name, actions=("generateContent",)):
        self.name = name
        self.supported_actions = list(actions)


class FakeClient:
    def __init__(self, script=None, responder=None, listed=None):
        self.models = FakeModels(script, responder, listed)


class Clock:
    def __init__(self, t=1_000_000.0):
        self.t = t
        self.slept = []

    def __call__(self):
        return self.t

    def sleep(self, d):
        self.slept.append(d)
        self.t += d


def make_llm(tmp_path, script=None, models=("m1", "m2"), rpm=100, daily=50, key="k", responder=None, listed=None,
             clock=None, caps=None):
    clock = clock or Clock()
    usage = Usage(tmp_path / "usage.json", clock=clock)
    llm = LLM(api_key=key, models=list(models) if models else None, rpm=rpm, daily_limit=daily,
              client=FakeClient(script, responder, listed), usage=usage, cache_dir=tmp_path / "cache",
              sleep=clock.sleep, log=lambda *_: None, state=ModelState(tmp_path / "models.json", clock=clock),
              caps=caps)
    return llm, clock


def prompt_text(contents) -> str:
    return next((c for c in reversed(contents) if isinstance(c, str)), "")


def source_blocks(prompt: str) -> dict[str, str]:
    """Parse '[S1] ...' / '[F1] ...' source blocks out of an answer prompt -> {label: text}."""
    out, cur, buf = {}, None, []
    body = prompt.split("SOURCES:", 1)[-1].split("QUESTION:", 1)[0]
    for line in body.splitlines():
        if line.startswith("[") and "]" in line[:5]:
            if cur:
                out[cur] = "\n".join(buf)
            cur, buf = line[1:line.index("]")], []
        elif cur is not None:
            buf.append(line)
    if cur:
        out[cur] = "\n".join(buf)
    return out


def answer_json(grounded=(), general=(), intent="doc_question", standalone="", language="en", follow_ups=None,
                clarify=""):
    return json.dumps({"intent": intent, "standalone_query": standalone, "language": language,
                       "grounded": [{"text": t, "english": e or t, "citations": list(c)} for t, c, e in
                                    [(g[0], g[1], g[2] if len(g) > 2 else None) for g in grounded]],
                       "general": [{"text": t} for t in general],
                       "follow_ups": follow_ups if follow_ups is not None else ["q1?", "q2?", "q3?"],
                       "needs_clarification": clarify})
