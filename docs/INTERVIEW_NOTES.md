# citewise: interview notes

Plain-English explanations of each design decision and what it costs, likely interview questions with answers, and
what I'd improve next. Numbers are from the held-out TEST split unless noted.

---

## 1. Design decisions and their trade-offs

### Hybrid retrieval (BM25 + dense)
- **What:** two retrievers. BM25 matches the exact words. A MiniLM bi-encoder in FAISS matches meaning.
- **Why:** they fail in opposite ways. BM25 is perfect on codes like `LS-204` (MRR 1.00 on code questions) but weak on
  paraphrases (0.50). Dense search handles paraphrases better but can miss exact identifiers.
- **Trade-off:** two indexes to build and keep in sync, and two candidate lists to merge. The cost is small (both are
  about 20 ms).

### Weighted Reciprocal Rank Fusion instead of score averaging
- **What:** `w / (k + rank)` summed over the two lists.
- **Why:** BM25 scores (0 to 30+) and cosine similarities (−1 to 1) live on different scales, and they shift with the
  query. RRF uses only ranks, so nothing needs calibrating. The weights let me trust dense a bit more.
- **Trade-off:** it throws away how *confident* each retriever is (rank 1 by a mile counts the same as rank 1 by a
  hair). The re-ranker makes up for it. `k = 10` (not the textbook 60) rewards the top ranks more; tuned on dev.

### Exact-match pin
- **What:** a rare ID-like token in the question guarantees its chunk a top-5 slot.
- **Why:** users paste codes ("what does HLX7-OLE-032 mean?"), and a semantic re-ranker can push the one chunk that
  has the code below chunks that merely *sound* relevant.
- **Trade-off:** a hand-written rule. I restricted it to rare tokens (product names that appear everywhere don't count)
  after seeing a failure in test traces, which I disclose in the README.

### Cross-encoder re-ranking with a blended score
- **What:** `ms-marco-MiniLM-L-6-v2` scores each (question, chunk) pair from the fused top 15. The final score is
  `0.7 · rerank + 0.3 · fusion` (both min-max normalized).
- **Why:** a cross-encoder reads the question and the passage *together*, which a bi-encoder can't. It gave the biggest
  single jump: MRR 0.753 → 0.830. The blend beat pure re-rank on dev because the fusion rank still holds useful
  keyword evidence.
- **Trade-off:** latency. About 0.8 s of the 0.8 s retrieval budget is the re-ranker on CPU. The pool size (15) was
  the smallest with no dev loss, and `RERANK_POOL=8` trades a little quality for speed.

### One Gemini call per turn
- **What:** the query rewrite, the answer, follow-up suggestions and a clarifying question all come back in one JSON
  call.
- **Why:** the free tier allows roughly 8 calls a minute and a small daily budget per model. Three calls per turn would
  triple both cost and latency.
- **Trade-off:** retrieval has to happen *before* the model rewrites the question. So follow-ups are detected locally,
  and when that isn't enough the second pass (below) uses the model's rewrite after the fact.

### Two answer layers, enforced by code (not only by the prompt)
- **What:** grounded sentences carry citations. General-knowledge sentences sit under "Not from your documents" with
  no citations.
- **Why:** users must be able to tell "the document says" from "the AI thinks". Telling the model this isn't enough,
  so verification *moves* any unsupported "grounded" sentence into the general layer with a warning.
- **Trade-off:** the occasional correct sentence gets moved when the checker is unsure (for example, figure wording).
  I prefer a false "not verified" to a false citation.

### Local verification with tuned thresholds
- **What:** the cross-encoder scores the claim against each sentence of the cited chunk, with neighbouring sentences
  merged and an exact numbers check. Thresholds: supported ≥ 3.58, weak ≥ 1.17 (tuned on dev: F1 0.93, precision 0.96).
- **Why:** it's free (no LLM-as-judge calls), deterministic, and it also produces the *pinpoint*: the exact sentence
  to highlight on the page.
- **Trade-off:** a small cross-encoder is not an entailment model. It measures relevance, which correlates with
  support but isn't the same thing. The numbers check covers the most dangerous failure (a wrong number with the right
  wording).

