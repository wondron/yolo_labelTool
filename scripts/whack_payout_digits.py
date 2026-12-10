"""从标注过的帧里裁出读结算页数字用的数字图样。

读结算页的程序（backend/app/services/whack/payout.py）把牌子上的每个数位和
backend/app/services/whack/payout_digits.json 里的图样比对。这个脚本从一批已知数字的帧生成那个文件：
scripts/whack_payout_samples.json 列出它们（帧、帧里「奖励结算」的框、牌子上的数）。游戏换了字体，
或者要加一种没见过的结算页时，先往清单里加帧，再跑一遍。

  D:\\99-tools\\anaconda\\envs\\onnxgpu\\python.exe scripts\\whack_payout_digits.py
  D:\\99-tools\\anaconda\\envs\\onnxgpu\\python.exe scripts\\whack_payout_digits.py --root D:\\somewhere\\images --dry-run

每个样本的框按读数程序同样的办法切成数位；同一个数字里长得像的图样取平均合成一张，文件就不会太大。
然后用新文件把每个样本重新读一遍，有一个读错就失败，什么都不写。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import cv2
import numpy as np

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "backend"))

from app.services.whack.payout import GLYPH, PAYOUT_DIGITS_FILE, Amounts  # noqa: E402

DEFAULT_SAMPLES = Path(__file__).with_name("whack_payout_samples.json")
DEFAULT_ROOT = REPO_ROOT / "backend" / "data" / "images"
ALIKE = 0.90  # 同一个数字的两张图样这么像（相关性）、宽窄也差不多，就合成一张
ALIKE_ASPECT = 0.06


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0],
                                     formatter_class=argparse.ArgumentDefaultsHelpFormatter)
    parser.add_argument("--samples", type=Path, default=DEFAULT_SAMPLES, help="帧和上面写着的数的清单")
    parser.add_argument("--root", type=Path, default=DEFAULT_ROOT, help="清单里的帧在哪个目录下")
    parser.add_argument("--out", type=Path, default=PAYOUT_DIGITS_FILE)
    parser.add_argument("--dry-run", action="store_true", help="只检查样本，什么都不写")
    return parser.parse_args(argv)


def load_image(path: Path) -> np.ndarray:
    image = cv2.imdecode(np.fromfile(str(path), dtype=np.uint8), cv2.IMREAD_COLOR)  # 路径里可能有中文
    if image is None:
        raise SystemExit(f"读不了这一帧：{path}")
    return image


def alike(a: np.ndarray, b: np.ndarray) -> float:
    a, b = a - a.mean(), b - b.mean()
    scale = float(np.sqrt((a * a).sum() * (b * b).sum()))
    return float((a * b).sum() / scale) if scale else 0.0


def merge(pictures: list[tuple[float, np.ndarray]]) -> list[tuple[float, np.ndarray]]:
    """一个数字的各张图样，长得像的取平均：（width / height，图样）。"""
    groups: list[list[tuple[float, np.ndarray]]] = []
    for aspect, picture in pictures:
        for group in groups:
            mean_aspect = sum(a for a, _ in group) / len(group)
            mean_picture = np.mean([p for _, p in group], axis=0)
            if abs(aspect - mean_aspect) <= ALIKE_ASPECT and alike(picture, mean_picture) >= ALIKE:
                group.append((aspect, picture))
                break
        else:
            groups.append([(aspect, picture)])
    return [(sum(a for a, _ in group) / len(group), np.mean([p for _, p in group], axis=0)) for group in groups]


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    samples = json.loads(args.samples.read_text(encoding="utf-8"))["samples"]
    cut: dict[str, list[tuple[float, np.ndarray]]] = {}
    loaded: list[tuple[np.ndarray, tuple[float, float, float, float], str, str]] = []
    for sample in samples:
        image = load_image(args.root / sample["image"])
        box, text = tuple(float(value) for value in sample["box"]), str(sample["text"])
        cropped = Amounts.crop(image, box)
        if cropped is None:
            raise SystemExit(f"{sample['image']}：这个框读不了（太小，或占满了画面）")
        mask, rows = Amounts.lines(cropped[0])
        rows = [row for row in rows if len(row) == len(text) and Amounts.spaced(row, cropped[0].shape[1])]
        if len(rows) != 1:
            raise SystemExit(f"{sample['image']}：{text!r} 有 {len(text)} 位，框里有 {len(rows)} 行排得像这样一个数")
        for box_of_digit, digit in zip(rows[0], text, strict=True):
            cut.setdefault(digit, []).append(Amounts.glyph(mask, box_of_digit))
        loaded.append((image, box, text, sample["image"]))
    missing = [digit for digit in "0123456789" if digit not in cut]
    if missing:
        raise SystemExit(f"没有样本显示数字 {'、'.join(missing)}")
    templates = []
    for digit in sorted(cut):
        merged = merge(cut[digit])
        print(f"数字 {digit}：裁出 {len(cut[digit])} 张，留下 {len(merged)} 张")
        for aspect, picture in merged:
            levels = np.clip(np.rint(picture * 9), 0, 9).astype(int)
            templates.append({"digit": digit, "aspect": round(aspect, 3),
                              "rows": ["".join(str(level) for level in row) for row in levels]})
    # 读数程序用的是写进文件的图样，不是裁出来的：用它把每个样本重新读一遍
    reader = Amounts([(entry["digit"], entry["aspect"],
                       np.array([[int(char) for char in row] for row in entry["rows"]], np.float32) / 9.0)
                      for entry in templates])
    wrong = 0
    for image, box, text, where in loaded:
        read = reader.read(image, box)
        if read != int(text):
            wrong += 1
            print(f"!! {where}：读成 {read}，上面写的是 {text}")
    if wrong:
        raise SystemExit(f"{len(loaded)} 个样本里有 {wrong} 个用这些图样读错了：什么都没写")
    print(f"{len(loaded)} 个样本全部读对；{len(templates)} 张图样")
    if args.dry_run:
        return 0
    lines = ["{", f'  "size": {json.dumps(list(GLYPH))},', '  "levels": "0 暗 … 9 亮",', '  "templates": [']
    for index, entry in enumerate(templates):
        rows = ",\n      ".join(json.dumps(row) for row in entry["rows"])
        comma = "," if index < len(templates) - 1 else ""
        lines.append(f'    {{"digit": {json.dumps(entry["digit"])}, "aspect": {entry["aspect"]}, "rows": [\n      {rows}\n    ]}}{comma}')
    lines += ["  ]", "}"]
    args.out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"已写入：{args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
