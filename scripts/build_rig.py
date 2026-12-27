#!/usr/bin/env python3
"""透過パーツ PNG 群（または See-through 出力 PSD）から WebGL2 / LangCore 互換の rig.json と parts/*.png を一括生成する。

主な自動処理:
- 左右ペアパーツ（ears, eyewhite, irides, eyelash, eye_close, eyebrow, handwear, hair_side 等）の自動左右分割（画面左=_R, 画面右=_L）
- すでに左右別ファイル（例: hair_side_R.png / hair_side_L.png）がある場合はそちらを優先
- 不透明領域（alpha > threshold）での自動トリミング＆元キャンバス座標 bounds の算出
- 目パーツの pivot を eyeRCenter / eyeLCenter へ完全統一、口パーツを mouthCenter へ統一
- メガネパーツを id="glasses", group="face", pivot=両目中心 として自動設定（2.5D視差追従）
- オプションで character.json 雛形および PACK_BASELINES 用メトリクスを出力
- パーツサイズ不一致・不足パーツ・未知ファイル・左右分割の切断線接触を警告として一覧表示
  （--strict 指定時はサイズ不一致をエラーにする）
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path

import numpy as np
from PIL import Image


def get_ordered_specs(
    lower_lash_id_mode: str = "standard", mouth_state: str = "closed"
) -> list[tuple]:
    lower_r = "eye_R_lashes_lower" if lower_lash_id_mode == "standard" else "eye_R_under_line"
    lower_l = "eye_L_lashes_lower" if lower_lash_id_mode == "standard" else "eye_L_under_line"
    # "mouth" という汎用名のファイルは、元の立ち絵の口状態に応じて
    # mouth_closed / mouth_lip_open のどちらかへ登録する（--mouth-state）。
    if mouth_state == "open":
        mouth_closed_stems = ["mouth_close", "mouth_closed"]
        mouth_open_stems = ["mouth_open", "mouth_lip_open", "mouth"]
    else:
        mouth_closed_stems = ["mouth_close", "mouth_closed", "mouth"]
        mouth_open_stems = ["mouth_open", "mouth_lip_open"]

    return [
        ("single", ["back hair", "back_hair"],            "back_hair",          "hair", 16, 14, None),
        ("single", ["tail"],                              "tail",               "accessory", 8, 12, None),
        ("single", ["wings"],                             "wings",              "accessory", 10, 10, None),
        ("single", ["footwear"],                          "footwear",           "body", 10, 8, None),
        ("single", ["legwear", "body_inner"],             "body_inner",         "body", 16, 24, None),
        ("pair",   ["handwear", "arms", "arm"],           "arm_R", "arm_L",     "body", 10, 14, None, None),
        ("single", ["bottomwear", "skirt_pleated"],       "skirt_pleated",      "body", 16, 14, None),
        ("single", ["topwear", "jacket_torso"],           "jacket_torso",       "body", 14, 12, None),
        ("single", ["neckwear"],                          "neckwear",           "accessory", 8, 8, None),
        ("single", ["neck"],                              "neck",               "body",  8,  8, None),
        ("pair",   ["ears", "ear"],                       "ear_R", "ear_L",     "head",  4,  4, None, None),
        ("pair",   ["earwear"],                           "earwear_R", "earwear_L", "accessory", 4, 4, None, None),
        ("single", ["face", "face_base"],                 "face_base",          "head", 14, 14, None),
        ("single", ["facedetail", "blush"],               "facedetail",         "face",  8,  6, "face_base"),
        ("single", ["mouth_cavity"],                      "mouth_cavity",       "face",  8,  6, None),
        ("single", ["mouth_tongue"],                      "mouth_tongue",       "face",  6,  4, "mouth_cavity"),
        ("single", ["mouth_teeth"],                       "mouth_teeth",        "face",  6,  2, "mouth_cavity"),
        ("single", mouth_closed_stems,                    "mouth_closed",    "face",  8,  4, None),
        ("single", mouth_open_stems,                      "mouth_lip_open",     "face",  8,  6, None),
        ("single", ["nose"],                              "nose",               "face",  2,  2, None),
        ("pair",   ["eyebrow", "brow"],                   "brow_R", "brow_L",   "face",  8,  2, None, None),
        ("pair",   ["eyewhite", "sclera"],                "eye_R_sclera", "eye_L_sclera", "face", 8, 4, None, None),
        ("pair",   ["irides", "iris"],                    "eye_R_iris", "eye_L_iris", "face", 6, 6, "eye_R_sclera", "eye_L_sclera"),
        ("pair",   ["eyelash_lower", "lash_lower"],       lower_r, lower_l,     "face",  1,  1, None, None),
        ("pair",   ["eyelash_upper", "eyelash", "lash"],  "eye_R_lashes_upper", "eye_L_lashes_upper", "face", 24, 10, None, None),
        ("pair",   ["eye_close", "eye_closed"],           "eye_R_closed", "eye_L_closed", "face", 8, 4, None, None),
        ("single", ["eyewear", "glasses"],                "glasses",            "face",  8,  4, None),
        ("pair",   ["hair_side", "side hair", "side_hair"], "hair_side_R", "hair_side_L", "hair", 10, 14, None, None),
        ("single", ["hair_bangs", "front hair", "front_hair"], "hair_bangs",    "hair", 14, 12, None),
        ("single", ["headwear"],                          "headwear",           "accessory", 8, 6, None),
        ("single", ["ahoge"],                             "ahoge",              "hair",  6,  6, None),
    ]


def find_image(directory: Path, stem_candidates: list[str]) -> Path | None:
    """候補リストの優先順位で最初に見つかった PNG を返す（大文字小文字無視）。"""
    files = {
        p.stem.lower(): p
        for p in directory.iterdir()
        if p.is_file() and p.suffix.lower() == ".png"
    }
    for stem in stem_candidates:
        if stem.lower() in files:
            return files[stem.lower()]
    return None


def get_alpha_bbox(arr_rgba: np.ndarray, alpha_thresh: int = 10) -> tuple[int, int, int, int] | None:
    alpha = arr_rgba[:, :, 3]
    ys, xs = np.where(alpha > alpha_thresh)
    if len(xs) == 0:
        return None
    x0, x1 = int(xs.min()), int(xs.max()) + 1
    y0, y1 = int(ys.min()), int(ys.max()) + 1
    return x0, y0, x1 - x0, y1 - y0


def calc_pivot(
    bbox: tuple[int, int, int, int],
    w: int,
    h: int,
    part_id: str,
    ahoge_root: tuple[float, float] = (0.5, 0.85),
) -> list[float]:
    x, y, bw, bh = bbox
    cx = (x + bw / 2) / w
    cy = (y + bh / 2) / h
    if part_id in {
        "back_hair", "hair_side_R", "hair_side_L", "hair_bangs",
        "skirt_pleated", "jacket_torso", "arm_R", "arm_L",
    }:
        return [cx, (y + bh * 0.08) / h]
    if part_id == "ahoge":
        rx, ry = ahoge_root
        return [(x + bw * rx) / w, (y + bh * ry) / h]
    if part_id in {"face_base", "neck"}:
        return [cx, (y + bh * 0.85) / h]
    return [cx, cy]


def save_part(
    arr_crop: np.ndarray,
    bbox: tuple[int, int, int, int],
    canvas_w: int,
    canvas_h: int,
    parts_out: Path,
    src_prefix: str,
    part_id: str,
    group: str,
    cols: int,
    rows: int,
    clip_by: str | None,
    ahoge_root: tuple[float, float],
) -> tuple[dict, list[float]]:
    x, y, bw, bh = bbox
    out_png = parts_out / f"{part_id}.png"
    Image.fromarray(arr_crop, mode="RGBA").save(out_png, format="PNG")
    entry = {
        "id": part_id,
        "name": part_id,
        "group": group,
        "zIndex": 0,
        "pivot": calc_pivot(bbox, canvas_w, canvas_h, part_id, ahoge_root=ahoge_root),
        "meshCols": cols,
        "meshRows": rows,
        "src": f"{src_prefix.rstrip('/')}/{part_id}.png",
        "bounds": {"x": x, "y": y, "w": bw, "h": bh},
        "visible": True,
        "opacity": 1,
    }
    if clip_by:
        entry["clipBy"] = clip_by
    center = [(x + bw / 2) / canvas_w, (y + bh / 2) / canvas_h]
    return entry, center


def compute_pack_baseline(parts_dir: Path) -> dict:
    pngs = list(parts_dir.glob("*.png"))
    max_dim = 0
    png_bytes = 0
    vram_mip_bytes = 0
    for p in pngs:
        png_bytes += p.stat().st_size
        with Image.open(p) as im:
            w, h = im.size
        max_dim = max(max_dim, w, h)
        vram_mip_bytes += int(w * h * 4 * (4 / 3))
    return {
        "partCount": len(pngs),
        "maxDim": max_dim,
        "pngBytes": png_bytes,
        "vramMipBytes": vram_mip_bytes,
    }


def write_character_json(
    output_dir: Path,
    model_id: str,
    display_name: str,
    part_count: int,
    has_glasses: bool,
    accent: str = "#6E554B",
    license_name: str | None = None,
    creator_name: str = "",
) -> Path:
    props = []
    if has_glasses:
        props.append(
            {
                "id": "glasses",
                "icon": "👓",
                "attach": "head",
                "label": {"ja": "メガネ", "en": "Glasses"},
                "keywords": "メガネ 眼鏡 glasses eyewear",
            }
        )
    data = {
        "schema": 1,
        "id": model_id,
        "creator": {"name": creator_name, "url": ""},
        "order": 99,
        "accent": accent,
        "assetBase": f"./characters/{model_id}",
        "rig": "rig.json",
        "avatar": {"candidates": ["avatar.png", "parts/face_base.png"], "badgeStyle": "portrait"},
        "render": {"bangsShadow": {"alpha": 0.14, "offsetY": 7.5}},
        "props": props,
        "i18n": {
            "ja": {
                "name": display_name,
                "studioTitle": f"{display_name} Studio",
                "tagline": f"{part_count}パーツ カスタムモデル",
                "featureHint": "会話アバター用カスタムモデル",
                "keywords": f"{display_name} {model_id}",
            },
            "en": {
                "name": display_name,
                "studioTitle": f"{display_name} Studio",
                "tagline": f"{part_count} Custom Parts",
                "featureHint": "Custom conversational avatar model",
                "keywords": f"{display_name} {model_id}",
            },
        },
    }
    # ライセンスは指定された場合のみ書く（他者のキャラクターへ勝手に付与しない）。
    if license_name:
        data["license"] = license_name
    path = output_dir / "character.json"
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def build_rig(
    input_dir: Path,
    output_dir: Path,
    model_name: str,
    display_name: str,
    src_prefix: str,
    alpha_thresh: int = 10,
    ahoge_root: tuple[float, float] = (0.5, 0.85),
    lower_lash_id_mode: str = "standard",
    emit_character_json: bool = False,
    strict: bool = False,
    split_x: int | None = None,
    mouth_state: str = "closed",
    accent: str = "#6E554B",
    license_name: str | None = None,
    creator_name: str = "",
) -> Path:
    if not input_dir.is_dir():
        raise FileNotFoundError(f"入力ディレクトリが見つかりません: {input_dir}")
    parts_out = output_dir / "parts"
    parts_out.mkdir(parents=True, exist_ok=True)

    ordered_specs = get_ordered_specs(
        lower_lash_id_mode=lower_lash_id_mode, mouth_state=mouth_state
    )
    parts_json: list[dict] = []
    centers: dict[str, list[float]] = {}
    canvas_w = canvas_h = None
    warnings: list[str] = []
    used_files: set[Path] = set()

    def load_arr(path: Path) -> np.ndarray:
        """PNG を読み込み、キャンバスサイズとの不一致を検出する。"""
        nonlocal canvas_w, canvas_h
        used_files.add(path)
        with Image.open(path) as im:
            arr = np.array(im.convert("RGBA"))
        h, w = arr.shape[:2]
        if canvas_w is None:
            canvas_w, canvas_h = w, h
        elif (w, h) != (canvas_w, canvas_h):
            msg = (
                f"サイズ不一致: {path.name} は {w}x{h}、キャンバスは "
                f"{canvas_w}x{canvas_h}。bounds/pivot がずれる可能性があります"
            )
            if strict:
                raise ValueError(msg + "（--strict）")
            warnings.append(msg)
        return arr

    for spec in ordered_specs:
        kind = spec[0]
        stems = spec[1]

        if kind == "single":
            _, _, part_id, group, cols, rows, clip_by = spec
            src_path = find_image(input_dir, stems)
            if not src_path:
                continue
            if src_path.stem.lower() == "mouth":
                warnings.append(
                    f"mouth.png を --mouth-state {mouth_state} として "
                    f"{part_id} に登録しました。元の口状態と違う場合は "
                    "--mouth-state を指定してください"
                )
            if True:
                arr = load_arr(src_path)
                bbox = get_alpha_bbox(arr, alpha_thresh=alpha_thresh)
                if not bbox:
                    continue
                x, y, bw, bh = bbox
                entry, center = save_part(
                    arr[y : y + bh, x : x + bw],
                    bbox,
                    canvas_w,
                    canvas_h,
                    parts_out,
                    src_prefix,
                    part_id,
                    group,
                    cols,
                    rows,
                    clip_by,
                    ahoge_root,
                )
                parts_json.append(entry)
                centers[part_id] = center
        else:
            _, _, id_r, id_l, group, cols, rows, clip_r, clip_l = spec
            path_r = find_image(input_dir, [id_r])
            path_l = find_image(input_dir, [id_l])
            if path_r or path_l:
                for p_path, pid, clip_by in [(path_r, id_r, clip_r), (path_l, id_l, clip_l)]:
                    if not p_path:
                        continue
                    if True:
                        arr = load_arr(p_path)
                        bbox = get_alpha_bbox(arr, alpha_thresh=alpha_thresh)
                        if not bbox:
                            continue
                        x, y, bw, bh = bbox
                        entry, center = save_part(
                            arr[y : y + bh, x : x + bw],
                            bbox,
                            canvas_w,
                            canvas_h,
                            parts_out,
                            src_prefix,
                            pid,
                            group,
                            cols,
                            rows,
                            clip_by,
                            ahoge_root,
                        )
                        parts_json.append(entry)
                        centers[pid] = center
                continue

            src_path = find_image(input_dir, stems)
            if not src_path:
                continue
            if True:
                arr = load_arr(src_path)
                mid_x = split_x if split_x is not None else canvas_w // 2
                if not (0 < mid_x < canvas_w):
                    raise ValueError(
                        f"--split-x は 1〜{canvas_w - 1} の範囲で指定してください: {mid_x}"
                    )
                # 切断線に不透明ピクセルが触れていると、パーツが中央で切れている疑いがある。
                cut_alpha = arr[:, max(0, mid_x - 1) : mid_x + 1, 3]
                if np.any(cut_alpha > alpha_thresh):
                    warnings.append(
                        f"左右分割の切断線 x={mid_x} に {src_path.name} の不透明ピクセルが"
                        "触れています。キャラが中央からずれている場合は --split-x で"
                        "切断位置を調整してください。首飾り・ブローチ・チョーカー"
                        "中央飾り等、中心線を跨ぐ一体物の場合は左右分割せず、"
                        "単一パーツとして切り出し直してください"
                        "（二分割すると揺れ・首傾げで分かれます）"
                    )

                # 画面左 -> _R（キャラ右）
                left_half = arr[:, :mid_x]
                bbox_r = get_alpha_bbox(left_half, alpha_thresh=alpha_thresh)
                if bbox_r:
                    xr, yr, bwr, bhr = bbox_r
                    entry_r, center_r = save_part(
                        left_half[yr : yr + bhr, xr : xr + bwr],
                        bbox_r,
                        canvas_w,
                        canvas_h,
                        parts_out,
                        src_prefix,
                        id_r,
                        group,
                        cols,
                        rows,
                        clip_r,
                        ahoge_root,
                    )
                    parts_json.append(entry_r)
                    centers[id_r] = center_r

                # 画面右 -> _L（キャラ左）
                right_half = arr[:, mid_x:]
                bbox_l = get_alpha_bbox(right_half, alpha_thresh=alpha_thresh)
                if bbox_l:
                    xl, yl, bwl, bhl = bbox_l
                    global_bbox_l = (mid_x + xl, yl, bwl, bhl)
                    entry_l, center_l = save_part(
                        right_half[yl : yl + bhl, xl : xl + bwl],
                        global_bbox_l,
                        canvas_w,
                        canvas_h,
                        parts_out,
                        src_prefix,
                        id_l,
                        group,
                        cols,
                        rows,
                        clip_l,
                        ahoge_root,
                    )
                    parts_json.append(entry_l)
                    centers[id_l] = center_l

    if canvas_w is None or not parts_json:
        raise FileNotFoundError(f"{input_dir} から有効なパーツ PNG が見つかりませんでした。")

    # 見つかった / 不足 / 未知ファイルのレポート（静かな失敗を防ぐ）。
    found_ids = [p["id"] for p in parts_json]
    all_ids: list[str] = []
    known_stems: set[str] = set()
    for spec in ordered_specs:
        known_stems.update(stem.lower() for stem in spec[1])
        if spec[0] == "single":
            all_ids.append(spec[2])
        else:
            all_ids.extend([spec[2], spec[3]])
            known_stems.update([spec[2].lower(), spec[3].lower()])
    missing_ids = [pid for pid in all_ids if pid not in found_ids]
    unknown_files = sorted(
        p.name
        for p in input_dir.iterdir()
        if p.is_file()
        and p.suffix.lower() == ".png"
        and p.stem.lower() not in known_stems
    )
    essential_ids = [
        "face_base", "eye_R_sclera", "eye_L_sclera",
        "eye_R_iris", "eye_L_iris", "mouth_closed", "mouth_lip_open",
        "eye_R_closed", "eye_L_closed",
    ]
    missing_essential = [pid for pid in essential_ids if pid not in found_ids]
    print(f"パーツレポート: 採用 {len(found_ids)} 件: {', '.join(found_ids)}")
    if missing_ids:
        print(f"  不足（任意パーツ含む）: {', '.join(missing_ids)}")
    if missing_essential:
        warnings.append(
            "必須級パーツが不足しています（瞬き・リップシンク等が不完全になります）: "
            + ", ".join(missing_essential)
        )
    if unknown_files:
        print(f"  未知ファイル（未使用）: {', '.join(unknown_files)}")
    for msg in warnings:
        print(f"[警告] {msg}")

    eye_r_center = centers.get("eye_R_sclera", [0.47, 0.18])
    eye_l_center = centers.get("eye_L_sclera", [0.53, 0.18])
    mouth_center = centers.get("mouth_closed", centers.get("mouth_lip_open", [0.5, 0.22]))
    glasses_pivot = [
        (eye_r_center[0] + eye_l_center[0]) / 2,
        (eye_r_center[1] + eye_l_center[1]) / 2,
    ]

    eye_r_ids = {
        "eye_R_sclera", "eye_R_iris", "eye_R_lashes_lower",
        "eye_R_under_line", "eye_R_lashes_upper", "eye_R_closed",
    }
    eye_l_ids = {
        "eye_L_sclera", "eye_L_iris", "eye_L_lashes_lower",
        "eye_L_under_line", "eye_L_lashes_upper", "eye_L_closed",
    }
    mouth_ids = {"mouth_cavity", "mouth_tongue", "mouth_teeth", "mouth_closed", "mouth_lip_open"}

    has_glasses = False
    for idx, p in enumerate(parts_json):
        p["zIndex"] = idx
        if p["id"] in eye_r_ids:
            p["pivot"] = eye_r_center
        elif p["id"] in eye_l_ids:
            p["pivot"] = eye_l_center
        elif p["id"] in mouth_ids:
            p["pivot"] = mouth_center
        elif p["id"] == "glasses":
            p["pivot"] = glasses_pivot
            has_glasses = True

    face_pivot = next((p["pivot"] for p in parts_json if p["id"] == "face_base"), [0.5, 0.22])
    neck_pivot = centers.get("neck", [face_pivot[0], min(1.0, face_pivot[1] + 0.025)])

    rig = {
        "modelName": model_name,
        "version": "3.0.0-custom",
        "canvasWidth": canvas_w,
        "canvasHeight": canvas_h,
        "headPivot": face_pivot,
        "neckPivot": neck_pivot,
        "eyeLCenter": eye_l_center,
        "eyeRCenter": eye_r_center,
        "mouthCenter": mouth_center,
        "parts": parts_json,
        "faceTurn": {"chinHeight": 0.98},
    }

    rig_path = output_dir / "rig.json"
    rig_path.write_text(json.dumps(rig, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"生成完了: {rig_path} ({len(parts_json)} パーツ / キャンバス {canvas_w}x{canvas_h})")

    baseline = compute_pack_baseline(parts_out)
    print(f"PACK_BASELINES 値: '{model_name}': {json.dumps(baseline)}")

    if emit_character_json:
        char_path = write_character_json(
            output_dir, model_name, display_name, len(parts_json), has_glasses,
            accent=accent, license_name=license_name, creator_name=creator_name,
        )
        print(f"キャラクター定義生成: {char_path}")

    return rig_path


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="同サイズ透過 PNG フォルダ（または PSD）から rig.json と parts/*.png を生成します。"
    )
    src_group = parser.add_mutually_exclusive_group(required=True)
    src_group.add_argument("--input", type=Path, help="同サイズ透過 PNG 群が入ったフォルダ")
    src_group.add_argument("--psd", type=Path, help="See-through 等の入力 PSD ファイル（自動展開して処理）")

    parser.add_argument("--output", type=Path, default=Path("./out_model"), help="出力先ディレクトリ")
    parser.add_argument("--model-name", type=str, default="avatar", help="モデル ID（英数字推奨）")
    parser.add_argument("--display-name", type=str, default="", help="表示名（未指定なら --model-name と同じ）")
    parser.add_argument("--src-prefix", type=str, default="", help="rig.json の src プレフィックス（既定: ./characters/<model-name>/parts）")
    parser.add_argument("--alpha-threshold", type=int, default=10, help="トリミング時の不透明判定しきい値")
    parser.add_argument(
        "--ahoge-root",
        type=float,
        nargs=2,
        default=[0.5, 0.85],
        metavar=("RX", "RY"),
        help="アホ毛 bbox 内の根元比率 (0.0-1.0)。例: 右下根元なら 0.95 0.72",
    )
    parser.add_argument(
        "--lower-lash-id-mode",
        choices=["standard", "underline"],
        default="standard",
        help="下まつ毛 ID。アーチ変形で逆反りする場合は underline（eye_*_under_line）を指定",
    )
    parser.add_argument(
        "--write-character-json",
        action="store_true",
        help="character.json の雛形も同時出力する",
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help="パーツサイズ不一致を警告ではなくエラーにする",
    )
    parser.add_argument(
        "--split-x",
        type=int,
        default=None,
        help="左右ペアパーツの切断位置 x（既定: キャンバス中央）。キャラが中央からずれている場合に指定",
    )
    parser.add_argument(
        "--mouth-state",
        choices=["open", "closed"],
        default="closed",
        help="mouth.png（汎用名）の口状態。open なら mouth_lip_open、closed なら mouth_closed へ登録（既定: closed）",
    )
    parser.add_argument("--accent", type=str, default="#6E554B", help="character.json のアクセント色")
    parser.add_argument(
        "--license",
        dest="license_name",
        type=str,
        default=None,
        help="character.json の license（未指定ならフィールド自体を省略）",
    )
    parser.add_argument(
        "--creator-name",
        type=str,
        default="",
        help="character.json の creator.name（未指定なら空）",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    display_name = args.display_name or args.model_name
    src_prefix = args.src_prefix or f"./characters/{args.model_name}/parts"

    if args.psd:
        script_dir = str(Path(__file__).resolve().parent)
        if script_dir not in sys.path:
            sys.path.insert(0, script_dir)
        from extract_psd import extract_psd

        with tempfile.TemporaryDirectory(prefix="psd_extract_") as tmp:
            tmp_dir = Path(tmp)
            extract_psd(args.psd, tmp_dir)
            build_rig(
                input_dir=tmp_dir,
                output_dir=args.output,
                model_name=args.model_name,
                display_name=display_name,
                src_prefix=src_prefix,
                alpha_thresh=args.alpha_threshold,
                ahoge_root=(args.ahoge_root[0], args.ahoge_root[1]),
                lower_lash_id_mode=args.lower_lash_id_mode,
                emit_character_json=args.write_character_json,
                strict=args.strict,
                split_x=args.split_x,
                mouth_state=args.mouth_state,
                accent=args.accent,
                license_name=args.license_name,
                creator_name=args.creator_name,
            )
    else:
        build_rig(
            input_dir=args.input,
            output_dir=args.output,
            model_name=args.model_name,
            display_name=display_name,
            src_prefix=src_prefix,
            alpha_thresh=args.alpha_threshold,
            ahoge_root=(args.ahoge_root[0], args.ahoge_root[1]),
            lower_lash_id_mode=args.lower_lash_id_mode,
            emit_character_json=args.write_character_json,
            strict=args.strict,
            split_x=args.split_x,
            mouth_state=args.mouth_state,
            accent=args.accent,
            license_name=args.license_name,
            creator_name=args.creator_name,
        )


if __name__ == "__main__":
    main()
