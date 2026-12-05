"""Build the synthetic citewise dataset.

- Renders figures (matplotlib) whose facts appear ONLY in the image -> data/docs/figures/
- Builds a real PDF per markdown source (PyMuPDF Story: text + embedded figures + captions)
- Builds a scanned-style PDF (image-only pages, no text layer) from kestrel_scan.md
- Writes data/docs/figures/manifest.json listing every figure and the facts it contains

Run:  python scripts/build_dataset.py
"""
from __future__ import annotations

import html
import json
import re
from pathlib import Path

import pymupdf as fitz  # PyMuPDF
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
from matplotlib.patches import FancyArrowPatch, FancyBboxPatch  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "data" / "docs"
MD_DIR = DOCS / "md"
FIG_DIR = DOCS / "figures"

# Reference palette (dataviz skill): single-series blue, text inks, recessive grid.
BLUE = "#257de0"
TEXT = "#191919"
TEXT2 = "#666666"
GRID = "#e3e3e3"
THRESH = "#444444"

plt.rcParams.update({
    "font.family": "DejaVu Sans",
    "font.size": 10,
    "axes.edgecolor": "#bbbbbb",
    "axes.labelcolor": TEXT2,
    "xtick.color": TEXT2,
    "ytick.color": TEXT2,
    "axes.titlecolor": TEXT,
    "axes.titlesize": 12,
    "axes.titleweight": "bold",
    "axes.spines.top": False,
    "axes.spines.right": False,
})

MANIFEST: dict[str, dict] = {}


def _save(fig, fig_id: str, doc_id: str, kind: str, title: str, facts: list[str]):
    FIG_DIR.mkdir(parents=True, exist_ok=True)
    path = FIG_DIR / f"{fig_id}.png"
    fig.savefig(path, dpi=150, bbox_inches="tight", facecolor="white")
    plt.close(fig)
    MANIFEST[fig_id] = {"doc_id": doc_id, "kind": kind, "title": title, "file": f"figures/{fig_id}.png", "facts": facts}


# ---------------------------------------------------------------- chart helpers
def bar_chart(fig_id, doc_id, title, labels, values, ylabel, fmt, facts, ref_line=None, ref_label=None):
    fig, ax = plt.subplots(figsize=(7, 4))
    x = np.arange(len(labels))
    bars = ax.bar(x, values, width=0.6, color=BLUE, edgecolor="white", linewidth=2, zorder=3)
    for b, v in zip(bars, values):
        ax.text(b.get_x() + b.get_width() / 2, b.get_height(), fmt.format(v),
                ha="center", va="bottom", fontsize=10, color=TEXT, fontweight="bold")
    if ref_line is not None:
        ax.axhline(ref_line, color=THRESH, linestyle="--", linewidth=1.5, zorder=4)
        ax.text(len(labels) - 0.5, ref_line, ref_label, ha="right", va="bottom", fontsize=9, color=TEXT)
    ax.set_xticks(x, labels)
    ax.set_ylabel(ylabel)
    ax.set_title(title, loc="left")
    ax.yaxis.grid(True, color=GRID, zorder=0)
    ax.set_ylim(0, max(values + ([ref_line] if ref_line else [])) * 1.2)
    _save(fig, fig_id, doc_id, "chart", title, facts)


def line_chart(fig_id, doc_id, title, xs, ys, xlabel, ylabel, threshold, thr_label, peak_label, facts, xticks=None):
    fig, ax = plt.subplots(figsize=(7, 4))
    ax.plot(xs, ys, color=BLUE, linewidth=2, zorder=3)
    ax.scatter(xs, ys, color=BLUE, s=18, zorder=4, edgecolor="white", linewidth=1)
    ax.axhline(threshold, color=THRESH, linestyle="--", linewidth=1.5, zorder=2)
    ax.text(xs[0], threshold, " " + thr_label, va="bottom", ha="left", fontsize=9, color=TEXT)
    i = int(np.argmax(ys))
    ax.annotate(peak_label, xy=(xs[i], ys[i]), xytext=(0, 14), textcoords="offset points",
                ha="center", fontsize=9, color=TEXT, fontweight="bold")
    ax.set_xlabel(xlabel)
    ax.set_ylabel(ylabel)
    ax.set_title(title, loc="left")
    ax.yaxis.grid(True, color=GRID, zorder=0)
    ax.set_ylim(0, max(max(ys), threshold) * 1.25)
    if xticks is not None:
        ax.set_xticks(xs, xticks)
    _save(fig, fig_id, doc_id, "chart", title, facts)


