# Retrieval evaluation

Generated 2026-12-01 19:36:37 | **split: TEST** | 55 answerable questions | 4 docs, 75 chunks (12 figure, 2 OCR) | embeddings `sentence-transformers/all-MiniLM-L6-v2`

Tuned params (dev split): `{"hybrid": {"rrf_k": 10, "w_bm25": 0.5, "w_dense": 1.5, "rerank_pool": 20, "alpha": 1.0, "candidates": 30, "pin_exact": true, "crosslingual": false}, "hybrid_rerank": {"rrf_k": 10, "w_bm25": 1.25, "w_dense": 1.5, "rerank_pool": 15, "alpha": 0.7, "candidates": 30, "pin_exact": true, "crosslingual": false}}`  
`part1_hybrid_rerank` = Part 1 settings on the same split: `{"rrf_k": 60, "w_bm25": 1.0, "w_dense": 1.0, "rerank_pool": 20, "alpha": 1.0, "candidates": 30, "pin_exact": false, "crosslingual": false, "translate": false}`

Recall@k = share of evidence items in the top-k; MRR@10 = reciprocal rank of the first relevant chunk; AnswerCov@5 = share of must_include facts in the top-5 text after normalization; p50 = median end-to-end retrieval latency on CPU.


## Main set

| Mode | n | Recall@1 | Recall@3 | Recall@5 | MRR@10 | AnswerCov@5 | p50 ms |
|---|---|---|---|---|---|---|---|
| bm25 | 38 | 0.724 | 0.895 | 0.921 | 0.816 | 0.921 | 0.5 |
| dense | 38 | 0.724 | 0.895 | 0.908 | 0.824 | 0.921 | 22.4 |
| hybrid | 38 | 0.750 | 0.908 | 0.934 | 0.848 | 0.947 | 19.5 |
| hybrid_rerank | 38 | 0.855 | 0.974 | 0.974 | 0.920 | 0.974 | 789.8 |
| part1_hybrid_rerank | 38 | 0.855 | 0.921 | 0.974 | 0.908 | 0.974 | 1015.1 |

## Realistic-user set

| Mode | n | Recall@1 | Recall@3 | Recall@5 | MRR@10 | AnswerCov@5 | p50 ms |
|---|---|---|---|---|---|---|---|
| bm25 | 17 | 0.294 | 0.471 | 0.529 | 0.397 | 0.618 | 0.5 |
| dense | 17 | 0.353 | 0.706 | 0.765 | 0.546 | 0.824 | 22.4 |
| hybrid | 17 | 0.353 | 0.706 | 0.706 | 0.542 | 0.794 | 19.5 |
| hybrid_rerank | 17 | 0.529 | 0.647 | 0.765 | 0.627 | 0.824 | 789.8 |
| part1_hybrid_rerank | 17 | 0.353 | 0.412 | 0.588 | 0.437 | 0.647 | 1015.1 |

## Combined (main + realistic)

| Mode | n | Recall@1 | Recall@3 | Recall@5 | MRR@10 | AnswerCov@5 | p50 ms |
|---|---|---|---|---|---|---|---|
| bm25 | 55 | 0.591 | 0.764 | 0.800 | 0.687 | 0.827 | 0.5 |
| dense | 55 | 0.609 | 0.836 | 0.864 | 0.738 | 0.891 | 22.4 |
| hybrid | 55 | 0.627 | 0.846 | 0.864 | 0.753 | 0.900 | 19.5 |
| hybrid_rerank | 55 | 0.754 | 0.873 | 0.909 | 0.830 | 0.927 | 789.8 |
| part1_hybrid_rerank | 55 | 0.700 | 0.764 | 0.855 | 0.762 | 0.873 | 1015.1 |

## MRR@10 by question type (combined)

| Type | n | bm25 | dense | hybrid | hybrid_rerank | part1_hybrid_rerank |
|---|---|---|---|---|---|---|
| factual | 4 | 1.000 | 0.833 | 0.875 | 1.000 | 1.000 |
| numeric | 9 | 0.750 | 0.944 | 0.944 | 0.917 | 0.806 |
| exception | 4 | 0.750 | 0.792 | 0.786 | 0.800 | 0.800 |
| multi_hop | 5 | 0.500 | 0.590 | 0.592 | 0.547 | 0.522 |
| paraphrase | 16 | 0.501 | 0.561 | 0.614 | 0.726 | 0.632 |
| keyword_code | 4 | 1.000 | 0.833 | 0.833 | 1.000 | 1.000 |
| figure | 9 | 0.722 | 0.704 | 0.685 | 0.870 | 0.861 |
| scanned | 4 | 0.750 | 1.000 | 1.000 | 1.000 | 0.750 |

## Recall@5 by question type (combined)

| Type | n | bm25 | dense | hybrid | hybrid_rerank | part1_hybrid_rerank |
|---|---|---|---|---|---|---|
| factual | 4 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 |
| numeric | 9 | 0.889 | 1.000 | 1.000 | 1.000 | 0.889 |
| exception | 4 | 0.750 | 0.750 | 0.750 | 1.000 | 1.000 |
| multi_hop | 5 | 0.600 | 0.900 | 0.700 | 0.600 | 0.600 |
| paraphrase | 16 | 0.688 | 0.625 | 0.750 | 0.812 | 0.750 |
| keyword_code | 4 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 |
| figure | 9 | 0.889 | 1.000 | 0.889 | 1.000 | 1.000 |
| scanned | 4 | 0.750 | 1.000 | 1.000 | 1.000 | 0.750 |

## Latency per stage (hybrid_rerank, CPU)

