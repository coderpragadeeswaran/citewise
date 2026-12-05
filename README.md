# citewise

**Citation-grounded document Q&A.** Ask a question about your own documents (PDF, Word, Markdown, text; with figures
and scanned pages) and get an answer whose every document claim carries a footnote that points to the exact sentence
on the real page and has been **checked by a local model**. Anything the documents don't cover is answered separately,
labeled **"Good to know · not from your documents"** in the app, with no citations.

Stack: Python · FAISS · BM25 (`rank_bm25`) · Sentence-Transformers · Cross-Encoder re-ranking · Gemini API
(`google-genai`) · FastAPI. The UI is plain HTML/CSS/JS ES modules with no framework and no build step.

## The app

| | |
|---|---|
| ![Home, light](docs/screenshots/1-home-light.png) | ![Home, dark](docs/screenshots/2-home-dark.png) |
| **Home (Light "Nordic")**: ask anything, document cards with starter questions, a drop zone | **Home (Dark "Midnight")**: the same, with a circular theme reveal from the toggle |
| ![Answer with the source panel](docs/screenshots/3-answer-source-light.png) | ![Thinking state](docs/screenshots/4-thinking-dark.png) |
| **An answer**: a key-fact tile, cited sentences, "Checked against your document", and the real PDF page with the sentence highlighted; hovering a citation draws a line to it | **Thinking**: friendly progress steps from the server's live stages, with skeletons shaped like the answer |
| ![Chat menu](docs/screenshots/5-chat-menu.png) | ![Mobile bottom sheet](docs/screenshots/6-mobile-sheet.png) |
| **Chats**: grouped by date, rename inline, delete with Undo | **Mobile (390 px)**: drawer sidebar, sources as a swipe-down bottom sheet |

Features
- **Chats per document**: every chat is about one document or "All documents"; several chats per document; titles are
  made locally from the first question (no AI call); rename inline; delete with a 6-second Undo (built-in documents are
  never deleted); the URL is `/chat/{id}`, so refresh and back/forward work.
- **Answers**: question headings rather than chat bubbles. Each answer has 1-3 **key-fact tiles** (returned by the same single
  Gemini call and kept only if the value appears in a verified sentence), numbered citation pills with a quote preview,
  a trust badge ("Checked against your document"), a subtle "Couldn't fully confirm this part" marker on weak sentences,
  a collapsible source list, a separate **"Good to know · not from your documents"** block, clarifying questions with
  one-click chips, follow-up chips, and Copy / Read aloud / Share (Markdown with sources) / Retry.
- **Source panel**: the rendered PDF page with highlight boxes that draw in like a marker; page arrows, zoom, "Open full
  document"; figures with a lightbox and their extracted data; scanned pages with the matched sentence quoted.
  Resizable on desktop, an overlay on tablets, a bottom sheet on phones.
- **Uploads**: drop a file anywhere (or use the attach button); a progress ring with plain-language stages; the new
  document's chat opens when it's ready. Uploaded documents can be deleted (index, cached files and chats).
- **Voice** (browser only, no AI quota): the composer turns into a voice bar with a live waveform, transcript and timer;
  hold Space to talk; auto-send after silence; read aloud highlights the spoken sentence and its evidence; hands-free mode.
- **Polish**: Light / Dark / System themes, a command palette (Ctrl+K), `/` focuses the composer, Esc closes panels,
  full keyboard support, ARIA live answers, WCAG AA contrast in both themes, `prefers-reduced-motion` respected.
- **No technical text in the app.** When the AI is busy or out of quota it says "We're getting a lot of questions right
  now, so here's what your document says directly" and shows cited passages from the document.
