#!/usr/bin/env python3
"""白背景で生成されたパーツ画像（JPEG/PNG）を滑らかに透過抜きし、指定長辺へリサイズするスクリプト。

GUI 版 Nano Banana 3 等で抽出したパーツ画像の白フチ・ジャギーを抑え、
必要に応じてお絵かきソフトでの座標ズレ防止アンカーを付与する。

リサイズはセット全体で共通のスケール係数を適用し、パーツ間の相対位置・相対サイズを保つ。
アンカーを付けた画像を build_rig.py へ渡す前に --strip-marker で除去すること。
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import cv2
import numpy as np
from PIL import Image


def make_bg_transparent_smooth(
    img_rgba: np.ndarray,
    white_low: int = 200,
    white_high: int = 240,
    remove_inner_white: bool = False,
    edge_dilate_iters: int = 2,
    blur_sigma: float = 0.6,
) -> np.ndarray:
    """境界をアンチエイリアス＋カラーデコンタミネーションしつつ白背景を透過する。"""
    rgb = img_rgba[:, :, :3].astype(np.float32)
    min_rgb = np.min(rgb, axis=2)

    is_bg_core = (min_rgb >= white_high).astype(np.uint8)

    if remove_inner_white:
        bg_mask = is_bg_core
    else:
        num_labels, labels = cv2.connectedComponents(is_bg_core, connectivity=4)
        border_labels: set[int] = set()
        border_labels.update(np.unique(labels[0, :]).tolist())
        border_labels.update(np.unique(labels[-1, :]).tolist())
        border_labels.update(np.unique(labels[:, 0]).tolist())
        border_labels.update(np.unique(labels[:, -1]).tolist())
        border_labels.discard(0)
        bg_mask = np.isin(labels, list(border_labels)).astype(np.uint8)

    kernel = np.ones((3, 3), np.uint8)
    dilated_bg = cv2.dilate(bg_mask, kernel, iterations=edge_dilate_iters)
    edge_zone = (dilated_bg == 1) & (bg_mask == 0)

    alpha = np.ones_like(min_rgb, dtype=np.float32)
    alpha[bg_mask == 1] = 0.0

    if np.any(edge_zone):
        t = (min_rgb[edge_zone] - white_low) / max(1.0, float(white_high - white_low))
        alpha[edge_zone] = 1.0 - np.clip(t, 0.0, 1.0)

    out_rgb = rgb.copy()
    semi_trans = edge_zone & (alpha > 0.05) & (alpha < 0.99)
    if np.any(semi_trans):
        a = alpha[semi_trans, np.newaxis]
        decontaminated = (rgb[semi_trans] - 255.0 * (1.0 - a)) / a
        out_rgb[semi_trans] = np.clip(decontaminated, 0, 255)

    alpha_u8 = np.clip(alpha * 255.0, 0, 255).astype(np.uint8)
    if blur_sigma > 0:
        alpha_u8 = cv2.GaussianBlur(alpha_u8, (3, 3), blur_sigma)

    orig_alpha = img_rgba[:, :, 3].astype(np.float32) / 255.0
    combined_alpha = np.clip(alpha_u8.astype(np.float32) * orig_alpha, 0, 255).astype(np.uint8)

    result = np.zeros_like(img_rgba)
    result[:, :, :3] = np.clip(out_rgb, 0, 255).astype(np.uint8)
    result[:, :, 3] = combined_alpha
    return result


def add_anchor_marker(
    img: Image.Image,
    size: int = 4,
    color: tuple[int, int, int, int] = (0, 255, 0, 255),
    add_top: bool = False,
) -> Image.Image:
    """お絵かきソフトでの自動トリミング防止用アンカーを端へ配置する。"""
    arr = np.array(img)
    h, w = arr.shape[:2]
    s = min(size, w, h)
    arr[h - s : h, w - s : w] = color
    if add_top:
        arr[0:s, 0:s] = color
    return Image.fromarray(arr, mode="RGBA")


def strip_anchor_marker(
    img_rgba: np.ndarray,
    color: tuple[int, int, int] = (0, 255, 0),
) -> np.ndarray:
    """緑アンカー（純緑ピクセル）を透明化して除去する。"""
    out = img_rgba.copy()
    mask = (
        (out[:, :, 0] == color[0])
        & (out[:, :, 1] == color[1])
        & (out[:, :, 2] == color[2])
    )
    out[mask] = (0, 0, 0, 0)
    return out


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="白背景パーツ画像を滑らかに透過抜きして PNG 変換＆リサイズします。"
    )
    parser.add_argument("--input", type=Path, default=Path("./input"), help="入力画像ディレクトリ")
    parser.add_argument("--output", type=Path, default=Path("./output"), help="出力 PNG ディレクトリ")
    parser.add_argument("--max-size", type=int, default=1280, help="長辺の最大ピクセル数 (0 でリサイズ無効)")
    parser.add_argument("--white-low", type=int, default=200, help="完全不透明とみなす下限輝度 (0-255)")
    parser.add_argument("--white-high", type=int, default=240, help="完全透明とみなす上限輝度 (0-255)")
    parser.add_argument(
        "--remove-inner-keywords",
        nargs="*",
        default=["eyewear", "glasses"],
        help="ファイル名に含まれていれば内側の白もすべて透過するキーワード"
        "（既定: eyewear glasses。front_hair 等の白ハイライトを抜かないため front は含めない）",
    )
    parser.add_argument(
        "--marker-size",
        type=int,
        default=0,
        help="座標保持用緑アンカーのサイズ(px)。0 なら付与しない（ペイントソフト編集時は 4〜8 推奨）",
    )
    parser.add_argument(
        "--strip-marker",
        action="store_true",
        help="入力画像の緑アンカー（純緑）を透明化して除去する（build_rig.py へ渡す前に使う）",
    )
    parser.add_argument(
        "--top-marker",
        action="store_true",
        help="上端左角にも緑アンカーを配置する（--marker-size > 0 時のみ有効）",
    )
    args = parser.parse_args()
    if not (0 <= args.white_low < args.white_high <= 255):
        parser.error(
            "--white-low と --white-high は 0 <= white-low < white-high <= 255 "
            f"を満たしてください（現在: {args.white_low}, {args.white_high}）"
        )
    if args.max_size < 0:
        parser.error("--max-size は 0 以上で指定してください（0 でリサイズ無効）")
    if args.marker_size < 0:
        parser.error("--marker-size は 0 以上で指定してください")
    return args


def main() -> None:
    args = parse_args()
    if not args.input.is_dir():
        print(
            f"エラー: 入力ディレクトリが見つかりません: {args.input}",
            file=sys.stderr,
        )
        raise SystemExit(2)
    args.output.mkdir(parents=True, exist_ok=True)

    exts = {".jpg", ".jpeg", ".png", ".webp"}
    targets = sorted(
        p for p in args.input.iterdir() if p.is_file() and p.suffix.lower() in exts
    )
    if not targets:
        print(f"{args.input} に処理対象の画像が見つかりませんでした。")
        return

    keywords = [k.lower() for k in args.remove_inner_keywords]

    # セット全体で共通スケール係数を決める（画像ごとに縮めると相対位置が崩れる）。
    sizes: dict[Path, tuple[int, int]] = {}
    for path in targets:
        with Image.open(path) as im:
            sizes[path] = im.size
    unique_sizes = sorted(set(sizes.values()))
    if len(unique_sizes) > 1:
        print(
            "[警告] 入力画像のサイズが揃っていません: "
            + ", ".join(f"{w}x{h}" for w, h in unique_sizes)
            + "。共通スケールで処理しますが、元キャンバスが同じか確認してください"
        )
    common_scale = 1.0
    if args.max_size > 0:
        longest = max(max(w, h) for w, h in sizes.values())
        if longest > args.max_size:
            common_scale = args.max_size / longest

    for path in targets:
        stem_l = path.stem.lower()
        remove_inner = any(k in stem_l for k in keywords)

        with Image.open(path) as im:
            arr = np.array(im.convert("RGBA"))
            if args.strip_marker:
                arr = strip_anchor_marker(arr)
            arr_trans = make_bg_transparent_smooth(
                arr,
                white_low=args.white_low,
                white_high=args.white_high,
                remove_inner_white=remove_inner,
            )
            out_im = Image.fromarray(arr_trans, mode="RGBA")

            if common_scale < 1.0:
                w, h = out_im.size
                out_im = out_im.resize(
                    (max(1, round(w * common_scale)), max(1, round(h * common_scale))),
                    Image.Resampling.LANCZOS,
                )

            if args.marker_size > 0:
                out_im = add_anchor_marker(
                    out_im,
                    size=args.marker_size,
                    add_top=args.top_marker,
                )

            out_path = args.output / f"{path.stem}.png"
            out_im.save(out_path, format="PNG")
            mode = "全白透過" if remove_inner else "外周のみ透過"
            print(f"保存完了 ({mode}): {path.name} -> {out_path} ({out_im.size[0]}x{out_im.size[1]})")


if __name__ == "__main__":
    main()
