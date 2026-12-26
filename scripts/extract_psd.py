#!/usr/bin/env python3
"""See-through 等で生成された PSD から、同キャンバスサイズの透過 PNG レイヤーを一括抽出するスクリプト。"""

from __future__ import annotations

import argparse
import re
from pathlib import Path

from PIL import Image


def sanitize_filename(name: str) -> str:
    cleaned = re.sub(r'[\\/:*?"<>|]+', "_", name).strip()
    return cleaned or "layer"


def iter_leaf_layers(group, include_hidden: bool = False):
    for layer in group:
        if not include_hidden and not layer.is_visible():
            continue
        if layer.is_group():
            yield from iter_leaf_layers(layer, include_hidden=include_hidden)
        else:
            yield layer


def extract_psd(psd_path: Path, output_dir: Path, include_hidden: bool = False) -> list[Path]:
    try:
        from psd_tools import PSDImage
    except ImportError as exc:
        raise RuntimeError(
            "psd-tools がインストールされていません。`pip install psd-tools` を実行してください。"
        ) from exc

    psd = PSDImage.open(psd_path)
    canvas_w, canvas_h = psd.width, psd.height
    output_dir.mkdir(parents=True, exist_ok=True)

    exported: list[Path] = []
    used_names: dict[str, int] = {}

    for layer in iter_leaf_layers(psd, include_hidden=include_hidden):
        layer_img = layer.topil()
        if layer_img is None:
            continue

        canvas = Image.new("RGBA", (canvas_w, canvas_h), (0, 0, 0, 0))
        canvas.paste(layer_img.convert("RGBA"), (layer.left, layer.top))

        # 完全に透明なレイヤーはスキップ
        if canvas.getbbox() is None:
            continue

        base = sanitize_filename(layer.name)
        key = base.lower()
        count = used_names.get(key, 0)
        used_names[key] = count + 1
        stem = base if count == 0 else f"{base}_{count}"

        out_path = output_dir / f"{stem}.png"
        canvas.save(out_path, format="PNG")
        exported.append(out_path)
        print(f"抽出: {layer.name} -> {out_path.name} ({canvas_w}x{canvas_h})")

    print(f"完了: {len(exported)} レイヤーを {output_dir} へ書き出しました。")
    return exported


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="PSD の各レイヤーを元キャンバスサイズ維持の透過 PNG として書き出します。"
    )
    parser.add_argument("--psd", type=Path, required=True, help="入力 PSD ファイルのパス")
    parser.add_argument("--output", type=Path, default=Path("./work_parts"), help="出力先ディレクトリ")
    parser.add_argument(
        "--include-hidden",
        action="store_true",
        help="非表示レイヤーも含めて書き出す",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    extract_psd(args.psd, args.output, include_hidden=args.include_hidden)


if __name__ == "__main__":
    main()
