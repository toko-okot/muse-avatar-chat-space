#!/usr/bin/env python3
"""rig.json と parts/*.png の整合チェックと、合成プレビュー生成を行うスクリプト。

チェック内容:
- 必須フィールド（canvasWidth / canvasHeight / headPivot / parts 等）の有無
- パーツファイルの存在（src の末尾ファイル名、または <id>.png）
- bounds がキャンバス内に収まっているか、実画像サイズと一致するか
- pivot が 0〜1 の範囲か
- id / zIndex の重複
- 必須級パーツ（face_base、目、口、閉じ目）の不足警告
- 旧仕様のパーツ名（mouth_open 等）の検出と移行案内（--fix-names で自動移行）
- 左右ペアが中心付近で接している場合の「中央飾りの二分割の可能性」警告
- headPivot が mouthCenter より上（口の高さ）にある場合の警告

--preview を付けると、左から「首傾げ -10°／正面（pivot マーカー付き）／
首傾げ +10°」の 3 枚並び PNG を出力する。Phase 2 の品質チェック
（左右・pivot 位置・閉じ目の高さ、傾げたときの中央飾り・チョーカー・首の
継ぎ目）を目視確認するために使う。傾げプレビューは head / face / hair /
accessory グループを headPivot 中心に回転させる近似表示であり、実際の
描画エンジンの物理・視差までは再現しない。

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

# 旧仕様のパーツ名 -> 現行名。None は自動移行できない（分割・判定が必要）もの。
LEGACY_ID_MAP: dict[str, str | None] = {
    "mouth_open": "mouth_lip_open",
    "mouth_close": "mouth_closed",
    "eye_R_close": "eye_R_closed",
    "eye_L_close": "eye_L_closed",
    "eyewear": "glasses",
    # eye_close は左右 1 枚のため eye_R_closed / eye_L_closed への分割が必要。
    "eye_close": None,
    # mouth は開き口か閉じ口かの判定が必要（build_rig.py --mouth-state 参照）。
    "mouth": None,
}

# 首傾げプレビューで headPivot 中心に回転させるグループ。
HEAD_GROUPS = {"head", "face", "hair", "accessory"}


def fix_legacy_names(rig_path: Path, parts_dir: Path) -> list[str]:
    """旧仕様パーツ名を現行名へ移行し、実施内容のメッセージ一覧を返す。

    rig.json 内の id と src のファイル名を書き換え、対応する PNG ファイルが
    あればリネームする。移行先 id / ファイルが既に存在する場合は上書きせず
    スキップしてその旨を返す。自動移行できない旧名（eye_close / mouth）は
    案内のみ返す。rig.json はアトミックに書き換える。
    """
    messages: list[str] = []
    if not rig_path.is_file():
        return [f"rig.json が見つかりません: {rig_path}"]
    try:
        rig = json.loads(rig_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        return [f"rig.json の JSON 解析に失敗しました: {exc}"]

    parts = rig.get("parts") or []
    existing_ids = {p.get("id") for p in parts}
    changed = False
    for part in parts:
        pid = part.get("id")
        if pid not in LEGACY_ID_MAP:
            continue
        new_id = LEGACY_ID_MAP[pid]
        if new_id is None:
            if pid == "eye_close":
                messages.append(
                    "eye_close は左右 1 枚のため自動移行できません。"
                    "eye_R_closed / eye_L_closed へ分割してください"
                )
            else:
                messages.append(
                    "mouth は開き口か閉じ口かの判定が必要なため自動移行できません。"
                    "開き口なら mouth_lip_open、閉じ口なら mouth_closed へ"
                    "手動で改名してください"
                )
            continue
        if new_id in existing_ids:
            messages.append(
                f"{pid} -> {new_id} は移行先 id が既に存在するためスキップしました"
            )
            continue
        part["id"] = new_id
        if part.get("name") == pid:
            part["name"] = new_id
        src = part.get("src", "")
        if Path(src).name == f"{pid}.png":
            part["src"] = str(Path(src).with_name(f"{new_id}.png"))
        existing_ids.discard(pid)
        existing_ids.add(new_id)
        changed = True
        messages.append(f"id を移行しました: {pid} -> {new_id}")
        old_file = parts_dir / f"{pid}.png"
        new_file = parts_dir / f"{new_id}.png"
        if old_file.is_file():
            if new_file.exists():
                messages.append(
                    f"ファイル {new_file.name} が既に存在するため"
                    f" {old_file.name} のリネームはスキップしました"
                    "（手動で確認してください）"
                )
            else:
                old_file.rename(new_file)
                messages.append(f"ファイルをリネームしました: {old_file.name} -> {new_file.name}")
        else:
            messages.append(
                f"対応ファイル {old_file} が見つかりません"
                f"（{new_id}.png を用意してください）"
            )

    if changed:
        tmp_path = rig_path.with_suffix(rig_path.suffix + ".tmp")
        tmp_path.write_text(
            json.dumps(rig, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        tmp_path.replace(rig_path)
        messages.append(f"rig.json を更新しました: {rig_path}")
    elif not messages:
        messages.append("旧仕様のパーツ名は見つかりませんでした")
    return messages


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

    # 首かしげの回転起点チェック: headPivot は口中心より下（顎〜首付け根）に
    # あること。口の高さにあると傾げが不自然になる（実地フィードバック）。
    head_pivot = rig.get("headPivot")
    mouth_center = rig.get("mouthCenter")
    if (
        isinstance(head_pivot, (list, tuple)) and len(head_pivot) == 2
        and isinstance(mouth_center, (list, tuple)) and len(mouth_center) == 2
        and all(isinstance(v, (int, float)) for v in (*head_pivot, *mouth_center))
    ):
        if head_pivot[1] <= mouth_center[1]:
            warnings.append(
                f"headPivot の y={head_pivot[1]:.3f} が mouthCenter の"
                f" y={mouth_center[1]:.3f} より上（または同じ高さ）にあります。"
                "首かしげの回転起点は口ではなく顎〜首の付け根に置いてください"
            )
    neck_pivot = rig.get("neckPivot")
    if (
        isinstance(head_pivot, (list, tuple)) and len(head_pivot) == 2
        and isinstance(neck_pivot, (list, tuple)) and len(neck_pivot) == 2
        and all(isinstance(v, (int, float)) for v in (*head_pivot, *neck_pivot))
    ):
        if neck_pivot[1] < head_pivot[1]:
            warnings.append(
                f"neckPivot の y={neck_pivot[1]:.3f} が headPivot の"
                f" y={head_pivot[1]:.3f} より上にあります。"
                "neckPivot は headPivot のすぐ下に配置してください"
            )
        elif neck_pivot[1] - head_pivot[1] > 0.15:
            warnings.append(
                "neckPivot が headPivot から離れすぎています"
                f"（dy={neck_pivot[1] - head_pivot[1]:.3f}）。"
                "首の伸縮が不自然になる可能性があります"
            )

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

        if pid in LEGACY_ID_MAP:
            new_id = LEGACY_ID_MAP[pid]
            if new_id is not None:
                warnings.append(
                    f"パーツ {pid} は旧仕様の名前です。{new_id} へ移行してください"
                    "（validate_rig.py --fix-names で自動移行できます）"
                )
            elif pid == "eye_close":
                warnings.append(
                    "パーツ eye_close は旧仕様の名前です。"
                    "eye_R_closed / eye_L_closed へ分割してください"
                )
            else:
                warnings.append(
                    "パーツ mouth は開き口か閉じ口か不明です。"
                    "mouth_lip_open / mouth_closed のどちらかへ改名してください"
                )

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

    # 中央飾りの二分割チェック: 左右ペアの bounds が中心付近で接していると、
    # 首飾り・ブローチ・チョーカー中央飾り等の一体物が左右レイヤーに
    # 半分ずつ入っていて、揺れ・首傾げで分かれる可能性がある。
    by_id = {p.get("id"): p for p in parts}
    center_x = canvas_w / 2
    touch_tol = max(2.0, canvas_w * 0.01)
    checked_prefixes: set[str] = set()
    for pid in by_id:
        if not isinstance(pid, str) or not pid.endswith("_R"):
            continue
        prefix = pid[: -len("_R")]
        if prefix in checked_prefixes:
            continue
        checked_prefixes.add(prefix)
        part_r, part_l = by_id.get(pid), by_id.get(f"{prefix}_L")
        if not part_r or not part_l:
            continue
        br, bl = part_r.get("bounds") or {}, part_l.get("bounds") or {}
        if None in (br.get("x"), br.get("y"), br.get("w"), br.get("h"),
                    bl.get("x"), bl.get("y"), bl.get("w"), bl.get("h")):
            continue
        r_right = br["x"] + br["w"]
        l_left = bl["x"]
        y_overlap = min(br["y"] + br["h"], bl["y"] + bl["h"]) - max(br["y"], bl["y"])
        y_min_h = min(br["h"], bl["h"])
        if (
            abs(r_right - center_x) <= touch_tol
            and abs(l_left - center_x) <= touch_tol
            and y_min_h > 0
            and y_overlap >= y_min_h * 0.5
        ):
            warnings.append(
                f"{pid} / {prefix}_L の bounds が中心付近で接しています。"
                "中央飾りの二分割の可能性があります（首飾り・ブローチ・"
                "チョーカー中央飾り等の一体物が左右に分かれている状態）。"
                "その場合は単一パーツとして"
                "切り出し直し、頭側か体・首側か追従先を決めてください"
                "（--preview の傾げ表示でも継ぎ目を確認できます）"
            )

    missing_essential = [pid for pid in ESSENTIAL_IDS if pid not in seen_ids]
    if missing_essential:
        warnings.append(
            "必須級パーツが不足しています（瞬き・リップシンク等が不完全になります）: "
            + ", ".join(missing_essential)
        )

    return errors, warnings, rig


def _composite_panel(
    rig: dict, parts_dir: Path, tilt_degrees: float = 0.0
) -> Image.Image:
    """1 枚分の合成画像を返す。tilt_degrees != 0 なら頭部グループを回転させる。"""
    canvas_w = int(rig["canvasWidth"])
    canvas_h = int(rig["canvasHeight"])
    canvas = Image.new("RGBA", (canvas_w, canvas_h), (240, 240, 240, 255))
    head_pivot = rig.get("headPivot") or [0.5, 0.3]
    pivot_px = (head_pivot[0] * canvas_w, head_pivot[1] * canvas_h)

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
        if tilt_degrees and part.get("group") in HEAD_GROUPS:
            layer = Image.new("RGBA", (canvas_w, canvas_h), (0, 0, 0, 0))
            layer.alpha_composite(rgba, (int(bounds["x"]), int(bounds["y"])))
            # PIL の rotate は反時計回りが正。左右両方向を出すので符号は問わない。
            layer = layer.rotate(
                tilt_degrees, center=pivot_px, resample=Image.BICUBIC
            )
            canvas.alpha_composite(layer, (0, 0))
        else:
            canvas.alpha_composite(rgba, (int(bounds["x"]), int(bounds["y"])))
    return canvas


def render_preview(
    rig: dict, parts_dir: Path, out_path: Path, tilt_degrees: float = 10.0
) -> Path:
    """傾げ -tilt / 正面（マーカー付き）/ 傾げ +tilt の 3 枚並びプレビューを生成する。"""
    canvas_w = int(rig["canvasWidth"])
    canvas_h = int(rig["canvasHeight"])

    center_panel = _composite_panel(rig, parts_dir, tilt_degrees=0.0)
    draw = ImageDraw.Draw(center_panel)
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

    sheet = Image.new("RGBA", (canvas_w * 3, canvas_h), (240, 240, 240, 255))
    sheet.alpha_composite(
        _composite_panel(rig, parts_dir, tilt_degrees=-tilt_degrees), (0, 0)
    )
    sheet.alpha_composite(center_panel, (canvas_w, 0))
    sheet.alpha_composite(
        _composite_panel(rig, parts_dir, tilt_degrees=tilt_degrees),
        (canvas_w * 2, 0),
    )
    sheet_draw = ImageDraw.Draw(sheet)
    sheet_draw.text((8, 8), f"tilt -{tilt_degrees:g}deg", fill=(0, 0, 0, 255))
    sheet_draw.text((canvas_w + 8, 8), "front", fill=(0, 0, 0, 255))
    sheet_draw.text(
        (canvas_w * 2 + 8, 8), f"tilt +{tilt_degrees:g}deg", fill=(0, 0, 0, 255)
    )

    out_path.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(out_path, format="PNG")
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
        help="傾げ左右＋正面（pivot マーカー付き）の 3 枚並びプレビュー PNG の出力先",
    )
    parser.add_argument(
        "--fix-names",
        action="store_true",
        help="旧仕様のパーツ名（mouth_open 等）を現行名へ移行してから検証する",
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
    if args.fix_names:
        for msg in fix_legacy_names(args.rig, parts_dir):
            print(f"[移行] {msg}")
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
