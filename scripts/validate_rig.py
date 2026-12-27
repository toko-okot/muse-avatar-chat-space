#!/usr/bin/env python3
"""rig.json と parts/*.png の整合チェックと、合成プレビュー生成を行うスクリプト。

チェック内容:
- 必須フィールド（canvasWidth / canvasHeight / headPivot / parts 等）の有無
- パーツファイルの存在（src の末尾ファイル名、または <id>.png）
- bounds がキャンバス内に収まっているか、実画像サイズと一致するか
- pivot が 0〜1 の範囲か
- id / zIndex の重複
- 必須級パーツ（face_base、目、口、閉じ目）の不足警告

--preview を付けると、パーツを zIndex 順に合成し、headPivot・eyeRCenter・
eyeLCenter・mouthCenter・各パーツ pivot のマーカーを重ねた PNG を出力する。
Phase 2 の品質チェック（左右・pivot 位置・閉じ目の高さ）を目視確認するために使う。

終了コード: エラーがあれば 1、警告のみなら 0（--strict-warnings で警告も 1）。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from PIL import Image, ImageDraw

ESSENTIAL_IDS = [
    "face_base",
    "eye_R_sclera",
    "eye_L_sclera",
    "eye_R_iris",
    "eye_L_iris",
    "eye_R_closed",
    "eye_L_closed",
    "mouth_closed",
    "mouth_lip_open",
]

REQUIRED_TOP_FIELDS = ["canvasWidth", "canvasHeight", "headPivot", "parts"]
REQUIRED_PART_FIELDS = ["id", "group", "zIndex", "pivot", "bounds"]


def validate_rig(
    rig_path: Path,
    parts_dir: Path | None = None,
) -> tuple[list[str], list[str], dict | None]:
    """(errors, warnings, rig) を返す。rig が読めない場合は rig=None。"""
    errors: list[str] = []
    warnings: list[str] = []

    if not rig_path.is_file():
        return [f"rig.json が見つかりません: {rig_path}"], warnings, None
    try:
        rig = json.loads(rig_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        return [f"rig.json の JSON 解析に失敗しました: {exc}"], warnings, None

    for field in REQUIRED_TOP_FIELDS:
        if field not in rig:
            errors.append(f"必須フィールドがありません: {field}")
    if errors:
        return errors, warnings, rig

    canvas_w = rig["canvasWidth"]
    canvas_h = rig["canvasHeight"]
    if not (isinstance(canvas_w, (int, float)) and canvas_w > 0):
        errors.append(f"canvasWidth が不正です: {canvas_w!r}")
    if not (isinstance(canvas_h, (int, float)) and canvas_h > 0):
        errors.append(f"canvasHeight が不正です: {canvas_h!r}")

    def check_pivot(name: str, pivot) -> None:
        if (
            not isinstance(pivot, (list, tuple))
            or len(pivot) != 2
            or not all(isinstance(v, (int, float)) for v in pivot)
        ):
            errors.append(f"{name} の pivot が [x, y] 形式ではありません: {pivot!r}")
            return
        if not (0.0 <= pivot[0] <= 1.0 and 0.0 <= pivot[1] <= 1.0):
            warnings.append(
                f"{name} の pivot が 0〜1 の範囲外です: {pivot}（意図的なら無視可）"
            )

    check_pivot("headPivot", rig.get("headPivot"))
    for key in ("neckPivot", "eyeRCenter", "eyeLCenter", "mouthCenter"):
        if key in rig:
            check_pivot(key, rig[key])
        else:
            warnings.append(f"{key} がありません（描画側の既定値に依存します）")

    parts = rig["parts"]
    if not isinstance(parts, list) or not parts:
        errors.append("parts が空、または配列ではありません")
        return errors, warnings, rig

    if parts_dir is None:
        parts_dir = rig_path.parent / "parts"

    seen_ids: dict[str, int] = {}
    seen_z: dict[object, str] = {}
    for part in parts:
        pid = part.get("id", "<idなし>")
        for field in REQUIRED_PART_FIELDS:
            if field not in part:
                errors.append(f"パーツ {pid}: 必須フィールドがありません: {field}")
        if pid in seen_ids:
            errors.append(f"id が重複しています: {pid}")
        seen_ids[pid] = seen_ids.get(pid, 0) + 1

        z = part.get("zIndex")
        if z in seen_z:
            warnings.append(
                f"zIndex {z} が重複しています: {seen_z[z]} と {pid}（描画順が不定になります）"
            )
        elif z is not None:
            seen_z[z] = pid

        if "pivot" in part:
            check_pivot(f"パーツ {pid}", part["pivot"])

        bounds = part.get("bounds") or {}
        bx, by = bounds.get("x"), bounds.get("y")
        bw, bh = bounds.get("w"), bounds.get("h")
        if None in (bx, by, bw, bh):
            errors.append(f"パーツ {pid}: bounds に x/y/w/h が揃っていません: {bounds}")
            continue
        if bw <= 0 or bh <= 0:
            errors.append(f"パーツ {pid}: bounds の w/h が不正です: {bounds}")
        if bx < 0 or by < 0 or bx + bw > canvas_w or by + bh > canvas_h:
            warnings.append(
                f"パーツ {pid}: bounds {bounds} がキャンバス "
                f"{canvas_w}x{canvas_h} の外へはみ出しています"
            )

        # パーツファイルの存在と実サイズ
        src_name = Path(part.get("src", f"{pid}.png")).name
        img_path = parts_dir / src_name
        if not img_path.is_file():
            img_path = parts_dir / f"{pid}.png"
        if not img_path.is_file():
            errors.append(
                f"パーツ {pid}: 画像ファイルが見つかりません"
                f"（{parts_dir / src_name} / {parts_dir / (pid + '.png')}）"
            )
            continue
        with Image.open(img_path) as im:
            if im.size != (bw, bh):
                warnings.append(
                    f"パーツ {pid}: bounds サイズ {bw}x{bh} と実画像 "
                    f"{im.size[0]}x{im.size[1]} が一致しません"
                )

    missing_essential = [pid for pid in ESSENTIAL_IDS if pid not in seen_ids]
    if missing_essential:
        warnings.append(
            "必須級パーツが不足しています（瞬き・リップシンク等が不完全になります）: "
            + ", ".join(missing_essential)
        )

    return errors, warnings, rig


def render_preview(rig: dict, parts_dir: Path, out_path: Path) -> Path:
    """パーツ合成＋pivot マーカー付きプレビュー PNG を生成する。"""
    canvas_w = int(rig["canvasWidth"])
    canvas_h = int(rig["canvasHeight"])
    canvas = Image.new("RGBA", (canvas_w, canvas_h), (240, 240, 240, 255))

    for part in sorted(rig["parts"], key=lambda p: p.get("zIndex", 0)):
        pid = part["id"]
        src_name = Path(part.get("src", f"{pid}.png")).name
        img_path = parts_dir / src_name
        if not img_path.is_file():
            img_path = parts_dir / f"{pid}.png"
        if not img_path.is_file():
            continue
        bounds = part["bounds"]
        with Image.open(img_path) as im:
            rgba = im.convert("RGBA")
        if rgba.size != (bounds["w"], bounds["h"]):
            rgba = rgba.resize((int(bounds["w"]), int(bounds["h"])))
        canvas.alpha_composite(rgba, (int(bounds["x"]), int(bounds["y"])))

    draw = ImageDraw.Draw(canvas)
    r = max(4, canvas_w // 160)

    def marker(pivot, color, label):
        if not pivot:
            return
        x, y = pivot[0] * canvas_w, pivot[1] * canvas_h
        draw.ellipse([x - r, y - r, x + r, y + r], outline=color, width=2)
        draw.line([x - r * 2, y, x + r * 2, y], fill=color, width=1)
        draw.line([x, y - r * 2, x, y + r * 2], fill=color, width=1)
        draw.text((x + r + 2, y - r), label, fill=color)

    for part in rig["parts"]:
        marker(part.get("pivot"), (0, 128, 255, 255), part["id"])
    marker(rig.get("headPivot"), (255, 0, 0, 255), "headPivot")
    marker(rig.get("eyeRCenter"), (255, 128, 0, 255), "eyeRCenter")
    marker(rig.get("eyeLCenter"), (255, 128, 0, 255), "eyeLCenter")
    marker(rig.get("mouthCenter"), (0, 180, 0, 255), "mouthCenter")

    out_path.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(out_path, format="PNG")
    return out_path


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="rig.json と parts/*.png の整合をチェックします。"
    )
    parser.add_argument("--rig", type=Path, required=True, help="rig.json のパス")
    parser.add_argument(
        "--parts-dir",
        type=Path,
        default=None,
        help="parts ディレクトリ（既定: rig.json と同じ場所の parts/）",
    )
    parser.add_argument(
        "--preview",
        type=Path,
        default=None,
        help="合成＋pivot マーカー付きプレビュー PNG の出力先",
    )
    parser.add_argument(
        "--strict-warnings",
        action="store_true",
        help="警告がある場合も終了コード 1 にする",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    parts_dir = args.parts_dir or (args.rig.parent / "parts")
    errors, warnings, rig = validate_rig(args.rig, parts_dir)

    for msg in warnings:
        print(f"[警告] {msg}")
    for msg in errors:
        print(f"[エラー] {msg}")

    if rig is not None and args.preview is not None:
        out = render_preview(rig, parts_dir, args.preview)
        print(f"プレビュー生成: {out}")

    if errors:
        print(f"検証失敗: エラー {len(errors)} 件 / 警告 {len(warnings)} 件")
        sys.exit(1)
    if warnings and args.strict_warnings:
        print(f"検証失敗（--strict-warnings）: 警告 {len(warnings)} 件")
        sys.exit(1)
    print(f"検証OK: エラー 0 件 / 警告 {len(warnings)} 件")


if __name__ == "__main__":
    main()
