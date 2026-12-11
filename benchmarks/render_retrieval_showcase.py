"""Render the README figure from the published, paired LongMemEval scores."""

import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib import font_manager
from matplotlib.collections import LineCollection
from matplotlib.font_manager import FontProperties
from PIL import Image


ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "docs/evidence/recall-topk-20261101/metrics.jsonl"
MEDIA = ROOT / "docs/media"
ARMS = ("bm25", "bm25_e5_rrf")
WIDTH, HEIGHT, DPI = 820, 490, 80
COLUMNS = 42
PAPER, INK = "#f4f5ef", "#18352c"
CORRECT, WRONG = "#658178", "#d3dcd4"
GAIN, LOSS = "#176a89", "#a94d32"


def paired_answers():
    arms = {arm: {} for arm in ARMS}
    for line in DATA.read_text(encoding="utf-8").splitlines():
        row = json.loads(line)
        if row["arm"] in arms and row["k"] == 5:
            records = arms[row["arm"]]
            key = row["question_id"]
            if key in records or type(row["correct"]) is not bool:
                raise ValueError(f"Invalid score for {key} in {row['arm']}")
            records[key] = row["correct"]
    before, after = (arms[arm] for arm in ARMS)
    if not before or before.keys() != after.keys():
        raise ValueError("The two methods must have scores for the same questions")
    return [(before[key], after[key]) for key in sorted(before)]


def text_face(language):
    if language == "zh":
        for family in ("Microsoft YaHei", "Noto Sans CJK SC", "PingFang SC", "Source Han Sans CN"):
            try:
                font_manager.findfont(FontProperties(family=family), fallback_to_default=False)
                return family
            except ValueError:
                continue
        raise RuntimeError("Install a Simplified Chinese font to render the Chinese figure")
    return "DejaVu Sans"


def chart(answers, language):
    zh = language == "zh"
    face = text_face(language)
    fig = plt.figure(figsize=(WIDTH / DPI, HEIGHT / DPI), dpi=DPI, facecolor=PAPER)
    ax = fig.add_axes([0, 0, 1, 1], xlim=(0, WIDTH), ylim=(HEIGHT, 0))
    ax.axis("off")

    def text(x, y, label, pixels, color=INK, family=face, weight="normal", align="left"):
        return ax.text(x, y, label, fontsize=pixels * 72 / DPI, fontfamily=family,
                       weight=weight, color=color, ha=align, va="center")

    text(33, 34, "答对题数" if zh else "Correct answers", 26, weight="bold")
    text(787, 34, "LongMemEval_S  /  Top-5", 21, "#465d52", "DejaVu Sans", align="right")
    total = len(answers)
    for x, name, score in [(33, "BM25", sum(a for a, _ in answers)),
                            (456, "BM25 + E5", sum(b for _, b in answers))]:
        text(x, 87, name, 28, family="DejaVu Sans")
        text(x-2, 139, str(score), 69, family="DejaVu Sans", weight="bold")
        text(x+154, 150, f"/ {total}", 29, "#50655b", "DejaVu Sans")
    ax.annotate("", xy=(397, 125), xytext=(343, 125),
                arrowprops={"arrowstyle": "->", "linewidth": 1.8, "color": "#688075"})
    ax.plot([33, 787], [187, 187], color="#b4c2b6", linewidth=.8)
    text(33, 210, "每格代表一道题" if zh else "One square per question", 21, "#435d50")
    stage = text(787, 210, "", 21, "#435d50", align="right")

    coords = [(40 + i % COLUMNS * 18.05, 240 + i // COLUMNS * 15.95)
              for i in range(total)]
    final_row = coords[-1][1]
    if final_row > 385:
        raise ValueError("The source grew beyond the reserved space for the question grid")
    dots = ax.scatter(*zip(*coords), s=(12.0*72/DPI)**2, marker="s", linewidths=0)
    plus_minus = LineCollection([], colors="white", linewidths=1.25)
    ax.add_collection(plus_minus)

    def legend(x, y, color, sign, label):
        ax.scatter([x], [y], s=(20*72/DPI)**2, marker="s", c=[color], linewidths=0)
        if sign:
            ax.plot([x-5, x+5], [y,y], color="white", linewidth=1.6, solid_capstyle="butt")
        if sign == "+":
            ax.plot([x,x], [y-5,y+5], color="white", linewidth=1.6, solid_capstyle="butt")
        text(x+21, y, label, 25)

    gained = answers.count((False, True))
    lost = answers.count((True, False))
    kept = answers.count((True, True))
    missed = answers.count((False, False))
    legend(43, 412, GAIN, "+", f"{gained} 道由错转对" if zh else f"{gained} became correct")
    legend(467, 412, LOSS, "-", f"{lost} 道由对转错" if zh else f"{lost} became incorrect")
    legend(43, 455, CORRECT, "", f"{kept} 道两种方法均答对" if zh else f"{kept} correct with both")
    legend(467, 455, WRONG, "", f"{missed} 道两种方法均答错" if zh else f"{missed} missed by both")

    def frame(columns_shown):
        colors, strokes = [], []
        for i, ((before, after), (x, y)) in enumerate(zip(answers, coords)):
            changed = i % COLUMNS < columns_shown and before != after
            if changed:
                colors.append(GAIN if after else LOSS)
                strokes.append([(x-3.2, y), (x+3.2, y)])
                if after:
                    strokes.append([(x, y-3.2), (x, y+3.2)])
            else:
                colors.append(CORRECT if before else WRONG)
        dots.set_facecolors(colors)
        plus_minus.set_segments(strokes)
        stage.set_text(("BM25 作答" if zh else "BM25 answers") if not columns_shown else
                       ("两种方法逐题对照" if zh else "Paired outcomes"))
        fig.canvas.draw()
        buffer = fig.canvas.buffer_rgba()
        height, width = buffer.shape[:2]
        return Image.frombytes("RGBA", (width, height), buffer.cast("B")).convert("RGB")

    # The first and last holds give the reader time to inspect both grids.
    stops = list(range(0, COLUMNS+1, 2))
    frames = [frame(stop) for stop in stops]
    final = frames[-1]
    final.save(MEDIA / f"retrieval-outcomes-{language}.png", optimize=True)
    palette = final.quantize(colors=180)
    indexed = [im.quantize(palette=palette, dither=Image.Dither.NONE) for im in frames]
    indexed[0].save(MEDIA / f"retrieval-outcomes-{language}.gif", save_all=True,
                    append_images=indexed[1:], duration=[1700]+[110]*(len(stops)-2)+[6500],
                    optimize=True, disposal=1)
    plt.close(fig)


if __name__ == "__main__":
    values = paired_answers()
    for language in ("zh", "en"):
        chart(values, language)
