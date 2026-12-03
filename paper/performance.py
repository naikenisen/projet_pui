# Computes the evaluation results from the inference results and the pharmacist labels, writes them to tables.tex and draws them on an A4 figure.

import json
import math
import re
import textwrap
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from matplotlib.colors import LinearSegmentedColormap

PAPER_DIR = Path(__file__).parent
INFERENCE_PATH = PAPER_DIR.parent / "inference_results.json"
LABELS_PATH = PAPER_DIR.parent / "label_results.json"
TABLES_PATH = PAPER_DIR / "tables.tex"
FIGURE_PATH = PAPER_DIR / "figures_en" / "figure_results.pdf"

COMPONENTS = ["Expert system", "RAG", "LLM alone"]

# Pharmacist classes and point types counted as a pharmaceutical intervention (IP)
PI_CLASSES = {"IP", "Verif av IP"}
PI_POINT_TYPES = {"intervention", "verification"}

# Each source type of a point is mapped to the component that produced it
COMPONENT_BY_SOURCE = {"alert": "Expert system", "document": "RAG", "rcp": "RAG"}

# Keywords checked in this order: the first matching category is kept
CATEGORY_KEYWORDS = [
    ("Contraindications", r"contre-indi|contre indi"),
    ("Therapeutic duplications", r"doublon|duplication|redondan|même classe"),
    ("Dosage errors", r"\bdose|posologie|réduire|augmenter|diminuer|fréquence|durée"),
    ("Missing or inappropriate treatment", r"arrêt|ajout|introdu|nécessité|poursuite|absence|indication|réévaluer"),
    ("Drug--drug interactions", r"association|interaction|associé"),
]
CATEGORIES = ["Dosage errors", "Drug--drug interactions", "Contraindications", "Therapeutic duplications",
              "Missing or inappropriate treatment", "Guideline-based recommendations"]

# Component combinations of the complementarity table, in table order
DETECTION_PATTERNS = [
    ("Expert system only", {"Expert system"}),
    ("RAG only", {"RAG"}),
    ("LLM alone only", {"LLM alone"}),
    ("Expert system + RAG", {"Expert system", "RAG"}),
    ("Expert system + LLM alone", {"Expert system", "LLM alone"}),
    ("RAG + LLM alone", {"RAG", "LLM alone"}),
    ("All three components", set(COMPONENTS)),
    ("Not detected by any component", set()),
]

# Decision of the system for a prescription, from the most to the least severe
DECISIONS = [
    ("PHARMACEUTICAL INTERVENTION PROPOSED", "Intervention"),
    ("VERIFICATION PROPOSED", "Verification before PI"),
    ("MESSAGE PROPOSED", "Message to the physician"),
    ("MONITORING PROPOSED", "Monitoring"),
    ("PATIENT VALIDATED", "Validated"),
]

# Pastel colours, checked for colour-blind separation; every mark also carries its value as text
SOURCE_COLOURS = {"Expert system": "#A585C9", "RAG": "#6FC1B0", "LLM alone": "#F2A65E"}
ACCURATE_COLOUR, RELEVANT_COLOUR = "#7FA9D8", "#E8B86B"
# Warm for a proposed PI, cool for a validated prescription
DECISION_COLOURS = ["#D98C8C", "#EDB9A8", "#B9D2EC", "#8DB3DD", "#5E8FC8"]
PASTEL_BLUES = LinearSegmentedColormap.from_list("pastel_blues", ["#F3F7FC", "#7FA9D8"])
INK, SECONDARY_INK, NEUTRAL = "#1F2430", "#5C6573", "#E6E9EE"

# Nature figure style: Arial-like sans serif, 5-7 pt text, thin axes, editable text in the PDF
plt.rcParams.update({
    "font.family": "sans-serif",
    "font.sans-serif": ["Arial", "Helvetica", "Liberation Sans", "Arimo", "DejaVu Sans"],
    "font.size": 6,
    "axes.titlesize": 7,
    "axes.labelsize": 6,
    "axes.linewidth": 0.5,
    "axes.edgecolor": SECONDARY_INK,
    "axes.labelcolor": INK,
    "axes.spines.top": False,
    "axes.spines.right": False,
    "xtick.major.width": 0.5,
    "ytick.major.width": 0.5,
    "xtick.major.size": 2,
    "ytick.major.size": 2,
    "xtick.color": SECONDARY_INK,
    "ytick.color": SECONDARY_INK,
    "text.color": INK,
    "legend.frameon": False,
    "pdf.fonttype": 42,
})
MM = 1 / 25.4


