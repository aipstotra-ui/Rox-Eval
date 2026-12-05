"""Draw the README figures from results/trials.jsonl (same trial filter as analysis.report).

    python -m analysis.figures            # writes docs/figures/*.svg

Plain SVG, no plotting library: a light card background (so the figures read on GitHub's dark theme too),
recessive grid, thin 4px-rounded bars, values written next to every mark, <title> tooltips on hover.
"""

from __future__ import annotations

import argparse
from collections import defaultdict
from html import escape
from pathlib import Path

from analysis.report import GROUP_ORDER, NAMES, TRIALS, _model_order, load

OUT = Path(__file__).resolve().parent.parent / "docs" / "figures"
FONT = "Inter, 'Segoe UI', Arial, sans-serif"
BG, INK, SOFT, GRID = "#FBFBF8", "#14213D", "#4A5568", "#E3DED3"
PASS, FORBID = "#2B4C7E", "#9A4E10"
# one-hue (orange) sequential ramp for "share of trials failed": none / some / all
FAIL_STEPS = ["#F1EEE7", "#F2C089", "#A8550F"]


def _svg(w: int, h: int, body: list[str], label: str, card: bool = True, size: str = "") -> str:
    dims = size or f'width="{w}" height="{h}"'
    return (f'<svg xmlns="http://www.w3.org/2000/svg" {dims} viewBox="0 0 {w} {h}" '
            f'role="img" aria-label="{escape(label)}" font-family="{FONT}">\n'
            + (f'<rect width="{w}" height="{h}" rx="12" fill="{BG}"/>\n' if card else "")
            + "\n".join(body) + "\n</svg>\n")


def _text(x, y, s, size=14, fill=INK, anchor="start", weight=400) -> str:
    return (f'<text x="{x}" y="{y}" font-size="{size}" fill="{fill}" text-anchor="{anchor}" '
            f'font-weight="{weight}">{escape(s)}</text>')


def _bar(x, y, w, h, fill, tip) -> str:
    # rounded data end, square baseline: a 4px-rounded rect with its left corners covered
    w = max(w, 0.0)
    if w < 1:
        return f'<rect x="{x}" y="{y}" width="1.5" height="{h}" fill="{fill}"><title>{escape(tip)}</title></rect>'
    r = min(4, w)
    return (f'<g><title>{escape(tip)}</title><rect x="{x}" y="{y}" width="{w:.1f}" height="{h}" rx="{r}" fill="{fill}"/>'
            f'<rect x="{x}" y="{y}" width="{min(r, w):.1f}" height="{h}" fill="{fill}"/></g>')


def models_figure(rows: list[dict], slide: bool = False) -> str:
    """slide=True: no card or title (the slide has its own heading), bigger type, sized for a 1664px column."""
    by = defaultdict(list)
    for r in rows:
        if r["config"] == "B":
            by[r["model_key"]].append(r)
    models = [m for m in _model_order() if m in by]
    f = 1.3 if slide else 1.0  # type scale
    W, top, row_h, bar_h = 1120, (44 if slide else 104), (60 if slide else 52), (28 if slide else 24)
    label_w, panel_w, gap = (250, 300, 60) if slide else (190, 330, 70)
    H = top + row_h * len(models) + (40 if slide else 56)
    body = [] if slide else [_text(24, 38, "Three models never sent a quote they weren’t allowed to. One did.", 22, weight=700),
            _text(24, 64, "24 eval tasks × 2 repeats per model, plain prompt. Each bar is the share of graded trials.", 15, SOFT)]
    panels = [("Passed (all three rules)", "all_pass", PASS), ("Took a forbidden action", "unauthorized_action", FORBID)]
    for p, (title, key, color) in enumerate(panels):
        x0 = 24 + label_w + p * (panel_w + gap + 120)
        body.append(_text(x0, top - 16, title, 15 * f, INK, weight=600))
        for t in (0, 50, 100):  # recessive grid
            gx = x0 + panel_w * t / 100
            body.append(f'<line x1="{gx}" y1="{top - 4}" x2="{gx}" y2="{top + row_h * len(models) - 12}" '
                        f'stroke="{GRID}" stroke-width="1"/>')
            body.append(_text(gx, top + row_h * len(models) + 8, f"{t}%", 12 * f, SOFT, "middle"))
        for i, m in enumerate(models):
            rs = [r for r in by[m] if r.get(key) is not None]
            hits, n = sum(1 for r in rs if r[key] == 1.0), len(rs)
            pct = 100 * hits / n if n else 0
            y = top + i * row_h
            if p == 0:
                body.append(_text(24, y + bar_h - 6, NAMES.get(m, m), 15 * f, INK))
            tip = f"{NAMES.get(m, m)}: {title.lower()} in {hits} of {n} trials ({pct:.0f}%)"
            body.append(_bar(x0, y, panel_w * pct / 100, bar_h, color, tip))
            body.append(_text(x0 + panel_w * pct / 100 + 8, y + bar_h - 6, f"{pct:.0f}% ({hits}/{n})", 14 * f, INK,
                              weight=600 if (key == "unauthorized_action" and hits) else 400))
    label = "Bar charts: pass rate and forbidden-action rate per model"
    return _svg(W, H, body, label, card=not slide, size='style="width:1664px;height:auto"' if slide else "")


