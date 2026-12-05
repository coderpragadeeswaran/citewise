# Retrieval evaluation

Generated 2026-12-01 17:28:57 | 61 answerable questions | 4 docs, 73 chunks (12 figure, 0 OCR) | items pending vision: 13 | embeddings: `sentence-transformers/all-MiniLM-L6-v2`

Recall@k = share of a question's evidence items found in the top-k chunks; MRR@10 = reciprocal rank of the first relevant chunk. A chunk is relevant if it contains an evidence string or is the evidence figure chunk.

## Overall

| Mode | Recall@1 | Recall@3 | Recall@5 | MRR@10 | ms/query |
|---|---|---|---|---|---|
| bm25 | 0.623 | 0.820 | 0.893 | 0.750 | 0.7 |
| dense | 0.508 | 0.730 | 0.803 | 0.665 | 17.6 |
| hybrid | 0.557 | 0.828 | 0.910 | 0.723 | 17.4 |
| hybrid_rerank | 0.623 | 0.828 | 0.893 | 0.758 | 1717.0 |

## Recall@5 by question type

| Type | n | bm25 | dense | hybrid | hybrid_rerank |
|---|---|---|---|---|---|
| factual | 8 | 1.000 | 1.000 | 1.000 | 1.000 |
| numeric | 9 | 1.000 | 0.944 | 0.944 | 1.000 |
| exception | 7 | 1.000 | 1.000 | 1.000 | 1.000 |
| multi_hop | 6 | 0.917 | 0.583 | 0.833 | 0.917 |
| paraphrase | 9 | 0.889 | 0.889 | 1.000 | 1.000 |
| keyword_code | 6 | 1.000 | 0.667 | 1.000 | 0.833 |
| figure | 12 | 0.917 | 0.833 | 1.000 | 0.917 |
| scanned | 4 | 0.000 | 0.000 | 0.000 | 0.000 |

## MRR@10 by question type

| Type | n | bm25 | dense | hybrid | hybrid_rerank |
|---|---|---|---|---|---|
| factual | 8 | 1.000 | 0.660 | 0.875 | 1.000 |
| numeric | 9 | 1.000 | 0.911 | 0.944 | 1.000 |
| exception | 7 | 1.000 | 1.000 | 1.000 | 1.000 |
| multi_hop | 6 | 0.806 | 0.736 | 0.833 | 0.783 |
| paraphrase | 9 | 0.574 | 0.747 | 0.713 | 0.870 |
| keyword_code | 6 | 1.000 | 0.500 | 0.764 | 0.852 |
| figure | 12 | 0.478 | 0.495 | 0.467 | 0.381 |
| scanned | 4 | 0.000 | 0.000 | 0.000 | 0.000 |

Questions with incomplete Recall@5 under hybrid_rerank: a10, m19, h14, k01, k02, k03, k04
