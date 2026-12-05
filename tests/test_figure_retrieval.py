"""Figure chunks (vision figure cards) must be retrievable through every retrieval mode."""
import json

import pytest

from app import config
from app.ingest import figure_card_text
from app.index import Index
from app.retrieve import MODES, Retriever

CARD = {
    "figure_type": "table", "title": "Critical valve service intervals and torque settings",
    "caption": "A table listing each critical valve, its function, service interval and torque.",
    "text_labels": ["Valve", "Function", "Service interval", "Torque", "LS-204", "LS-311", "PV-17"],
    "data_points": ["LS-204 primary coolant isolation: service every 180 days, torque 45 Nm",
                    "LS-311 coolant bypass: service every 90 days, torque 30 Nm",
                    "PV-17 cabin pressure relief: service every 365 days, torque 22 Nm"],
}


def _text_chunk(i, doc, text):
    return {"id": f"{doc}_c{i:03d}", "doc_id": doc, "type": "text", "text": text,
            "index_text": f"{doc} manual\n{text}", "page": 1}


@pytest.fixture(scope="module")
def idx():
    body = figure_card_text(CARD)
    chunks = [
        _text_chunk(0, "hab", "Valve LS-204 must never be closed while FSP-1 is operating above 10 percent output."),
        _text_chunk(1, "hab", "The habitat grows lettuce, wheat and tomatoes under LED lighting."),
        _text_chunk(2, "hab", "Crew members must exercise two hours per day on the treadmill."),
        _text_chunk(3, "bank", "The overdraft fee is $29 per item, at most three per business day."),
        _text_chunk(4, "bank", "Dormant accounts are charged a fee of $5 per month."),
        {"id": "hab_fig4", "doc_id": "hab", "type": "figure", "figure_id": "hab_fig4", "page": 5,
         "text": "Figure 4: Service intervals and torque settings for critical valves.\n" + body,
         "index_text": "hab manual > Thermal Control\nFigure 4: Service intervals and torque settings.\n" + body},
    ]
    return Index.from_chunks(chunks)


@pytest.mark.parametrize("mode", MODES)
def test_figure_chunk_retrievable(idx, mode):
    r = Retriever(idx).search("How often must valve LS-311 be serviced?", mode=mode, k=3)
    ids = [x["chunk_id"] for x in r["results"]]
    assert "hab_fig4" in ids, (mode, ids)
    fig = next(x for x in r["results"] if x["chunk_id"] == "hab_fig4")
    assert fig["type"] == "figure" and fig["trace"]["chunk_type"] == "figure"


def test_trace_fields(idx):
    r = Retriever(idx).search("valve torque settings", mode="hybrid_rerank", k=3)
    assert {"bm25_ms", "dense_ms", "fusion_ms", "rerank_ms", "total_ms"} <= set(r["latency_ms"])
    t = r["results"][0]["trace"]
    for key in ("bm25_rank", "bm25_score", "dense_rank", "dense_score", "fused_rank", "rerank_rank", "rerank_score"):
        assert key in t
    assert t["rerank_rank"] == 1


def test_doc_filter(idx):
    r = Retriever(idx).search("fee per month", mode="hybrid", k=5, doc_ids=["hab"])
    assert r["results"] and all(x["doc_id"] == "hab" for x in r["results"])


def test_live_add_document(idx):
    rec = {"doc_id": "new", "title": "New", "file_hash": "x", "chunks": [
        _text_chunk(0, "new", "The Zephyr-12 turbine spins at 3,400 rpm during the night shift.")]}
    idx.add_document(rec)
    try:
        r = Retriever(idx).search("Zephyr-12 turbine rpm", mode="hybrid_rerank", k=1)
        assert r["results"][0]["chunk_id"] == "new_c000"
    finally:
        idx.remove_document("new")
    assert "new" not in idx.docs


def test_ingested_figure_chunks_exist():
    p = config.DOC_STORE / "aurora9.json"
    if not p.exists():
        pytest.skip("aurora9 not ingested")
    rec = json.loads(p.read_text(encoding="utf-8"))
    figs = {c["id"]: c for c in rec["chunks"] if c["type"] == "figure"}
    assert set(figs) == {"aurora9_fig1", "aurora9_fig2", "aurora9_fig3", "aurora9_fig4"}
    for c in figs.values():
        assert c["image_path"].endswith(".png") and (config.ROOT / c["image_path"]).exists()
        assert c["page"] is not None


def test_real_figure_retrievable_after_vision():
    p = config.DOC_STORE / "aurora9.json"
    if not p.exists():
        pytest.skip("aurora9 not ingested")
    rec = json.loads(p.read_text(encoding="utf-8"))
    fig = next(c for c in rec["chunks"] if c["id"] == "aurora9_fig4")
    if fig["status"] != "done":
        pytest.skip("vision not run yet")
    idx = Index.load()
    r = Retriever(idx).search("How often does valve LS-311 need to be serviced?", mode="hybrid_rerank", k=5)
    assert "aurora9_fig4" in [x["chunk_id"] for x in r["results"]]