def get_components(point: dict) -> set[str]:
    components = {COMPONENT_BY_SOURCE[source["type"]] for source in point["sources"]}
    return components or {"LLM alone"}


def get_category(point: dict) -> str:
    text = point["text"].lower()
    for category, pattern in CATEGORY_KEYWORDS:
        if re.search(pattern, text):
            return category
    return "Guideline-based recommendations"


# An alert is a point that is not a simple validation of the prescription
def load_alerts(inference: dict, labels: dict) -> list[dict]:
    alerts = []
    for patient_id, result in inference.items():
        for index, point in enumerate(result["points"]):
            if point["type"] == "validation":
                continue
            label = labels[patient_id]["points"][str(index)]
            alerts.append({
                "patient_id": patient_id,
                "components": get_components(point),
                "category": get_category(point),
                "is_pi": point["type"] in PI_POINT_TYPES,
                "correct": label["technically_correct"] == "Oui",
                "relevant": label["clinically_relevant"] == "Oui",
            })
    return alerts


# A patient needs a PI when at least one point is classified IP or Verif av IP.
# Patients whose points are not classified yet keep the old patient-level answer ("ip": "IP").
def needs_pi(patient_labels: dict) -> bool:
    classes = [point.get("class") for point in patient_labels.get("points", {}).values() if point.get("class")]
    if classes:
        return any(point_class in PI_CLASSES for point_class in classes)
    return patient_labels.get("ip") in PI_CLASSES


def percent(numerator: int, denominator: int) -> str:
    return f"{100 * numerator / denominator:.1f}" if denominator else "0.0"


def count_cell(alerts: list[dict], key: str) -> str:
    count = sum(alert[key] for alert in alerts)
    return f"{count} ({percent(count, len(alerts))}\\%)"


def confusion_counts(labels: dict, flagged_patients: set[str]) -> tuple[int, int, int, int]:
    tp = sum(1 for p in labels if needs_pi(labels[p]) and p in flagged_patients)
    fn = sum(1 for p in labels if needs_pi(labels[p]) and p not in flagged_patients)
    fp = sum(1 for p in labels if not needs_pi(labels[p]) and p in flagged_patients)
    tn = len(labels) - tp - fn - fp
    return tp, fn, fp, tn


# {pattern name: number of prescriptions requiring a PI detected by exactly these components}
def detection_counts(labels: dict, alerts: list[dict]) -> dict[str, int]:
    components_by_patient = {p: set() for p in labels if needs_pi(labels[p])}
    for alert in alerts:
        if alert["patient_id"] in components_by_patient:
            components_by_patient[alert["patient_id"]] |= alert["components"]
    return {name: sum(1 for found in components_by_patient.values() if found == components)
            for name, components in DETECTION_PATTERNS}


def build_confusion_table(labels: dict, flagged_patients: set[str]) -> str:
    total = len(labels)
    tp, fn, fp, tn = confusion_counts(labels, flagged_patients)
    return rf"""\begin{{table}}[ht]
\centering
\caption{{Confusion matrix and prescription-level performance metrics}}
\label{{tab:confusion_matrix}}
\begin{{tabular}}{{lrr}}
& \multicolumn{{2}}{{c}}{{\textbf{{System output}}}} \\
\cmidrule(lr){{2-3}}
\textbf{{Reference assessment}} & \textbf{{At least one alert}} & \textbf{{No alert}} \\
\midrule
PI required & TP = {tp} ({percent(tp, total)}\%) & FN = {fn} ({percent(fn, total)}\%) \\
PI not required & FP = {fp} ({percent(fp, total)}\%) & TN = {tn} ({percent(tn, total)}\%) \\
\midrule
\multicolumn{{3}}{{l}}{{\textbf{{Performance metrics}}}} \\
Sensitivity & \multicolumn{{2}}{{r}}{{{percent(tp, tp + fn)}\%}} \\
Specificity & \multicolumn{{2}}{{r}}{{{percent(tn, tn + fp)}\%}} \\
Positive predictive value (PPV) & \multicolumn{{2}}{{r}}{{{percent(tp, tp + fp)}\%}} \\
Negative predictive value (NPV) & \multicolumn{{2}}{{r}}{{{percent(tn, tn + fn)}\%}} \\
\midrule
Total prescriptions evaluated & \multicolumn{{2}}{{r}}{{{total}}} \\
\bottomrule
\end{{tabular}}
\end{{table}}
"""


