import pytest

from app.retrieve import rrf


def test_rrf_hand_computed():
    bm25 = ["a", "b", "c"]
    dense = ["c", "a", "d"]
    out = dict(rrf([bm25, dense], k=60))
    assert out["a"] == pytest.approx(1 / 61 + 1 / 62)
    assert out["c"] == pytest.approx(1 / 63 + 1 / 61)
    assert out["b"] == pytest.approx(1 / 62)
    assert out["d"] == pytest.approx(1 / 63)
    order = [cid for cid, _ in rrf([bm25, dense], k=60)]
    assert order == ["a", "c", "b", "d"]


def test_rrf_single_list_preserves_order():
    assert [c for c, _ in rrf([["x", "y", "z"]])] == ["x", "y", "z"]


def test_rrf_ties_broken_by_first_appearance():
    # b and c each appear once at rank 1 -> equal scores; b appears first
    order = [c for c, _ in rrf([["b"], ["c"]])]
    assert order == ["b", "c"]


def test_rrf_k_changes_scores_not_agreement():
    a = rrf([["p", "q"], ["q", "p"]], k=1)
    assert a[0][1] == pytest.approx(a[1][1])  # symmetric lists tie
    assert dict(rrf([["p"]], k=10))["p"] == pytest.approx(1 / 11)


def test_rrf_empty():
    assert rrf([[], []]) == []
