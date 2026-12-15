"""Cut the digits the whack-a-mole HUD reader compares against out of recorded frames.

The reader (backend/app/services/whack/hud.py) reads the stake, the balance and the other players' stakes
by matching every digit against the pictures in backend/app/services/whack/digits.json. This script makes
that file from frames whose numbers somebody read off by hand: scripts/whack_hud_samples.json lists them
(frame, which box of the layout, what stands there). Run it again when the game draws its numbers
differently, or to add a screen it has not seen: add frames to the list first.

  D:\\99-tools\\anaconda\\envs\\onnxgpu\\python.exe scripts\\whack_hud_digits.py
  D:\\99-tools\\anaconda\\envs\\onnxgpu\\python.exe scripts\\whack_hud_digits.py --root D:\\somewhere\\images --dry-run

Each sample's box is cut into digits exactly as the reader does it; pictures of one digit that look alike
are averaged into one, so the file stays small. Every sample is then read back with the new file, and the
script fails when one of them comes out wrong.

余额过 1 亿后游戏写成「1.0345亿」：这样的样本（text 写成 "1.0345亿"）只截最后的「亿」字，存成 digits.json 里
名为「亿」的一张图；它的数位和别的余额一样，只在读回来时核对。样本可以是保存位置里的图片（image，在 --root
下），也可以是点击记录的关键帧（keyframe，在 --keyframes 下）。用作样本的关键帧要先从 backend/output/whack/keyframes
复制到 --keyframes 下的同名位置：「打地鼠数据」页能只删关键帧，也能彻底删除记录，复制出来的不受影响。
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

from app.services.whack.hud import DEFAULT_HUD, DIGITS_FILE, GLYPH, YI, Digits, Hud, Rect, hud_from_json  # noqa: E402

DEFAULT_SAMPLES = Path(__file__).with_name("whack_hud_samples.json")
DEFAULT_ROOT = REPO_ROOT / "backend" / "data" / "images"
DEFAULT_KEYFRAMES = REPO_ROOT / "backend" / "output" / "whack-hud-samples"  # 关键帧样本的副本，按「第几次/文件名」放
ALIKE = 0.90  # two pictures of a digit this much alike (correlation), and about as wide, become one
ALIKE_ASPECT = 0.06


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0],
                                     formatter_class=argparse.ArgumentDefaultsHelpFormatter)
    parser.add_argument("--samples", type=Path, default=DEFAULT_SAMPLES, help="The list of frames and what they show")
    parser.add_argument("--root", type=Path, default=DEFAULT_ROOT, help="Where the frames of the list are")
    parser.add_argument("--keyframes", type=Path, default=DEFAULT_KEYFRAMES,
                        help="用作样本的关键帧复制在哪里（列表里写 keyframe 而不是 image 的样本）")
    parser.add_argument("--hud", type=Path, default=None, help="A hud.json: the layout the frames were taken with")
    parser.add_argument("--out", type=Path, default=DIGITS_FILE)
    parser.add_argument("--dry-run", action="store_true", help="Check the samples, write nothing")
    return parser.parse_args(argv)


def load_image(path: Path) -> np.ndarray:
    image = cv2.imdecode(np.fromfile(str(path), dtype=np.uint8), cv2.IMREAD_COLOR)  # paths may not be ASCII
    if image is None:
        raise SystemExit(f"cannot read the frame {path}")
    return image


def box_of(hud: Hud, name: str) -> Rect:
    """stake, balance, seat0, seat1 …, panel0 … panel5."""
    if name == "stake":
        return hud.stake
    if name == "balance":
        return hud.balance
    for prefix, boxes in (("seat", hud.seats), ("panel", hud.panel)):
        if name.startswith(prefix) and name[len(prefix):].isdigit() and int(name[len(prefix):]) < len(boxes):
            return boxes[int(name[len(prefix):])]
    raise SystemExit(f"the layout has no box {name!r}")


def alike(a: np.ndarray, b: np.ndarray) -> float:
    a, b = a - a.mean(), b - b.mean()
    scale = float(np.sqrt((a * a).sum() * (b * b).sum()))
    return float((a * b).sum() / scale) if scale else 0.0


def merge(pictures: list[tuple[float, np.ndarray]]) -> list[tuple[float, np.ndarray, int]]:
    """Pictures of one digit, those alike averaged: (width / height, picture, how many went into it)."""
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
    return [(sum(a for a, _ in group) / len(group), np.mean([p for _, p in group], axis=0), len(group))
            for group in groups]


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    hud = DEFAULT_HUD
    if args.hud is not None:
        hud = hud_from_json(json.loads(args.hud.read_text(encoding="utf-8")))
        if hud is None:
            raise SystemExit(f"{args.hud} is not a layout")
    samples = json.loads(args.samples.read_text(encoding="utf-8"))["samples"]
    cut: dict[str, list[tuple[float, np.ndarray]]] = {}
    loaded: list[tuple[np.ndarray, Rect, str, int, str]] = []  # 图、框、写着什么、该读成的数、哪个样本
    for sample in samples:
        name = sample["image"] if "image" in sample else sample["keyframe"]
        image = load_image(args.root / name if "image" in sample else args.keyframes / name)
        if not hud.aspect_matches(image.shape[1], image.shape[0]):
            raise SystemExit(f"{name} is {image.shape[1]} × {image.shape[0]}: not the shape of the layout")
        rect, text = box_of(hud, sample["box"]), str(sample["text"])
        where = f"{name} {sample['box']}"
        if text.endswith(YI):
            # 过 1 亿的余额：只截「亿」字，数位读回来时核对
            whole, dot, decimals = text.removesuffix(YI).partition(".")
            if not (whole.isdigit() and dot and decimals.isdigit()):
                raise SystemExit(f"{where}: {text!r} is not a balance like 1.0345亿")
            split = Digits.yi_pieces(image, rect, len(whole + decimals))
            if split is None or split[1] != len(decimals):
                raise SystemExit(f"{where}: not cut as {text!r}")
            cut.setdefault(YI, []).append(split[2])
            loaded.append((image, rect, text, int(whole + decimals) * 10**8 // 10**len(decimals), where))
            continue
        pieces = Digits.pieces(image, rect)
        if len(pieces) != len(text):
            raise SystemExit(f"{where}: {len(pieces)} digits found, {text!r} has {len(text)}")
        for (aspect, picture), digit in zip(pieces, text, strict=True):
            cut.setdefault(digit, []).append((aspect, picture))
        loaded.append((image, rect, text, int(text), where))
    missing = [digit for digit in "0123456789" if digit not in cut]
    if missing:
        raise SystemExit(f"no sample shows the digit(s) {', '.join(missing)}")
    templates = []
    for digit in sorted(cut):
        merged = merge(cut[digit])
        print(f"digit {digit}: {len(cut[digit])} cut, {len(merged)} kept")
        for aspect, picture, _ in merged:
            levels = np.clip(np.rint(picture * 9), 0, 9).astype(int)
            templates.append({"digit": digit, "aspect": round(aspect, 3),
                              "rows": ["".join(str(level) for level in row) for row in levels]})
    # What the reader will work with is what was written, not what was cut: read every sample back with that
    reader = Digits([(entry["digit"], entry["aspect"],
                      np.array([[int(char) for char in row] for row in entry["rows"]], np.float32) / 9.0)
                     for entry in templates])
    wrong = 0
    for image, rect, text, value, where in loaded:
        read = reader.balance_in(image, rect) if text.endswith(YI) else reader.number(image, rect)
        if read != value:
            wrong += 1
            print(f"!! {where}: read {read}, it shows {text}")
    if wrong:
        raise SystemExit(f"{wrong} of {len(loaded)} samples are read wrong with these digits: nothing written")
    print(f"{len(loaded)} samples, all read back right; {len(templates)} pictures")
    if args.dry_run:
        return 0
    body = {"size": list(GLYPH), "levels": "0 dark … 9 bright", "templates": templates}
    lines = ["{", f'  "size": {json.dumps(body["size"])},', f'  "levels": {json.dumps(body["levels"], ensure_ascii=False)},',
             '  "templates": [']
    for index, entry in enumerate(templates):
        rows = ",\n      ".join(json.dumps(row) for row in entry["rows"])
        comma = "," if index < len(templates) - 1 else ""
        lines.append(f'    {{"digit": {json.dumps(entry["digit"], ensure_ascii=False)}, "aspect": {entry["aspect"]}, "rows": [\n      {rows}\n    ]}}{comma}')
    lines += ["  ]", "}"]
    args.out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"written: {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