# A point citing several components is counted in each of their rows, but only once in the subtotals
def build_alert_table(alerts: list[dict]) -> str:
    rows = []
    for category in CATEGORIES:
        category_alerts = [alert for alert in alerts if alert["category"] == category]
        rows.append(rf"\multirow{{3}}{{*}}{{{category}}}")
        for component in COMPONENTS:
            component_alerts = [alert for alert in category_alerts if component in alert["components"]]
            rows.append(rf"& {component} & {len(component_alerts)} & {count_cell(component_alerts, 'correct')} & {count_cell(component_alerts, 'relevant')} \\")
        rows.append(rf"& \textbf{{Subtotal}} & \textbf{{{len(category_alerts)}}} & \textbf{{{count_cell(category_alerts, 'correct')}}} & \textbf{{{count_cell(category_alerts, 'relevant')}}} \\")
        rows.append(r"\midrule")
    rows.append(rf"\textbf{{Grand total}} & & \textbf{{{len(alerts)}}} & \textbf{{{count_cell(alerts, 'correct')}}} & \textbf{{{count_cell(alerts, 'relevant')}}} \\")
    body = "\n".join(rows)
    return rf"""\begin{{table}}[ht]
\centering
\caption{{Evaluation and distribution of generated alerts according to their category and source}}
\label{{tab:alert_evaluation}}
\begin{{tabular}}{{llrrr}}
\toprule
\textbf{{Alert category}} & \textbf{{Source}} & \textbf{{Total alerts}} & \textbf{{Technically accurate}} & \textbf{{Clinically relevant}} \\
\midrule
{body}
\bottomrule
\end{{tabular}}
\end{{table}}
"""


def build_complementarity_table(labels: dict, alerts: list[dict]) -> str:
    counts = detection_counts(labels, alerts)
    total = sum(counts.values())
    lines = {name: f"{count} & {percent(count, total)}" for name, count in counts.items()}
    return rf"""\begin{{table}}[ht]
\centering
\caption{{Complementarity of system components in detecting prescriptions requiring pharmaceutical intervention}}
\label{{tab:component_complementarity}}
\begin{{tabular}}{{lrr}}
\toprule
\textbf{{Detection pattern}} & \textbf{{Number (n)}} & \textbf{{Percentage (\%)}} \\
\midrule
\multicolumn{{3}}{{l}}{{\textbf{{Single-component detection}}}} \\
\quad Expert system only & {lines["Expert system only"]} \\
\quad RAG only & {lines["RAG only"]} \\
\quad LLM alone only & {lines["LLM alone only"]} \\
\midrule
\multicolumn{{3}}{{l}}{{\textbf{{Multiple-component detection}}}} \\
\quad Expert system + RAG & {lines["Expert system + RAG"]} \\
\quad Expert system + LLM alone & {lines["Expert system + LLM alone"]} \\
\quad RAG + LLM alone & {lines["RAG + LLM alone"]} \\
\quad All three components & {lines["All three components"]} \\
\midrule
\textbf{{Not detected by any component}} & {lines["Not detected by any component"]} \\
\midrule
\textbf{{Total prescriptions requiring a PI}} & \textbf{{{total}}} & \textbf{{100.0}} \\
\bottomrule
\end{{tabular}}
\end{{table}}
"""


# 95% confidence interval of a proportion (Wilson score), as fractions
def wilson_interval(successes: int, total: int) -> tuple[float, float]:
    if total == 0:
        return 0.0, 0.0
    z = 1.96
    proportion = successes / total
    centre = (proportion + z ** 2 / (2 * total)) / (1 + z ** 2 / total)
    margin = z * math.sqrt(proportion * (1 - proportion) / total + z ** 2 / (4 * total ** 2)) / (1 + z ** 2 / total)
    return centre - margin, centre + margin


