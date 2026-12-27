#!/usr/bin/env python3
"""See-through 等で生成された PSD から、同キャンバスサイズの透過 PNG レイヤーを一括抽出するスクリプト。

注意: レイヤーの不透明度（opacity）はアルファへ反映するが、通常以外のブレンドモードや
クリッピングマスク・レイヤーマスクは再現できない（該当レイヤーは警告を表示する）。
閉じ目など非表示レイヤーに置かれたパーツは --include-hidden で書き出すこと。
"""

from __future__ import annotations

import argparse
import re
from pathlib import Path

from PIL import Image


def sanitize_filename(name: str) -> str:
    cleaned = re.sub(r'[\\/:*?"<>|]+', "_", name).strip()
    return cleaned or "layer"


def count_hidden_layers(group) -> int:
    """非表示のためスキップされるレイヤー（グループ含む）の件数を数える。"""
    count = 0
    for layer in group:
        if not layer.is_visible():
            count += 1
            continue
        if layer.is_group():
            count += count_hidden_layers(layer)
    return count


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

    hidden_count = 0 if include_hidden else count_hidden_layers(psd)

    for layer in iter_leaf_layers(psd, include_hidden=include_hidden):
        layer_img = layer.topil()
        if layer_img is None:
            continue

        blend_mode = getattr(layer, "blend_mode", None)
        blend_name = getattr(blend_mode, "name", str(blend_mode)) if blend_mode else "NORMAL"
        if blend_name not in ("NORMAL", "norm", "BlendMode.NORMAL"):
            print(
                f"[警告] レイヤー「{layer.name}」は通常以外のブレンドモード"
                f"（{blend_name}）です。PNG 書き出しでは再現されません"
            )

        rgba = layer_img.convert("RGBA")
        opacity = getattr(layer, "opacity", 255)
        if opacity is not None and opacity < 255:
            alpha = rgba.getchannel("A").point(lambda a: int(a * opacity / 255))
            rgba.putalpha(alpha)

        canvas = Image.new("RGBA", (canvas_w, canvas_h), (0, 0, 0, 0))
        canvas.paste(rgba, (layer.left, layer.top))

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
    if hidden_count:
        print(
            f"非表示レイヤー {hidden_count} 件をスキップしました。"
            "閉じ目など必要なパーツが含まれる場合は --include-hidden を付けて再実行してください"
        )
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
