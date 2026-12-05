from rank_bm25 import BM25Okapi

from app.index import tokenize


def test_codes_stay_intact():
    toks = tokenize("Close Valve LS-204 and file Form MC-17 (see SAE-2).")
    assert "ls-204" in toks and "mc-17" in toks and "sae-2" in toks
    # parts are emitted too, so "LS 204" style queries still match
    assert "ls" in toks and "204" in toks


def test_decimals_and_units():
    toks = tokenize("Pressure 70.3 kPa, eGFR 45 mL/min.")
    assert "70.3" in toks and "ml/min" in toks
    assert "70" not in toks  # decimals are not split


def test_stopwords_and_case():
    toks = tokenize("The Valve IS closed")
    assert "the" not in toks and "is" not in toks and "valve" in toks and "closed" in toks


def test_light_plural_stemming():
    assert tokenize("valves")[0] == tokenize("valve")[0]
    assert tokenize("batteries") == ["battery"]


def test_bm25_prefers_exact_code():
    docs = ["Valve LS-198 is the old coolant valve.",
            "Valve LS-204 is the primary isolation valve for the coolant loop.",
            "Valve LS-311 is the bypass valve.",
            "Relief valve PV-17 vents to vacuum."]
    bm = BM25Okapi([tokenize(d) for d in docs])
    scores = bm.get_scores(tokenize("What is LS-204?"))
    assert max(range(len(docs)), key=lambda i: scores[i]) == 1