def plot_confusion_matrix(ax, tp: int, fn: int, fp: int, tn: int) -> None:
    matrix = np.array([[tp, fn], [fp, tn]])
    names = [["TP", "FN"], ["FP", "TN"]]
    ax.imshow(matrix, cmap=PASTEL_BLUES, vmin=0, vmax=matrix.max())
    for (row, column), count in np.ndenumerate(matrix):
        ax.text(column, row, f"{names[row][column]}\n{count}\n{percent(count, matrix.sum())}%",
                ha="center", va="center", fontsize=6.5, linespacing=1.3)
    # White gaps between the cells
    ax.axhline(0.5, color="white", linewidth=2)
    ax.axvline(0.5, color="white", linewidth=2)
    ax.set_xticks([0, 1], ["PI proposed", "No PI proposed"])
    ax.set_yticks([0, 1], ["PI required", "PI not\nrequired"])
    ax.set_xlabel("System output")
    ax.set_ylabel("Pharmacist reference")
    ax.tick_params(length=0)
    for spine in ax.spines.values():
        spine.set_visible(False)
    ax.set_title("Prescription-level confusion matrix", loc="left")


def plot_metrics(ax, tp: int, fn: int, fp: int, tn: int) -> None:
    metrics = [("Sensitivity", tp, tp + fn), ("Specificity", tn, tn + fp),
               ("PPV", tp, tp + fp), ("NPV", tn, tn + fn)]
    for row, (name, successes, total) in enumerate(metrics):
        low, high = wilson_interval(successes, total)
        value = successes / total if total else 0
        ax.hlines(row, low * 100, high * 100, color=SECONDARY_INK, linewidth=1)
        ax.plot(value * 100, row, "o", markersize=6, color=ACCURATE_COLOUR, markeredgecolor="white", markeredgewidth=0.8)
        ax.text(102, row, f"{value * 100:.1f}%  ({successes}/{total})", va="center", fontsize=6)
    ax.set_yticks(range(len(metrics)), [name for name, _, _ in metrics])
    ax.set_ylim(len(metrics) - 0.5, -0.5)
    ax.set_xlim(0, 140)
    ax.set_xticks([0, 20, 40, 60, 80, 100])
    ax.spines["bottom"].set_bounds(0, 100)
    ax.set_xlabel("Value (%) with 95% CI (Wilson)")
    ax.tick_params(axis="y", length=0)
    ax.spines["left"].set_visible(False)
    ax.set_title("Prescription-level performance", loc="left")


def plot_decisions(ax, inference: dict) -> None:
    decisions = [result.get("decision") for result in inference.values()]
    shown = [(name, colour, decisions.count(code)) for (code, name), colour in zip(DECISIONS, DECISION_COLOURS)
             if decisions.count(code)]
    counts = [count for _, _, count in shown]
    ax.pie(counts, colors=[colour for _, colour, _ in shown], startangle=90, counterclock=False,
           wedgeprops={"width": 0.36, "edgecolor": "white", "linewidth": 1.5})
    ax.text(0, 0, f"{len(decisions)}\nprescriptions", ha="center", va="center", fontsize=7, linespacing=1.3)
    ax.legend([plt.Rectangle((0, 0), 1, 1, color=colour) for _, colour, _ in shown],
              [f"{name}  {count} ({percent(count, len(decisions))}%)" for name, _, count in shown],
              loc="upper center", bbox_to_anchor=(0.5, 0.0), ncol=2, handlelength=1, handleheight=1, fontsize=6)
    ax.set_title("System decision per prescription", loc="left")


def plot_quality_by_source(ax, alerts: list[dict]) -> None:
    groups = COMPONENTS + ["All alerts"]
    width = 0.36
    for index, group in enumerate(groups):
        group_alerts = alerts if group == "All alerts" else [a for a in alerts if group in a["components"]]
        for offset, key, colour in ((-width / 2, "correct", ACCURATE_COLOUR), (width / 2, "relevant", RELEVANT_COLOUR)):
            value = 100 * sum(a[key] for a in group_alerts) / len(group_alerts) if group_alerts else 0
            ax.bar(index + offset, value, width=width - 0.04, color=colour)
            ax.text(index + offset, value + 1.5, f"{value:.0f}", ha="center", va="bottom", fontsize=5.5)
    ax.set_xticks(range(len(groups)), [
        f"{group}\n(n = {len(alerts) if group == 'All alerts' else sum(group in a['components'] for a in alerts)})"
        for group in groups
    ])
    ax.tick_params(axis="x", length=0)
    ax.set_ylim(0, 110)
    ax.set_yticks([0, 25, 50, 75, 100])
    ax.set_ylabel("Alerts (%)")
    ax.legend([plt.Rectangle((0, 0), 1, 1, color=c) for c in (ACCURATE_COLOUR, RELEVANT_COLOUR)],
              ["Technically accurate", "Clinically relevant"], loc="upper center", ncol=2,
              bbox_to_anchor=(0.5, -0.2), handlelength=1, handleheight=1)
    ax.set_title("Alert quality by source", loc="left")


