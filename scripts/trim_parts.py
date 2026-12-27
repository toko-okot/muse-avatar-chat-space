#!/usr/bin/env python3
"""指定パーツの透明余白を切り詰め、rig.json の bounds（x, y, w, h）をズレなく自動更新するスクリプト。"""

from __future__ import annotations

import argparse
import json
import os
import tempfile
from pathlib import Path

import numpy as np
from PIL import Image


def trim_parts(
    rig_json: Path,
    parts_dir: Path,
    targets: list[str] | None = None,
    alpha_threshold: int = 10,
    dry_run: bool = False,
) -> None:
    rig = json.loads(rig_json.read_text(encoding="utf-8"))
    parts_by_id = {p["id"]: p for p in rig["parts"]}

    target_ids = targets if targets else list(parts_by_id.keys())
    updated = 0

    for part_id in target_ids:
        if part_id not in parts_by_id:
            print(f"[スキップ] rig.json に {part_id} がありません")
            continue

        img_path = parts_dir / f"{part_id}.png"
        if not img_path.exists():
            print(f"[スキップ] {img_path} が見つかりません")
            continue

        part = parts_by_id[part_id]
        old_bounds = part["bounds"]

        with Image.open(img_path) as im:
            arr = np.array(im.convert("RGBA"))

        img_h, img_w = arr.shape[:2]
        if old_bounds.get("w") != img_w or old_bounds.get("h") != img_h:
            print(
                f"[警告] {part_id}: rig.json の bounds サイズ "
                f"{old_bounds.get('w')}x{old_bounds.get('h')} と実画像 {img_w}x{img_h} が"
                "一致しません。手直しでリサイズされた可能性があるためスキップします"
            )
            continue

        alpha = arr[:, :, 3]
        ys, xs = np.where(alpha > alpha_threshold)
        if len(xs) == 0:
            print(f"[警告] {part_id} に不透明ピクセルが見つかりませんでした")
            continue

        x0, x1 = int(xs.min()), int(xs.max()) + 1
        y0, y1 = int(ys.min()), int(ys.max()) + 1

        if x0 == 0 and y0 == 0 and x1 == arr.shape[1] and y1 == arr.shape[0]:
            continue

        cropped = arr[y0:y1, x0:x1]
        if not dry_run:
            Image.fromarray(cropped, mode="RGBA").save(img_path, format="PNG")

        new_bounds = {
            "x": old_bounds["x"] + x0,
            "y": old_bounds["y"] + y0,
            "w": x1 - x0,
            "h": y1 - y0,
        }
        part["bounds"] = new_bounds
        updated += 1
        verb = "更新予定" if dry_run else "更新完了"
        print(f"{verb}: {part_id}  {old_bounds} -> {new_bounds}")

    if dry_run:
        print(f"dry-run: ファイルは変更していません（{updated} パーツが更新対象）")
        return
    # アトミック書き込み（途中終了で rig.json が壊れないようにする）。
    fd, tmp_name = tempfile.mkstemp(
        dir=str(rig_json.parent), prefix=rig_json.name + ".", suffix=".tmp"
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(json.dumps(rig, ensure_ascii=False, indent=2))
        os.replace(tmp_name, rig_json)
    except BaseException:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
        raise
    print(f"保存完了: {rig_json} ({updated} パーツ更新)")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="パーツ PNG の余白を切り詰め、rig.json の bounds を自動補正します。"
    )
    parser.add_argument("--rig", type=Path, required=True, help="rig.json のパス")
    parser.add_argument("--parts-dir", type=Path, required=True, help="parts/*.png のディレクトリ")
    parser.add_argument(
        "--targets",
        nargs="*",
        default=None,
        help="対象パーツ ID（省略時は rig.json 内の全パーツを対象）",
    )
    parser.add_argument("--alpha-threshold", type=int, default=10, help="不透明判定しきい値 (0-255)")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="変更内容を表示するだけで、PNG と rig.json を書き換えない",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    trim_parts(
        rig_json=args.rig,
        parts_dir=args.parts_dir,
        targets=args.targets,
        alpha_threshold=args.alpha_threshold,
        dry_run=args.dry_run,
    )


if __name__ == "__main__":
    main()