def flowchart(fig_id, doc_id, title, steps, facts, side_notes=None):
    """Vertical flowchart; steps = list of box labels. side_notes = {index: text} drawn to the right."""
    n = len(steps)
    h = 1.25 * n + 0.6
    fig, ax = plt.subplots(figsize=(7, h * 0.62))
    ax.set_xlim(0, 10)
    ax.set_ylim(0, h)
    ax.axis("off")
    ax.set_title(title, loc="left")
    ys = [h - 0.9 - i * 1.25 for i in range(n)]
    for i, (label, y) in enumerate(zip(steps, ys)):
        box = FancyBboxPatch((1.0, y - 0.38), 5.6, 0.76, boxstyle="round,pad=0.04,rounding_size=0.12",
                             facecolor="#eaf2fc", edgecolor=BLUE, linewidth=1.5)
        ax.add_patch(box)
        ax.text(3.8, y, label, ha="center", va="center", fontsize=9.5, color=TEXT)
        if i < n - 1:
            ax.add_patch(FancyArrowPatch((3.8, y - 0.4), (3.8, ys[i + 1] + 0.4), arrowstyle="-|>",
                                         mutation_scale=14, color=THRESH, linewidth=1.3))
        if side_notes and i in side_notes:
            ax.text(6.9, y, side_notes[i], ha="left", va="center", fontsize=8.5, color=TEXT2, style="italic")
    _save(fig, fig_id, doc_id, "diagram", title, facts)


def decision_diagram(fig_id, doc_id, title, root, branches, facts):
    """Root box with arrows to one outcome box per branch (label on arrow)."""
    fig, ax = plt.subplots(figsize=(8, 4.6))
    ax.set_xlim(0, 12)
    ax.set_ylim(0, 7)
    ax.axis("off")
    ax.set_title(title, loc="left")
    ax.add_patch(FancyBboxPatch((2.5, 5.6), 7, 0.9, boxstyle="round,pad=0.04,rounding_size=0.12",
                                facecolor="#eaf2fc", edgecolor=BLUE, linewidth=1.5))
    ax.text(6, 6.05, root, ha="center", va="center", fontsize=10, color=TEXT, fontweight="bold")
    n = len(branches)
    w = 12 / n
    for i, (edge, outcome) in enumerate(branches):
        cx = w * i + w / 2
        ax.add_patch(FancyArrowPatch((6, 5.55), (cx, 3.65), arrowstyle="-|>", mutation_scale=14,
                                     color=THRESH, linewidth=1.2))
        ax.text(cx, 4.15, edge, ha="center", va="center", fontsize=9, color=TEXT, fontweight="bold",
                bbox=dict(facecolor="white", edgecolor="none", pad=1))
        ax.add_patch(FancyBboxPatch((cx - w / 2 + 0.15, 0.4), w - 0.3, 3.1, boxstyle="round,pad=0.04,rounding_size=0.12",
                                    facecolor="#f6f6f6", edgecolor="#999999", linewidth=1.2))
        ax.text(cx, 1.95, outcome, ha="center", va="center", fontsize=8.6, color=TEXT, wrap=True)
    _save(fig, fig_id, doc_id, "diagram", title, facts)


def table_image(fig_id, doc_id, title, columns, rows, facts, col_widths=None):
    fig, ax = plt.subplots(figsize=(9 if len(columns) > 4 else 7.5, 0.45 * (len(rows) + 2) + 0.8))
    ax.axis("off")
    ax.set_title(title, loc="left")
    tbl = ax.table(cellText=rows, colLabels=columns, loc="center", cellLoc="left", colLoc="left",
                   colWidths=col_widths)
    tbl.auto_set_font_size(False)
    tbl.set_fontsize(9.5)
    tbl.scale(1, 1.6)
    for (r, c), cell in tbl.get_celld().items():
        cell.set_edgecolor("#cccccc")
        if r == 0:
            if any("\n" in str(col) for col in columns):
                cell.set_height(cell.get_height() * 1.9)
                cell.get_text().set_fontsize(8.5)
            cell.set_facecolor("#eaf2fc")
            cell.set_text_props(fontweight="bold", color=TEXT)
    _save(fig, fig_id, doc_id, "table", title, facts)