def plot_alerts_by_category(ax, alerts: list[dict]) -> None:
    height = 0.26
    for row, category in enumerate(CATEGORIES):
        for position, component in enumerate(COMPONENTS):
            count = sum(1 for a in alerts if a["category"] == category and component in a["components"])
            y = row + (position - 1) * height
            ax.barh(y, count, height=height - 0.03, color=SOURCE_COLOURS[component])
            if count:
                ax.text(count + 0.8, y, str(count), va="center", fontsize=5.5)
    ax.set_yticks(range(len(CATEGORIES)), [textwrap.fill(c.replace("--", "–"), 20) for c in CATEGORIES])
    ax.set_ylim(len(CATEGORIES) - 0.5, -0.5)
    ax.set_xlabel("Number of alerts")
    ax.tick_params(axis="y", length=0)
    ax.spines["left"].set_visible(False)
    ax.legend([plt.Rectangle((0, 0), 1, 1, color=SOURCE_COLOURS[c]) for c in COMPONENTS], COMPONENTS,
              loc="lower right", handlelength=1, handleheight=1)
    ax.set_title("Alerts by category and source", loc="left")


# Category x source matrix of both criteria; "All" is the category subtotal, each alert counted once
def plot_quality_by_category(ax, alerts: list[dict]) -> None:
    groups = COMPONENTS + ["All"]
    criteria = [("correct", "Technically accurate"), ("relevant", "Clinically relevant")]
    columns = [(key, group) for key, _ in criteria for group in groups]
    values = np.full((len(CATEGORIES), len(columns)), np.nan)
    for row, category in enumerate(CATEGORIES):
        for column, (key, group) in enumerate(columns):
            cell_alerts = [a for a in alerts
                           if a["category"] == category and (group == "All" or group in a["components"])]
            if not cell_alerts:
                ax.text(column, row, "–", ha="center", va="center", fontsize=5, color=SECONDARY_INK)
                continue
            count = sum(a[key] for a in cell_alerts)
            values[row, column] = 100 * count / len(cell_alerts)
            ax.text(column, row, f"{values[row, column]:.0f}%\n{count}/{len(cell_alerts)}", ha="center",
                    va="center", fontsize=5, linespacing=1.15, fontweight="bold" if group == "All" else "normal")
    colour_map = PASTEL_BLUES.copy()
    colour_map.set_bad(NEUTRAL)
    ax.imshow(np.ma.masked_invalid(values), cmap=colour_map, vmin=0, vmax=100, aspect="auto")
    for line in np.arange(0.5, len(CATEGORIES) - 0.5):
        ax.axhline(line, color="white", linewidth=1.5)
    for line in np.arange(0.5, len(columns) - 0.5):
        ax.axvline(line, color="white", linewidth=4 if line == len(groups) - 0.5 else 1.5)
    for index, (_, name) in enumerate(criteria):
        ax.text(index * len(groups) + (len(groups) - 1) / 2, -0.7, name, ha="center", va="bottom", fontsize=6)
    ax.set_xticks(range(len(columns)), ["Expert\nsystem", "RAG", "LLM\nalone", "All"] * len(criteria), fontsize=5)
    ax.set_yticks(range(len(CATEGORIES)), [textwrap.fill(c.replace("--", "–"), 20) for c in CATEGORIES])
    ax.tick_params(length=0)
    for spine in ax.spines.values():
        spine.set_visible(False)
    ax.set_title("Alert quality by category and source", loc="left", pad=14)