| Stage | p50 ms | p95 ms |
|---|---|---|
| bm25 | 0.5 | 0.7 |
| dense | 17.8 | 20.2 |
| fusion | 0.2 | 0.2 |
| rerank | 770.5 | 838.6 |
| total | 789.8 | 856.5 |

Incomplete Recall@5 under hybrid_rerank: p03, r06, r13, r15, r30  
Questions where an exact-match pin is in the top-5: a09, a15, a19, h13, r20

# Generation evaluation

Generated 2026-12-01 20:00:41 | **split: TEST** | 25 questions (limit 25, round-robin over set x language x type) | fallback answers: 0

Correctness = normalized must_include coverage of the answer; faithfulness = share of grounded sentences verified as supported; citation precision = share of the model's original citations that support their sentence; auto-correction = share of grounded sentences whose citation was repaired locally; grounding honesty (unanswerable) = no grounded sentence AND a labeled general-knowledge layer; language match = reply in the user's language/script (multilingual questions).

## Overall and by set

| Slice | n | Correctness | Faithfulness | Citation precision | Auto-correction | Grounding honesty | Language match |
|---|---|---|---|---|---|---|---|
| all | 25 | 1.000 | 0.938 | 0.957 | 0.000 | 1.000 | 1.000 |
| main | 14 | 1.000 | 0.893 | 0.962 | 0.000 | 1.000 | - |
| realistic | 11 | 1.000 | 1.000 | 0.950 | 0.000 | 1.000 | 1.000 |

## By question type

| Slice | n | Correctness | Faithfulness | Citation precision | Auto-correction | Grounding honesty | Language match |
|---|---|---|---|---|---|---|---|
| exception | 3 | 1.000 | 1.000 | 1.000 | 0.000 | - | - |
| factual | 2 | 1.000 | 1.000 | 1.000 | 0.000 | - | - |
| figure | 3 | 1.000 | 0.833 | 0.667 | 0.000 | - | - |
| keyword_code | 3 | 1.000 | 1.000 | 1.000 | 0.000 | - | - |
| multi_hop | 3 | 1.000 | 1.000 | 1.000 | 0.000 | - | - |
| numeric | 3 | 1.000 | 1.000 | 1.000 | 0.000 | - | 1.000 |
| paraphrase | 3 | 1.000 | 1.000 | 1.000 | 0.000 | - | 1.000 |
| scanned | 3 | 1.000 | 1.000 | 1.000 | 0.000 | - | 1.000 |
| unanswerable | 2 | - | 0.000 | - | 0.000 | 1.000 | - |

## Per question

| id | type | lang | correctness | faithfulness | grounded | general | model |
|---|---|---|---|---|---|---|---|
| a07 | exception | en | 1.000 | 1.000 | 1 | 0 | gemini-3.5-flash-lite (cache) |
| a01 | factual | en | 1.000 | 1.000 | 1 | 0 | gemini-3.5-flash-lite (cache) |
| a18 | figure | en | 1.000 | 0.500 | 1 | 1 | gemini-3.5-flash-lite (cache) |
| a15 | keyword_code | en | 1.000 | 1.000 | 3 | 0 | gemini-3.5-flash-lite (cache) |
| a09 | multi_hop | en | 1.000 | 1.000 | 2 | 0 | gemini-3.5-flash-lite (cache) |
| a04 | numeric | en | 1.000 | 1.000 | 1 | 0 | gemini-3.5-flash-lite (cache) |
| a13 | paraphrase | en | 1.000 | 1.000 | 1 | 0 | gemini-3.5-flash-lite (cache) |
| k01 | scanned | en | 1.000 | 1.000 | 1 | 0 | gemini-3.5-flash-lite (cache) |
| u01 | unanswerable | en | - | 0.000 | 0 | 2 | gemini-3.5-flash-lite (cache) |
| r24 | exception | en | 1.000 | 1.000 | 1 | 0 | gemini-3.5-flash-lite (cache) |
| r07 | figure | en | 1.000 | 1.000 | 1 | 0 | gemini-3.5-flash-lite (cache) |
| r20 | keyword_code | en | 1.000 | 1.000 | 2 | 0 | gemini-3.5-flash-lite (cache) |
| r06 | multi_hop | en | 1.000 | 1.000 | 2 | 0 | gemini-3.5-flash-lite (cache) |
| r04 | numeric | en | 1.000 | 1.000 | 1 | 0 | gemini-3.5-flash-lite (cache) |
| r09 | paraphrase | en | 1.000 | 1.000 | 1 | 0 | gemini-3.5-flash-lite (cache) |
| r33 | scanned | en | 1.000 | 1.000 | 1 | 0 | gemini-3.5-flash-lite (cache) |
| r22 | unanswerable | en | - | - | 0 | 2 | gemini-3.5-flash-lite (cache) |
| r35 | numeric | hi | 1.000 | 1.000 | 1 | 0 | gemini-3.5-flash-lite (cache) |
| r36 | paraphrase | hi | 1.000 | 1.000 | 3 | 0 | gemini-3.5-flash-lite (cache) |
| r37 | scanned | ta | 1.000 | 1.000 | 1 | 0 | gemini-3.5-flash-lite (cache) |
| m08 | exception | en | 1.000 | 1.000 | 1 | 0 | gemini-3.5-flash-lite (cache) |
| a02 | factual | en | 1.000 | 1.000 | 1 | 0 | gemini-3.5-flash-lite (cache) |
| a19 | figure | en | 1.000 | 1.000 | 1 | 0 | gemini-3.5-flash-lite (cache) |
| m16 | keyword_code | en | 1.000 | 1.000 | 1 | 0 | gemini-3.5-flash-lite (cache) |
| m11 | multi_hop | en | 1.000 | 1.000 | 2 | 0 | gemini-3.5-flash-lite (cache) |
