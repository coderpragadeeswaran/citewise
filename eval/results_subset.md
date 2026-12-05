# Retrieval evaluation

Generated 2026-12-01 18:11:16 | **split: DEV** | 55 answerable questions | 4 docs, 75 chunks (12 figure, 2 OCR) | embeddings `sentence-transformers/all-MiniLM-L6-v2`

Tuned params (dev split): `{"rrf_k": 60, "w_bm25": 1.0, "w_dense": 1.0, "rerank_pool": 20, "alpha": 1.0, "candidates": 30, "pin_exact": true}`  
`part1_hybrid_rerank` = Part 1 settings on the same split: `{"rrf_k": 60, "w_bm25": 1.0, "w_dense": 1.0, "rerank_pool": 20, "alpha": 1.0, "candidates": 30, "pin_exact": false}`

Recall@k = share of evidence items in the top-k; MRR@10 = reciprocal rank of the first relevant chunk; AnswerCov@5 = share of must_include facts in the top-5 text after normalization; p50 = median end-to-end retrieval latency on CPU.


## Main set

| Mode | n | Recall@1 | Recall@3 | Recall@5 | MRR@10 | AnswerCov@5 | p50 ms |
|---|---|---|---|---|---|---|---|
| bm25 | 38 | 0.724 | 0.763 | 0.882 | 0.798 | 0.895 | 0.6 |
| dense | 38 | 0.500 | 0.724 | 0.803 | 0.664 | 0.855 | 20.3 |
| hybrid | 38 | 0.566 | 0.789 | 0.934 | 0.741 | 0.974 | 19.2 |
| hybrid_rerank | 38 | 0.803 | 0.855 | 0.895 | 0.886 | 0.908 | 1143.4 |
| part1_hybrid_rerank | 38 | 0.803 | 0.829 | 0.868 | 0.876 | 0.882 | 20.2 |

## Realistic-user set

| Mode | n | Recall@1 | Recall@3 | Recall@5 | MRR@10 | AnswerCov@5 | p50 ms |
|---|---|---|---|---|---|---|---|
| bm25 | 17 | 0.235 | 0.471 | 0.500 | 0.372 | 0.647 | 0.6 |
| dense | 17 | 0.265 | 0.647 | 0.706 | 0.499 | 0.824 | 20.3 |
| hybrid | 17 | 0.324 | 0.588 | 0.676 | 0.495 | 0.735 | 19.2 |
| hybrid_rerank | 17 | 0.382 | 0.618 | 0.618 | 0.526 | 0.706 | 1143.4 |
| part1_hybrid_rerank | 17 | 0.382 | 0.618 | 0.618 | 0.526 | 0.706 | 20.2 |

## Combined (main + realistic)

| Mode | n | Recall@1 | Recall@3 | Recall@5 | MRR@10 | AnswerCov@5 | p50 ms |
|---|---|---|---|---|---|---|---|
| bm25 | 55 | 0.573 | 0.673 | 0.764 | 0.667 | 0.818 | 0.6 |
| dense | 55 | 0.427 | 0.700 | 0.773 | 0.613 | 0.846 | 20.3 |
| hybrid | 55 | 0.491 | 0.727 | 0.855 | 0.665 | 0.900 | 19.2 |
| hybrid_rerank | 55 | 0.673 | 0.782 | 0.809 | 0.775 | 0.846 | 1143.4 |
| part1_hybrid_rerank | 55 | 0.673 | 0.764 | 0.791 | 0.768 | 0.827 | 20.2 |

## MRR@10 by question type (combined)

| Type | n | bm25 | dense | hybrid | hybrid_rerank | part1_hybrid_rerank |
|---|---|---|---|---|---|---|
| factual | 4 | 1.000 | 0.531 | 0.812 | 1.000 | 1.000 |
| numeric | 8 | 0.688 | 0.556 | 0.708 | 0.701 | 0.701 |
| exception | 6 | 0.833 | 0.861 | 0.722 | 0.833 | 0.917 |
| multi_hop | 6 | 0.528 | 0.607 | 0.658 | 0.552 | 0.552 |
| paraphrase | 16 | 0.375 | 0.594 | 0.494 | 0.709 | 0.709 |
| keyword_code | 3 | 1.000 | 0.167 | 0.528 | 1.000 | 0.704 |
| figure | 9 | 0.889 | 0.593 | 0.819 | 0.815 | 0.815 |
| scanned | 3 | 0.667 | 1.000 | 0.833 | 1.000 | 1.000 |

## Recall@5 by question type (combined)

| Type | n | bm25 | dense | hybrid | hybrid_rerank | part1_hybrid_rerank |
|---|---|---|---|---|---|---|
| factual | 4 | 1.000 | 0.750 | 1.000 | 1.000 | 1.000 |
| numeric | 8 | 0.750 | 0.938 | 0.688 | 0.688 | 0.688 |
| exception | 6 | 1.000 | 0.833 | 1.000 | 1.000 | 1.000 |
| multi_hop | 6 | 0.667 | 0.500 | 0.750 | 0.333 | 0.333 |
| paraphrase | 16 | 0.562 | 0.750 | 0.812 | 0.812 | 0.812 |
| keyword_code | 3 | 1.000 | 0.333 | 1.000 | 1.000 | 0.667 |
| figure | 9 | 0.889 | 0.889 | 0.889 | 0.889 | 0.889 |
| scanned | 3 | 0.667 | 1.000 | 1.000 | 1.000 | 1.000 |

## Latency per stage (hybrid_rerank, CPU)

| Stage | p50 ms | p95 ms |
|---|---|---|
| bm25 | 0.6 | 0.8 |
| dense | 26.3 | 31.5 |
| fusion | 0.2 | 0.3 |
| rerank | 1117.4 | 1297.4 |
| total | 1143.4 | 1325.1 |

Incomplete Recall@5 under hybrid_rerank: a05, a10, h03, h09, p11, r01, r03, r10, r15, r19, r29, r30  
Questions where an exact-match pin is in the top-5: a03, a14, m09, m15, h02, h04, h14, k02