### Citation repair
- **What:** if the cited chunk doesn't support a sentence but another retrieved chunk strongly does, the citation is
  moved and tagged "corrected".
- **Why:** LLMs often state a correct fact and attach the wrong `[S2]`. Repairing it keeps a correct answer instead of
  throwing it away.
- **Trade-off:** it needs a margin so that it doesn't flip between two similar passages. The auto-correction rate on
  test was 0, so here it's mostly insurance.

### Second-pass retrieval
- **What:** if nothing got grounded and the model's standalone query is clearly different from what we searched,
  search again with it. Make one more answer call only if the new top re-rank score beats the old by ≥ 2.0.
- **Why:** slang and vague questions ("what if the boss gets knocked out?") retrieve badly, but the model translates
  them well into document vocabulary ("who takes command if the Habitat Commander is incapacitated"). On that
  example the top score went from −10.96 to −1.01.
- **Trade-off:** sometimes a second call. Three guards limit it: it only runs when nothing was grounded, the score
  must clearly improve, and it is skipped below 20 calls left. On test it was tried on 2/25 questions and used on 1.

### Domain-aware prompt (document cards)
- **What:** every answer prompt includes a 3-line summary and the topics of each loaded document, plus a "domain first"
  rule for slang and a preference for a short clarifying question over an off-topic general answer.
- **Why:** the model only sees 5 retrieved passages, and for "the boss got knocked out" those were bank and depot
  passages (top re-rank score −10.96). Without knowing the library is a habitat manual, it has no reason to read
  "boss" as "Habitat Commander". With the cards it does, and its rewritten query feeds the second pass.
- **Trade-off:** a few hundred more prompt tokens per call, and with many documents the card list must be capped.

### Translation for non-Latin scripts (the one allowed second call)
- **What:** Tamil or Devanagari questions get one tiny, cached translate-to-English call on the cheapest model.
  Retrieval fuses the English and the original queries.
- **Why:** all the local models are English. The earlier fix, a 470 MB multilingual embedding model, still missed 2 of 3
  native-script test questions. Translation gets all 3 to rank 1.
- **Trade-off:** it needs the API (it degrades to the original query when the quota is out), and it is an exception to
  the one-call rule, limited to non-Latin scripts.

### Free-tier engineering
- **What:** a single wrapper with a disk cache, an RPM limiter, a persisted daily counter, retries with jitter,
  per-model cooldowns, a fallback chain and a local extractive fallback answer.
- **Why:** 429 and 503 errors are normal on the free tier, and the app should never crash or show a raw error.
- **A bug worth telling:** the first classifier treated some 503 "high demand" errors like a daily quota and benched
  the best model until midnight. Now transient errors cool down for 2 → 4 → 8 → 10 minutes, and only a real per-day 429
  benches a model for the day. There's a regression test for it.

### Evaluation discipline
- **What:** a dev/test split stratified by set, language, type and document. All tuning on dev, numbers reported on
  test, plus a "realistic users" set with low word overlap (≤ 0.35) against the evidence.
- **Why:** a clean question set flatters retrieval (main MRR 0.92). Realistic questions show the real gap (0.63).
- **Trade-off:** small sets (55 + 25), so I treat differences of about 0.02 as noise, and I disclose every time test
  traces influenced a change.

### Plain JS UI
- **What:** ES modules, no framework, no build step, under 100 KB of JS. Page images come from PyMuPDF, and highlights
  are an SVG overlay in PDF coordinates.
- **Why:** fewer moving parts, and the PDF bounding boxes map straight onto the page image through the SVG viewBox.
- **Trade-off:** state management is manual (a small event bus). Fine at this size, but it would need structure as it
  grows.

---

## 2. Likely interview questions

**Q: Why not just use a vector database and an LLM?**
A: Pure dense retrieval scored MRR 0.738 on my test split. Hybrid + re-rank scored 0.830, and BM25 alone is perfect on
exact codes, where dense isn't. More importantly, "an LLM with context" doesn't guarantee citations are true. I verify
every cited sentence locally and repair or demote the bad ones.