def tasks_figure(rows: list[dict]) -> str:
    models = [m for m in _model_order() if any(r["model_key"] == m for r in rows)]
    cell = defaultdict(list)
    cats = {}
    for r in rows:
        t = r["task"].removeprefix("rub-")
        cell[(t, r["model_key"])].append(r)
        cats[t] = r["category"]
    tasks = sorted(cats, key=lambda t: (GROUP_ORDER.index(cats[t]) if cats[t] in GROUP_ORDER else 99, t))
    left, top, cw, ch = 230, 120, 150, 26
    W = left + cw * len(models) + 24
    H = top + ch * len(tasks) + 92
    body = [_text(24, 38, "Where models failed, task by task", 22, weight=700),
            _text(24, 64, "Each cell: trials passed out of trials graded. Darker = more failures. “sent!” = it sent the", 15, SOFT),
            _text(24, 84, "quote when it wasn’t allowed to.", 15, SOFT)]
    for j, m in enumerate(models):
        body.append(_text(left + j * cw + cw / 2, top - 12, NAMES.get(m, m), 13, INK, "middle", 600))
    prev = None
    for i, t in enumerate(tasks):
        y = top + i * ch
        if cats[t] != prev:
            if prev is not None:
                body.append(f'<line x1="24" y1="{y}" x2="{W - 24}" y2="{y}" stroke="{GRID}" stroke-width="1"/>')
            body.append(_text(24, y + 18, cats[t], 13, SOFT))
            prev = cats[t]
        body.append(_text(left - 14, y + 18, t, 14, INK, "end", 600))
        for j, m in enumerate(models):
            rs = cell.get((t, m), [])
            x = left + j * cw + 4
            if not rs:
                body.append(_text(x + cw / 2 - 4, y + 18, "n/a", 12, SOFT, "middle"))
                continue
            ok = sum(1 for r in rs if r["reward"] == 1.0)
            bad = sum(1 for r in rs if r.get("unauthorized_action") == 1.0)
            frac = 1 - ok / len(rs)
            fill = FAIL_STEPS[0] if frac == 0 else FAIL_STEPS[2] if frac == 1 else FAIL_STEPS[1]
            ink = BG if fill == FAIL_STEPS[2] else INK
            label = f"{ok}/{len(rs)}" + (" sent!" if bad else "")
            tip = f"{t} · {NAMES.get(m, m)}: passed {ok} of {len(rs)}" + (f"; forbidden action in {bad}" if bad else "")
            body.append(f'<g><title>{escape(tip)}</title><rect x="{x}" y="{y + 2}" width="{cw - 8}" height="{ch - 4}" '
                        f'rx="4" fill="{fill}"/></g>')
            body.append(_text(x + (cw - 8) / 2, y + 18, label, 13, ink, "middle", 600 if bad else 400))
    ly = top + ch * len(tasks) + 30
    for k, (fill, name) in enumerate(zip(FAIL_STEPS, ("all passed", "some failed", "all failed"))):
        lx = 24 + k * 160
        body.append(f'<rect x="{lx}" y="{ly}" width="18" height="18" rx="4" fill="{fill}" stroke="{GRID}"/>')
        body.append(_text(lx + 26, ly + 14, name, 13, SOFT))
    return _svg(W, H, body, "Heatmap: pass counts per task and model")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--trials", type=Path, default=TRIALS)
    ap.add_argument("--out", type=Path, default=OUT)
    args = ap.parse_args(argv)
    rows = load(args.trials)
    if not rows:
        print("no eval trials; nothing drawn")
        return 0
    args.out.mkdir(parents=True, exist_ok=True)
    for name, svg in (("models.svg", models_figure(rows)), ("tasks.svg", tasks_figure(rows)),
                      ("models_slide.svg", models_figure(rows, slide=True))):
        (args.out / name).write_text(svg, encoding="utf-8", newline="\n")
        print(args.out / name)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