# ---------------------------------------------------------------- the figures
def make_figures():
    # ---------------- Aurora-9
    bar_chart("aurora9_fig1", "aurora9", "Oxygen generation output by unit (kg O2 per day)",
              ["OGS-1", "OGS-2", "OGS-3", "OGS-4"], [4.2, 3.7, 5.1, 2.9], "kg O2 / day", "{:.1f}",
              ["OGS-1 4.2 kg/day", "OGS-2 3.7 kg/day", "OGS-3 5.1 kg/day (highest)", "OGS-4 2.9 kg/day (lowest)",
               "rated capacity 5.0 kg/day per unit"], ref_line=5.0, ref_label="Rated capacity 5.0")
    hours = list(range(0, 25, 2))
    co2 = [3.1, 3.0, 2.9, 3.4, 4.2, 4.6, 5.0, 6.1, 5.4, 4.8, 4.4, 3.8, 3.2]
    line_chart("aurora9_fig2", "aurora9", "Cabin CO2 partial pressure, typical 24-hour cycle",
               hours, co2, "Hour of day (CLT)", "CO2 partial pressure (mmHg)", 5.3, "Caution alarm 5.3 mmHg",
               "Peak 6.1 mmHg at hour 14",
               ["caution alarm threshold 5.3 mmHg", "peak 6.1 mmHg at hour 14 (1400 CLT)", "minimum 2.9 mmHg at hour 4"])
    flowchart("aurora9_fig3", "aurora9", "Airlock egress sequence (AL-1 / AL-2)",
              ["1. Confirm suit check SC-2 complete", "2. Close and latch inner hatch H-1",
               "3. Depressurize to 34 kPa and hold", "4. Leak check: hold 90 s, max loss 0.2 kPa",
               "5. Vent airlock to vacuum", "6. Open outer hatch H-2"],
              ["step order: SC-2 check, close inner hatch H-1, depressurize to 34 kPa, leak check, vent, open outer hatch H-2",
               "intermediate hold pressure 34 kPa", "leak check lasts 90 seconds", "maximum allowed loss 0.2 kPa during leak check",
               "if leak check fails: repressurize and abort"],
              side_notes={3: "Fail -> repressurize\nand abort egress"})
    table_image("aurora9_fig4", "aurora9", "Critical valve service intervals and torque settings",
                ["Valve", "Function", "Service interval", "Torque"],
                [["LS-204", "Primary coolant isolation", "180 days", "45 Nm"],
                 ["LS-311", "Coolant bypass", "90 days", "30 Nm"],
                 ["PV-17", "Cabin pressure relief", "365 days", "22 Nm"],
                 ["WV-08", "Potable water isolation", "120 days", "18 Nm"]],
                ["LS-204 serviced every 180 days, torque 45 Nm", "LS-311 serviced every 90 days, torque 30 Nm",
                 "PV-17 serviced every 365 days, torque 22 Nm", "WV-08 serviced every 120 days, torque 18 Nm"],
                col_widths=[0.15, 0.4, 0.25, 0.2])

    # ---------------- Meridian
    bar_chart("meridian_fig1", "meridian", "Personal loan APR by credit tier",
              ["Tier A", "Tier B", "Tier C", "Tier D"], [7.49, 9.99, 13.25, 17.90], "APR (%)", "{:.2f}%",
              ["Tier A 7.49% APR", "Tier B 9.99% APR", "Tier C 13.25% APR", "Tier D 17.90% APR"])
    months = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
    alerts = [182, 167, 175, 190, 204, 221, 236, 258, 214, 229, 312, 271]
    line_chart("meridian_fig2", "meridian", "Monthly fraud alerts, 2030",
               list(range(12)), alerts, "Month", "Fraud alerts", 250, "Enhanced review level: 250 alerts",
               "Nov: 312", ["enhanced review threshold 250 alerts per month",
                            "months above threshold: August (258), November (312), December (271)",
                            "peak November 2030 with 312 alerts", "lowest February with 167 alerts"],
               xticks=months)
    flowchart("meridian_fig3", "meridian", "Dispute escalation path",
              ["Stage 1: Branch Member Officer", "Stage 2: Member Services Review (Form MC-17)",
               "Stage 3: Compliance Desk", "Stage 4: Independent Ombudsperson"],
              ["Stage 1 Branch Member Officer resolves within 5 business days",
               "Stage 2 Member Services Review (Form MC-17) within 10 business days",
               "Stage 3 Compliance Desk within 15 business days",
               "Stage 4 Independent Ombudsperson within 30 calendar days"],
              side_notes={0: "Deadline: 5 business days", 1: "Deadline: 10 business days",
                          2: "Deadline: 15 business days", 3: "Deadline: 30 calendar days"})
    table_image("meridian_fig4", "meridian", "Daily debit card limits by membership tier",
                ["Tier", "ATM cash withdrawal", "Point-of-sale purchases"],
                [["Standard", "$500", "$2,500"], ["Plus", "$800", "$4,000"],
                 ["Prime Member", "$1,000", "$5,000"], ["Youth Saver", "$100", "$300"]],
                ["Standard ATM $500 / POS $2,500", "Plus ATM $800 / POS $4,000",
                 "Prime Member ATM $1,000 / POS $5,000", "Youth Saver ATM $100 / POS $300"],
                col_widths=[0.3, 0.35, 0.35])

    # ---------------- HELIX-7
    bar_chart("helix7_fig1", "helix7", "Participants enrolled by site",
              ["Site 101\nNorthgate", "Site 102\nCalder Bay", "Site 103\nRidgemont", "Site 104\nVossberg",
               "Site 105\nEllery Point"], [38, 52, 27, 44, 19], "Participants", "{:d}",
              ["Site 101 Northgate 38", "Site 102 Calder Bay 52 (highest)", "Site 103 Ridgemont 27",
               "Site 104 Vossberg 44", "Site 105 Ellery Point 19 (lowest)", "total 180 enrolled"])
    t = [0, 1, 2, 4, 8, 12]
    conc = [0.0, 21.7, 33.9, 38.4, 24.6, 13.2]
    line_chart("helix7_fig2", "helix7", "Mean HLX-7 plasma concentration, 150 mg single dose",
               t, conc, "Hours after dose", "Plasma concentration (ng/mL)", 42, "Safety exposure threshold 42 ng/mL",
               "Cmax 38.4 ng/mL at 4 h", ["safety exposure threshold 42 ng/mL", "Cmax 38.4 ng/mL at 4 hours",
                                         "12-hour concentration 13.2 ng/mL"])
    decision_diagram("helix7_fig3", "helix7", "Dose modification for treatment-related adverse events",
                     "Treatment-related AE: assess CTCAE grade",
                     [("Grade 1", "Continue\nat same dose"),
                      ("Grade 2", "Hold up to\n10 days;\nresume at\nsame dose"),
                      ("Grade 3", "Hold until\nGrade 1 or less\n(max 21 days);\nresume at\n75 mg twice daily"),
                      ("Grade 4", "Permanently\ndiscontinue")],
                     ["Grade 1: continue at same dose", "Grade 2: hold up to 10 days then resume same dose",
                      "Grade 3: hold until Grade 1 or less (max 21 days), resume at reduced dose 75 mg twice daily",
                      "Grade 4: permanently discontinue"])
    table_image("helix7_fig4", "helix7", "Schedule of assessments",
                ["Assessment", "Screening\nDay -28 to -1", "Day 1", "Week 4\n+/-3 d", "Week 12\n+/-5 d",
                 "Week 24\n+/-7 d", "Follow-up\nWk 28 +/-7 d"],
                [["Spirometry (FVC)", "X", "X", "", "X", "X", ""],
                 ["Triplicate ECG", "X", "X", "X", "X", "X", ""],
                 ["PK sampling", "", "X", "X", "", "", ""],
                 ["LQ-12 questionnaire", "", "X", "", "X", "X", ""],
                 ["6-minute walk", "", "X", "", "", "X", ""],
                 ["Adverse events", "X", "X", "X", "X", "X", "X"]],
                ["screening window Day -28 to Day -1", "Week 4 window +/-3 days", "Week 12 window +/-5 days",
                 "Week 24 window +/-7 days", "Follow-up Week 28 +/-7 days",
                 "PK sampling only at Day 1 and Week 4", "6-minute walk at Day 1 and Week 24 only"],
                col_widths=[0.25, 0.14, 0.09, 0.11, 0.12, 0.12, 0.17])