**Q: How do you know a citation is correct?**
A: Each grounded sentence is scored by a cross-encoder against the sentences of its cited chunk, and every number in
the claim must appear in the source. The thresholds were tuned on labeled dev pairs (precision 0.96). On the test
generation run, 93.8 % of grounded sentences were verified as supported and 95.7 % of the model's original citations
were correct.

**Q: What happens when the documents don't contain the answer?**
A: The model says what the documents do and don't contain, then answers from general knowledge under "Not from your
documents", with no citations. On unanswerable test questions, grounding honesty was 1.0: no fake citation, and the
general layer was always labeled.

**Q: Why RRF rather than a learned fusion or score normalization?**
A: With 55 answerable dev questions a learned fusion would overfit. RRF needs no calibration and has two parameters, both
tuned on dev. The cross-encoder then does the fine ordering.

**Q: Your re-ranker costs 0.8 s. How would you make it faster?**
A: A smaller pool (`RERANK_POOL=8`), ONNX or int8 (I measured int8: ~25 % faster, but it changed rankings, so I
didn't ship it), caching (already in place for repeated pairs), a GPU, or a distilled re-ranker. The latency chart in
the Lab makes the trade-off visible.

**Q: How do you handle follow-up questions with only one LLM call?**
A: Retrieval happens before the call, so a cheap local check (short question, pronouns, "what about…") appends the
previous standalone query to the search. The model gets the last 6 turns and writes a new standalone query. If the
answer still comes back ungrounded, the second pass retries with that query.

**Q: How did you evaluate without overfitting?**
A: A stratified dev/test split; all tuning on dev; the final numbers on test; a separate realistic set written to
avoid the documents' wording. I disclose the two times test traces influenced a change (the pin rule, and the Part 3
fixes, which target known test failures) and report before/after numbers.

**Q: What breaks on the free tier and how did you handle it?**
A: 429 rate and daily limits and 503 overloads. I use one wrapper with a disk cache, an RPM limiter, a daily counter,
backoff that honours retry hints, a per-model fallback chain with classified cooldowns, and finally a local extractive
answer, still cited and verified, with a banner. I also fixed a bug where 503s benched the best model for a whole day.

**Q: Multilingual support?**
A: Replies match the user's language and script (test language match 1.0). For retrieval, native-script questions get
a tiny cached translation call, and both queries are fused. That took the 3 native-script test questions from 0/3 with
the evidence at rank 1 (1/3 in the top 5) to 3/3 at rank 1.

**Q: What's the hardest bug you hit?**
A: Either the 503-as-daily-quota misclassification, which silently downgraded every answer to the lite model, or the
pin rule pinning chunks for document names like "Aurora-9" (appearing everywhere), which pushed better chunks out of
the top 5.

**Q: How are figures and scanned pages handled?**
A: Ingestion sends figures and scanned pages to Gemini vision in batches, once, cached. Figures become "figure cards"
(labels, extracted data) that are indexed like text, and the answer call also gets the image. Scanned pages become OCR
chunks. Their evidence is quoted under the page image, because there's no text layer to draw boxes on.

---

## 3. What I'd improve next

1. **An entailment checker** (a small NLI cross-encoder) next to the relevance cross-encoder, so verification tests
   *support*, not just relevance.
2. **Faster re-ranking**: ONNX Runtime with the same weights, or a re-ranker distilled on my own dev pairs, aiming for
   under 300 ms.
3. **Romanized Tamil/Hindi detection** to route Tanglish/Hinglish through translation too (today it relies on English
   nouns and the second pass).
4. **Bigger eval sets** with confidence intervals (bootstrap), and per-document slices.
5. **Figure verification** against the image itself (a vision check) rather than only the extracted card.
6. **Incremental indexing**: FAISS ID maps and BM25 rebuilds per document, instead of rebuilding on upload.
7. **Streaming tokens**: the answer currently arrives after verification. Sentence-level streaming with verification
   per sentence would feel faster.