# UpSet plot: bars of the component combinations above a matrix of the components involved
def plot_complementarity(bar_ax, matrix_ax, counts: dict[str, int]) -> None:
    total = sum(counts.values())
    patterns = DETECTION_PATTERNS
    positions = range(len(patterns))
    for position, (name, _) in zip(positions, patterns):
        colour = NEUTRAL if name.startswith("Not detected") else "#8E9CB3"
        bar_ax.bar(position, counts[name], width=0.6, color=colour)
        bar_ax.text(position, counts[name] + 0.3, f"{counts[name]}\n({percent(counts[name], total)}%)"
                    if not name.startswith("Not detected") else f"Not detected\n{counts[name]}",
                    ha="center", va="bottom", fontsize=5.5, linespacing=1.2)
    bar_ax.set_xticks([])
    bar_ax.set_xlim(-0.5, len(patterns) - 0.5)
    bar_ax.set_ylim(0, max(counts.values(), default=0) * 1.35 + 1)
    bar_ax.set_ylabel("Prescriptions\nrequiring a PI")
    bar_ax.spines["bottom"].set_visible(False)
    bar_ax.set_title(f"Components detecting the prescriptions requiring a PI (n = {total})", loc="left")

    for row, component in enumerate(COMPONENTS):
        matrix_ax.scatter(positions, [row] * len(patterns), s=22, color=NEUTRAL, zorder=1)
        for position, (_, components) in zip(positions, patterns):
            if component in components:
                matrix_ax.scatter(position, row, s=26, color=SOURCE_COLOURS[component],
                                  edgecolor=INK, linewidth=0.4, zorder=3)
    for position, (_, components) in zip(positions, patterns):
        rows = [row for row, component in enumerate(COMPONENTS) if component in components]
        if len(rows) > 1:
            matrix_ax.plot([position, position], [min(rows), max(rows)], color=INK, linewidth=0.8, zorder=2)
    matrix_ax.set_yticks(range(len(COMPONENTS)), COMPONENTS)
    matrix_ax.set_ylim(len(COMPONENTS) - 0.5, -0.5)
    matrix_ax.set_xlim(-0.5, len(patterns) - 0.5)
    matrix_ax.set_xticks([])
    matrix_ax.tick_params(length=0)
    for spine in matrix_ax.spines.values():
        spine.set_visible(False)


# A4 page, figure 183 mm wide (Nature double column), lowercase bold panel letters
def draw_figure(inference: dict, labels: dict, alerts: list[dict], flagged_patients: set[str]) -> None:
    counts = confusion_counts(labels, flagged_patients)
    figure = plt.figure(figsize=(210 * MM, 297 * MM))
    margin = (210 - 183) / 2 / 210
    grid = figure.add_gridspec(4, 2, left=margin + 0.11, right=1 - margin, top=0.95, bottom=0.05,
                               height_ratios=[1, 1.15, 1.25, 1.1], hspace=0.6, wspace=0.45)
    upset_grid = grid[3, :].subgridspec(2, 1, height_ratios=[2.2, 1], hspace=0.05)

    panels = {
        "a": figure.add_subplot(grid[0, 0]),
        "b": figure.add_subplot(grid[0, 1]),
        "c": figure.add_subplot(grid[1, 0]),
        "d": figure.add_subplot(grid[1, 1]),
        "e": figure.add_subplot(grid[2, 0]),
        "f": figure.add_subplot(grid[2, 1]),
        "g": figure.add_subplot(upset_grid[0]),
    }
    upset_matrix = figure.add_subplot(upset_grid[1])

    plot_confusion_matrix(panels["a"], *counts)
    plot_metrics(panels["b"], *counts)
    plot_decisions(panels["c"], inference)
    plot_quality_by_source(panels["d"], alerts)
    plot_alerts_by_category(panels["e"], alerts)
    plot_quality_by_category(panels["f"], alerts)
    plot_complementarity(panels["g"], upset_matrix, detection_counts(labels, alerts))

    for letter, ax in panels.items():
        box = ax.get_position()
        figure.text(box.x0 - 0.1 if letter in "aceg" else box.x0 - 0.06, box.y1 + 0.012, letter,
                    fontsize=8, fontweight="bold", va="bottom")
    FIGURE_PATH.parent.mkdir(exist_ok=True)
    figure.savefig(FIGURE_PATH)
    plt.close(figure)


if __name__ == "__main__":
    inference = json.loads(INFERENCE_PATH.read_text())
    labels = json.loads(LABELS_PATH.read_text())
    alerts = load_alerts(inference, labels)
    # The system proposes a PI when the patient has an intervention or a verification point
    flagged_patients = {alert["patient_id"] for alert in alerts if alert["is_pi"]}

    tables = [
        build_confusion_table(labels, flagged_patients),
        build_alert_table(alerts),
        build_complementarity_table(labels, alerts),
    ]
    TABLES_PATH.write_text("\\subsection{Performance results}\n\n\n" + "\n\n".join(tables))
    print(f"Tables written to {TABLES_PATH}")
    draw_figure(inference, labels, alerts, flagged_patients)
    print(f"Figure written to {FIGURE_PATH}")