# ---------------------------------------------------------------- markdown -> PDF
IMG_RE = re.compile(r"^!\[(?P<alt>[^\]]*)\]\((?P<src>[^)]+)\)\s*$")

CSS = """
body { font-family: sans-serif; font-size: 10.5pt; line-height: 1.35; color: #191919; }
h1 { font-size: 19pt; font-weight: bold; margin-bottom: 8pt; }
h2 { font-size: 14pt; font-weight: bold; margin-top: 12pt; margin-bottom: 4pt; }
h3 { font-size: 12pt; font-weight: bold; margin-top: 8pt; margin-bottom: 3pt; }
p { margin-top: 3pt; margin-bottom: 5pt; text-align: left; }
.caption { font-size: 9.5pt; font-style: italic; color: #444444; margin-bottom: 10pt; }
"""


def md_to_html(md: str) -> str:
    out = []
    para: list[str] = []

    def flush():
        if para:
            out.append("<p>" + html.escape(" ".join(para)) + "</p>")
            para.clear()

    for line in md.splitlines():
        s = line.strip()
        if not s:
            flush()
            continue
        m = IMG_RE.match(s)
        if m:
            flush()
            name = Path(m["src"]).name
            out.append(f'<div><img src="{name}" width="440"/></div>')
            out.append(f'<p class="caption">{html.escape(m["alt"])}</p>')
            continue
        hm = re.match(r"^(#{1,3})\s+(.*)$", s)
        if hm:
            flush()
            lvl = len(hm.group(1))
            out.append(f"<h{lvl}>{html.escape(hm.group(2))}</h{lvl}>")
            continue
        para.append(s)
    flush()
    return "<body>" + "\n".join(out) + "</body>"