- **`/lab`** (hidden, not linked): X-Ray (each passage's rank across BM25 → dense → fusion → re-rank, time per step),
  Compare (the 4 retrieval modes side by side), Evaluation (TEST-split charts + notes) and System (models, budget).

## Architecture

```mermaid
flowchart LR
  subgraph Ingest["Ingestion (python -m app.ingest)"]
    D[PDF / DOCX / MD / TXT] --> P[PyMuPDF text + layout]
    D --> V[Figures + scanned pages]
    V -->|batched vision call| G1[(Gemini)]
    P --> C[Heading-aware chunks<br/>150-220 words]
    G1 --> FC[Figure cards / OCR chunks]
    C --> IX[BM25 + FAISS index]
    FC --> IX
    C --> CARD[Document cards<br/>1 cached call per doc]
  end
  subgraph Ask["Each question (/api/ask/stream)"]
    Q[Question] --> T{Non-Latin script?}
    T -->|yes: tiny cached call| TR[English query + original]
    T -->|no| R
    TR --> R[BM25 top-30 + dense top-30]
    R --> F[Weighted RRF]
    F --> PIN[Exact-match pin]
    PIN --> RR[Cross-encoder re-rank<br/>pool 15, blended score]
    RR --> S[Top-5 sources]
    S --> W[ONE Gemini call:<br/>answer + standalone query + follow-ups]
    CARD --> W
    W --> VER[Local verification<br/>+ citation repair]
    VER -->|nothing grounded and the<br/>model's query clearly differs| SP[Second-pass retrieval]
    SP -->|top score beats old by margin| W2[ONE more answer call]
    VER --> OUT[Grounded layer with footnotes<br/>+ 'Not from your documents' layer]
    W2 --> OUT
  end
  OUT --> UI[Web app]
```

## How it works

**Hybrid retrieval.** BM25 (keywords, codes, exact numbers) and a MiniLM bi-encoder in FAISS (paraphrases) each
return their top 30 chunks. Neither one wins everywhere: on the TEST split BM25 is perfect on code/ID questions
(MRR 1.00) but weak on paraphrases (0.50), while dense search does better on paraphrases (0.56) and numbers but misses
some codes (0.83).

**Weighted Reciprocal Rank Fusion.** `score(d) = w_bm25/(k + rank_bm25) + w_dense/(k + rank_dense)`. RRF only uses ranks,
so the two incomparable score scales never need calibrating. `k` and the weights were tuned on the DEV split
(`k = 10, w_bm25 = 1.25, w_dense = 1.5` for the re-rank pool).

**Exact-match pin.** If the query contains an ID-like token (letters + digits + hyphens, e.g. `HLX7-OLE-032`, `LS-204`)
that is *rare* in the corpus, the chunk that contains it is guaranteed a top-5 slot (rank 1 if nothing in the top 5
contains it). Number-unit words (`30-day`) and document names (`Aurora-9`) don't count. The X-Ray marks pinned chunks.

**Cross-encoder re-rank.** `ms-marco-MiniLM-L-6-v2` reads each (question, chunk) pair from the fused top 15. The final
score blends both signals: `0.7 · rerank_norm + 0.3 · fusion_norm` (the blend beat plain re-ranking on dev MRR). Scores
are LRU-cached and the models are warmed up at startup.

**One Gemini call per turn.** The prompt has the last 6 turns, compact **document cards** (3-line summary + topics per
document, so slang is read in the documents' domain: "the boss got knocked out" in a habitat manual means "the Habitat
Commander is incapacitated"), the top 5 sources labeled `[S1]..`/`[F1]..` (figure images attached), an uncertain
coverage hint and the answer style. JSON output holds intent, a standalone query, the language, `grounded`
sentences with citations (plus an English rendering for checking), `general` sentences, follow-ups, and an
optional clarifying question with one-click options.

**Local verification.** Every grounded sentence is scored by the cross-encoder against the sentences of the chunk it cites
(a bi-encoder prefilter, plus merging of neighbouring sentences, plus a numbers check: every number in the claim must
appear in the source). It gets the label *supported* (≥ 3.583) or *weak* (≥ 1.173); both thresholds were tuned on dev
(F1 0.931, precision 0.959). The best sentence becomes the **pinpoint**, located on the PDF page with `page.search_for` to get
highlight boxes.

**Citation repair.** If the cited chunk doesn't support a sentence but another retrieved chunk clearly does, the citation
is moved (shown as "corrected"). If nothing supports it, the sentence is moved to the general layer with a warning,
so a sentence that carries a citation can never contain general knowledge.

**Second-pass retrieval.** If nothing ends up grounded, the intent is a document question, and the model's
`standalone_query` differs meaningfully from what was searched (content-word Jaccard < 0.6), citewise searches again
with that query. Only if the new top re-rank score beats the old one by a margin (2.0) does it make **one** more answer
call. It is skipped when fewer than 20 calls remain today, and the trace and X-Ray mark it.

**Multilingual.** Questions in Tamil or Devanagari script get one tiny, cached translate-to-English call on the
cheapest available model. Retrieval fuses the English query with the original, and the reply comes back in the
user's language and script (verification uses the English rendering). The 470 MB cross-lingual embedding model is
now optional (`CROSSLINGUAL_EMBED_MODEL` in `.env`).

## Free-tier strategy

The Gemini key is free tier, so 429 / 503 errors are normal. Every call goes through `app/llm.py`:

- **Disk cache** for every call (keyed by model, prompt, system, images and schema). Ingestion and eval runs are
  resumable, and a cached answer from any model in the chain is reused.
- **Client-side limits**: `GEMINI_RPM` (8/min) plus a daily counter persisted to disk (`GEMINI_DAILY_LIMIT` 200, following
  Gemini's Pacific-time day). The UI's inkwell gauge shows what's left.
- **Retries with jitter** that honour the server's retry delay, max 4 tries per model.
- **Model fallback chain** discovered with `models.list()` (free). Errors are classified carefully: 503 / "high demand"
  is *transient* and cools a model down for 2 → 4 → 8 → 10 minutes; only a real per-day 429 cools it down until
  midnight Pacific.
- **Graceful degradation**: when every model is exhausted, the answer is a local extractive one built from the
  re-ranked sentences, still cited and verified, under the banner "AI quota reached, showing direct evidence from the
  documents."
- **Few calls by design**: query rewriting, the answer and follow-ups come from one call; retrieval, re-ranking and
  verification are 100 % local; vision calls are batched.

## Windows setup (5 commands)

From the project folder in PowerShell:

```powershell
py -3 -m venv .venv; .\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
copy .env.example .env      # then put your GEMINI_API_KEY in .env
python -m app.ingest        # builds the index from data/docs (cached and resumable)
python run.py               # starts the server and opens http://127.0.0.1:8000
```

After that, double-click **`start.bat`** to launch. Tests: `python -m pytest -q`
(107 tests, offline, using a fake Gemini client).

## Results (held-out TEST split)

Retrieval, 55 answerable questions (38 clean "main" + 17 typed like real users: typos, slang, Indian English, Tamil and
Hindi). p50/p95 = end-to-end retrieval latency on a laptop CPU.

| Mode | R@1 | R@3 | R@5 | MRR@10 | AnswerCov@5 | p50 ms | p95 ms |
|---|---|---|---|---|---|---|---|
| bm25 | 0.591 | 0.764 | 0.800 | 0.687 | 0.827 | 0.5 | 0.9 |
| dense | 0.609 | 0.836 | 0.864 | 0.738 | 0.891 | 22 | 26 |
| hybrid (weighted RRF) | 0.627 | 0.846 | 0.864 | 0.753 | 0.900 | 20 | 27 |
| **hybrid_rerank** | **0.754** | **0.873** | **0.909** | **0.830** | **0.927** | 790 | 857 |
| Part 1 baseline (equal RRF, no pin, no translation) | 0.700 | 0.764 | 0.855 | 0.762 | 0.873 | 1015 | 1096 |

By set (MRR@10 / R@5): main bm25 0.816 / 0.921 → hybrid_rerank **0.920 / 0.974**; realistic bm25 0.397 / 0.529 →
hybrid_rerank **0.627 / 0.765**.

Answer generation (25 TEST questions, round-robin over set × language × type; `python eval/run_eval.py --generate`):

| Slice | n | Correctness | Faithfulness | Citation precision | Grounding honesty | Language match |
|---|---|---|---|---|---|---|
| all | 25 | 1.000 | 0.938 | 0.957 | 1.000 | 1.000 |
| main | 14 | 1.000 | 0.893 | 0.962 | 1.000 | – |
| realistic | 11 | 1.000 | 1.000 | 0.950 | 1.000 | 1.000 |

Correctness = normalized `must_include` coverage. Faithfulness = share of grounded sentences the local checker labels
*supported*. Grounding honesty = on unanswerable questions, no cited sentence plus a labeled general answer. The
second pass was attempted on 2 of 25 questions and used on 1 (r06, from wrong to correct). There were 0 quota fallbacks.

## Evaluation notes

- **Eval freeze.** From Part 3 on, nothing is tuned on TEST. Every weight, threshold, pool size and k was chosen on
  the DEV split (`eval/tune.py` → `app/tuned_params.json`, with the dev scores saved next to them).
- **Pin-rule fix prompted by test traces (disclosure).** In Part 2 the exact-match pin rule was refined (only rare
  ID-like tokens count; number-unit words and document names don't) *after looking at TEST traces*. The refined rule
  was then validated on DEV before the final TEST run, but TEST is not perfectly untouched for that one rule.
- **Split re-stratification by language (disclosure).** The dev/test split was regenerated so that it is stratified
  by language group (English vs multilingual) as well as by set, type and document, so both halves contain Tamil,
  Hindi and romanized questions. It is deterministic (seed 42, `scripts/make_splits.py`).
- **Part 3 changes measured before/after on TEST (disclosure).** The second-pass retrieval and the query translation
  target failure modes listed in Part 2's known issues (realistic and native-script misses on TEST). Their constants
  (margin 2.0, Jaccard 0.6, budget floor 20) were set by reasoning, not tuned, and the before/after numbers are
  reported as is. Realistic-set answer correctness went 0.70 → 1.00 (r06 via the second pass, r35 and r37 via
  translation). Native-script retrieval (r35, r36, r37) went from MRR 0.10 / 0.50 / 0.00 to 1.00 / 1.00 / 1.00. The
  new prompt also changed every answer, so the whole 25-question generation set was re-run.
- **Faithfulness dipped on the main set (0.962 → 0.893).** All of it comes from one unanswerable question (u01): the
  model wrote "the sources do not specify…" as a grounded sentence, the checker found no support and moved it to the
  general layer. The user never saw a fake citation (honesty stays 1.0), but the metric counts it.
- **Small sets.** 55 answerable retrieval questions and 25 generation questions: treat differences of about 0.02 as
  noise.

## Known limitations

- Re-ranking costs about 0.8 s p50 on CPU (`RERANK_POOL=8` in `.env` is faster but slightly worse on dev).
- Scanned pages have no text layer, so their evidence is quoted under the page image instead of boxed.
- Romanized Tamil/Hindi ("Tanglish", "Hinglish") is not translated. It relies on the English nouns it contains and on
  the second pass.
- Figure claims are verified against the vision-extracted figure card, so a correct claim about a figure can be marked
  weak (or moved to the general layer) when the card's wording differs.
- Voice input needs Chrome or Edge, and the read-aloud voices depend on what the OS has installed (Tamil/Hindi voices are
  often missing on Windows).
- The free-tier key's daily per-model quotas are small: a busy day falls back to `gemini-3.5-flash-lite`, then to the
  local extractive answer.

More on the design decisions and trade-offs: [docs/INTERVIEW_NOTES.md](docs/INTERVIEW_NOTES.md).