def build_pdf(md_path: Path, pdf_path: Path, title: str):
    html_text = md_to_html(md_path.read_text(encoding="utf-8"))
    story = fitz.Story(html=html_text, user_css=CSS, archive=fitz.Archive(str(FIG_DIR)))
    mediabox = fitz.paper_rect("letter")
    where = mediabox + (60, 60, -60, -60)
    writer = fitz.DocumentWriter(str(pdf_path))
    more = 1
    while more:
        dev = writer.begin_page(mediabox)
        more, _ = story.place(where)
        story.draw(dev)
        writer.end_page()
    writer.close()
    doc = fitz.open(pdf_path)
    doc.set_metadata({"title": title, "author": "citewise synthetic dataset", "subject": "fictional"})
    doc.saveIncr()
    n = doc.page_count
    doc.close()
    return n


def build_scanned_pdf(md_path: Path, pdf_path: Path, seed: int = 7):
    """Typeset the bulletin, rasterize each page, add scan noise + slight gray, keep only images."""
    tmp = pdf_path.with_suffix(".tmp.pdf")
    build_pdf(md_path, tmp, "Kestrel Logistics Depot Safety Bulletin KSB-08")
    src = fitz.open(tmp)
    out = fitz.open()
    rng = np.random.default_rng(seed)
    for page in src:
        pix = page.get_pixmap(dpi=130, colorspace=fitz.csGRAY)
        arr = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width).astype(np.int16)
        arr = (arr * 0.93 + 8).astype(np.int16)  # paper tint
        arr += rng.normal(0, 9, arr.shape).astype(np.int16)  # sensor noise
        # a few speckles
        ys, xs = rng.integers(0, pix.height, 400), rng.integers(0, pix.width, 400)
        arr[ys, xs] = rng.integers(60, 160, 400)
        arr = np.clip(arr, 0, 255).astype(np.uint8)
        noisy = fitz.Pixmap(fitz.csGRAY, pix.width, pix.height, arr.tobytes(), False)
        newp = out.new_page(width=page.rect.width, height=page.rect.height)
        newp.insert_image(newp.rect, stream=noisy.tobytes("png"))
    out.set_metadata({"title": "Kestrel Logistics Depot Safety Bulletin KSB-08 (scanned)"})
    out.save(pdf_path, deflate=True)
    out.close()
    src.close()
    tmp.unlink()


def main():
    DOCS.mkdir(parents=True, exist_ok=True)
    print("Rendering figures...")
    make_figures()
    (FIG_DIR / "manifest.json").write_text(json.dumps(MANIFEST, indent=2), encoding="utf-8")
    print(f"  {len(MANIFEST)} figures -> {FIG_DIR}")

    titles = {"aurora9": "Aurora-9 Lunar Habitat Operations Manual",
              "meridian": "Meridian Credit Union Member Policy Handbook",
              "helix7": "HELIX-7 Phase II Clinical Trial Protocol"}
    for doc_id, title in titles.items():
        md = MD_DIR / f"{doc_id}.md"
        words = len(re.findall(r"\b\w[\w'-]*\b", md.read_text(encoding="utf-8")))
        n = build_pdf(md, DOCS / f"{doc_id}.pdf", title)
        print(f"  {doc_id}.pdf: {n} pages, {words} words")
    build_scanned_pdf(MD_DIR / "kestrel_scan.md", DOCS / "kestrel_scan.pdf")
    d = fitz.open(DOCS / "kestrel_scan.pdf")
    chars = sum(len(p.get_text().strip()) for p in d)
    print(f"  kestrel_scan.pdf: {d.page_count} pages, text-layer chars = {chars} (should be 0)")
    d.close()


if __name__ == "__main__":
    main()
