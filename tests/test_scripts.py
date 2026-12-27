#!/usr/bin/env python3
"""scripts/ の unittest（合成 PNG を使用、pytest 不要）。

実行: python -m unittest discover -s tests -v
"""

from __future__ import annotations

import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

import numpy as np
from PIL import Image

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

import build_rig  # noqa: E402
import preprocess_parts  # noqa: E402
import trim_parts  # noqa: E402
import validate_rig  # noqa: E402

CANVAS = 200


def save_part(directory: Path, name: str, box, color=(200, 100, 100, 255), size=CANVAS):
    """同サイズキャンバスの指定矩形だけ不透明な PNG を保存する。"""
    arr = np.zeros((size, size, 4), dtype=np.uint8)
    x0, y0, x1, y1 = box
    arr[y0:y1, x0:x1] = color
    Image.fromarray(arr, mode="RGBA").save(directory / f"{name}.png")


def make_basic_parts(directory: Path) -> None:
    save_part(directory, "face_base", (60, 30, 140, 110), (255, 220, 200, 255))
    # eyewhite は左右ペア（画面左=_R、画面右=_L）
    arr = np.zeros((CANVAS, CANVAS, 4), dtype=np.uint8)
    arr[55:70, 70:90] = (255, 255, 255, 255)
    arr[55:70, 110:130] = (255, 255, 255, 255)
    Image.fromarray(arr, mode="RGBA").save(directory / "eyewhite.png")
    arr = np.zeros((CANVAS, CANVAS, 4), dtype=np.uint8)
    arr[57:68, 76:84] = (80, 50, 30, 255)
    arr[57:68, 116:124] = (80, 50, 30, 255)
    Image.fromarray(arr, mode="RGBA").save(directory / "irides.png")
    arr = np.zeros((CANVAS, CANVAS, 4), dtype=np.uint8)
    arr[68:70, 70:90] = (50, 30, 20, 255)
    arr[68:70, 110:130] = (50, 30, 20, 255)
    Image.fromarray(arr, mode="RGBA").save(directory / "eye_close.png")
    save_part(directory, "mouth", (92, 90, 108, 96), (180, 80, 80, 255))
    save_part(directory, "glasses", (65, 50, 135, 75), (60, 60, 60, 128))


class BuildRigTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.parts_in = self.base / "in"
        self.parts_in.mkdir()
        make_basic_parts(self.parts_in)
        self.out = self.base / "out"

    def run_build(self, **kwargs):
        buf = io.StringIO()
        with redirect_stdout(buf):
            rig_path = build_rig.build_rig(
                input_dir=self.parts_in,
                output_dir=self.out,
                model_name="testchar",
                display_name="テスト",
                src_prefix="./characters/testchar/parts",
                **kwargs,
            )
        rig = json.loads(rig_path.read_text(encoding="utf-8"))
        return rig, buf.getvalue()

    def test_pair_split_and_pivot_unification(self):
        rig, _ = self.run_build()
        parts = {p["id"]: p for p in rig["parts"]}
        # 画面左が _R、画面右が _L
        self.assertLess(parts["eye_R_sclera"]["bounds"]["x"], CANVAS // 2)
        self.assertGreaterEqual(parts["eye_L_sclera"]["bounds"]["x"], CANVAS // 2)
        # 目パーツの pivot が eyeRCenter / eyeLCenter に統一される
        self.assertEqual(parts["eye_R_iris"]["pivot"], rig["eyeRCenter"])
        self.assertEqual(parts["eye_R_closed"]["pivot"], rig["eyeRCenter"])
        self.assertEqual(parts["eye_L_iris"]["pivot"], rig["eyeLCenter"])
        # メガネは group=face、pivot は両目の中間
        self.assertEqual(parts["glasses"]["group"], "face")
        self.assertAlmostEqual(
            parts["glasses"]["pivot"][0],
            (rig["eyeRCenter"][0] + rig["eyeLCenter"][0]) / 2,
        )
        # zIndex は重複なし
        zs = [p["zIndex"] for p in rig["parts"]]
        self.assertEqual(len(zs), len(set(zs)))

    def test_mouth_state_default_closed_with_warning(self):
        rig, output = self.run_build()
        ids = [p["id"] for p in rig["parts"]]
        self.assertIn("mouth_closed", ids)
        self.assertNotIn("mouth_lip_open", ids)
        self.assertIn("--mouth-state", output)

    def test_mouth_state_open(self):
        rig, _ = self.run_build(mouth_state="open")
        ids = [p["id"] for p in rig["parts"]]
        self.assertIn("mouth_lip_open", ids)
        self.assertNotIn("mouth_closed", ids)

    def test_size_mismatch_warns_and_strict_errors(self):
        save_part(self.parts_in, "nose", (95, 75, 105, 85), size=100)
        _, output = self.run_build()
        self.assertIn("サイズ不一致", output)
        with self.assertRaises(ValueError):
            self.run_build(strict=True)

    def test_unknown_and_missing_report(self):
        save_part(self.parts_in, "mystery_part", (10, 10, 30, 30))
        _, output = self.run_build()
        self.assertIn("未知ファイル", output)
        self.assertIn("mystery_part.png", output)
        self.assertIn("不足", output)

    def test_split_line_warning_and_split_x(self):
        # 中央を跨ぐ eyebrow（切断線に触れる）
        save_part(self.parts_in, "eyebrow", (80, 45, 120, 50))
        _, output = self.run_build()
        self.assertIn("切断線", output)
        # split_x をずらしても動作する
        rig, _ = self.run_build(split_x=95)
        parts = {p["id"]: p for p in rig["parts"]}
        self.assertIn("brow_R", parts)
        self.assertIn("brow_L", parts)

    def test_character_json_no_default_license(self):
        self.run_build(emit_character_json=True)
        data = json.loads((self.out / "character.json").read_text(encoding="utf-8"))
        self.assertNotIn("license", data)
        self.assertEqual(data["creator"]["name"], "")
        self.run_build(
            emit_character_json=True,
            license_name="CC-BY-4.0",
            creator_name="someone",
            accent="#112233",
        )
        data = json.loads((self.out / "character.json").read_text(encoding="utf-8"))
        self.assertEqual(data["license"], "CC-BY-4.0")
        self.assertEqual(data["creator"]["name"], "someone")
        self.assertEqual(data["accent"], "#112233")


class PreprocessTest(unittest.TestCase):
    def test_front_hair_inner_white_kept(self):
        # 白背景 + 中央に色の輪 + 内側の白（ハイライト想定）
        arr = np.full((100, 100, 4), 255, dtype=np.uint8)
        arr[20:80, 20:80] = (120, 80, 60, 255)
        arr[40:60, 40:60] = (255, 255, 255, 255)
        out = preprocess_parts.make_bg_transparent_smooth(
            arr, remove_inner_white=False
        )
        self.assertEqual(out[0, 0, 3], 0)  # 外周の白は透過
        self.assertEqual(out[50, 50, 3], 255)  # 内側の白は残る
        out_inner = preprocess_parts.make_bg_transparent_smooth(
            arr, remove_inner_white=True
        )
        self.assertEqual(out_inner[50, 50, 3], 0)  # 全白透過では抜ける

    def test_default_keywords_exclude_front(self):
        import inspect

        src = inspect.getsource(preprocess_parts.parse_args)
        self.assertIn('"eyewear", "glasses"', src)
        self.assertNotIn('"glasses", "front"', src)

    def test_strip_marker(self):
        arr = np.zeros((50, 50, 4), dtype=np.uint8)
        arr[10:40, 10:40] = (200, 100, 100, 255)
        img = preprocess_parts.add_anchor_marker(
            Image.fromarray(arr, mode="RGBA"), size=4, add_top=True
        )
        marked = np.array(img)
        self.assertEqual(tuple(marked[49, 49]), (0, 255, 0, 255))
        stripped = preprocess_parts.strip_anchor_marker(marked)
        self.assertEqual(stripped[49, 49, 3], 0)
        self.assertEqual(stripped[0, 0, 3], 0)
        self.assertEqual(stripped[25, 25, 3], 255)


class TrimPartsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.parts = self.base / "parts"
        self.parts.mkdir()
        arr = np.zeros((50, 50, 4), dtype=np.uint8)
        arr[10:30, 5:25] = (200, 100, 100, 255)
        Image.fromarray(arr, mode="RGBA").save(self.parts / "face_base.png")
        self.rig_path = self.base / "rig.json"
        rig = {
            "canvasWidth": 200,
            "canvasHeight": 200,
            "headPivot": [0.5, 0.3],
            "parts": [
                {
                    "id": "face_base",
                    "group": "head",
                    "zIndex": 0,
                    "pivot": [0.5, 0.3],
                    "bounds": {"x": 60, "y": 30, "w": 50, "h": 50},
                }
            ],
        }
        self.rig_path.write_text(json.dumps(rig), encoding="utf-8")

    def test_trim_roundtrip(self):
        with redirect_stdout(io.StringIO()):
            trim_parts.trim_parts(self.rig_path, self.parts)
        rig = json.loads(self.rig_path.read_text(encoding="utf-8"))
        self.assertEqual(
            rig["parts"][0]["bounds"], {"x": 65, "y": 40, "w": 20, "h": 20}
        )
        with Image.open(self.parts / "face_base.png") as im:
            self.assertEqual(im.size, (20, 20))

    def test_dry_run_changes_nothing(self):
        before_rig = self.rig_path.read_text(encoding="utf-8")
        with redirect_stdout(io.StringIO()):
            trim_parts.trim_parts(self.rig_path, self.parts, dry_run=True)
        self.assertEqual(self.rig_path.read_text(encoding="utf-8"), before_rig)
        with Image.open(self.parts / "face_base.png") as im:
            self.assertEqual(im.size, (50, 50))

    def test_bounds_size_mismatch_skipped(self):
        rig = json.loads(self.rig_path.read_text(encoding="utf-8"))
        rig["parts"][0]["bounds"]["w"] = 999
        self.rig_path.write_text(json.dumps(rig), encoding="utf-8")
        buf = io.StringIO()
        with redirect_stdout(buf):
            trim_parts.trim_parts(self.rig_path, self.parts)
        self.assertIn("一致しません", buf.getvalue())
        with Image.open(self.parts / "face_base.png") as im:
            self.assertEqual(im.size, (50, 50))


class ValidateRigTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        parts_in = self.base / "in"
        parts_in.mkdir()
        make_basic_parts(parts_in)
        save_part(parts_in, "mouth_open", (90, 88, 110, 100), (150, 60, 60, 255))
        self.out = self.base / "out"
        with redirect_stdout(io.StringIO()):
            self.rig_path = build_rig.build_rig(
                input_dir=parts_in,
                output_dir=self.out,
                model_name="testchar",
                display_name="テスト",
                src_prefix="./characters/testchar/parts",
            )

    def test_valid_rig_passes(self):
        errors, warnings, rig = validate_rig.validate_rig(self.rig_path)
        self.assertEqual(errors, [])
        self.assertIsNotNone(rig)

    def test_missing_file_is_error(self):
        (self.out / "parts" / "face_base.png").unlink()
        errors, _, _ = validate_rig.validate_rig(self.rig_path)
        self.assertTrue(any("face_base" in e for e in errors))

    def test_duplicate_id_and_zindex(self):
        rig = json.loads(self.rig_path.read_text(encoding="utf-8"))
        rig["parts"].append(dict(rig["parts"][0]))
        self.rig_path.write_text(json.dumps(rig), encoding="utf-8")
        errors, warnings, _ = validate_rig.validate_rig(self.rig_path)
        self.assertTrue(any("重複" in e for e in errors))
        self.assertTrue(any("zIndex" in w for w in warnings))

    def test_missing_essential_warns(self):
        rig = json.loads(self.rig_path.read_text(encoding="utf-8"))
        rig["parts"] = [p for p in rig["parts"] if p["id"] != "mouth_lip_open"]
        self.rig_path.write_text(json.dumps(rig), encoding="utf-8")
        errors, warnings, _ = validate_rig.validate_rig(self.rig_path)
        self.assertEqual(errors, [])
        self.assertTrue(any("mouth_lip_open" in w for w in warnings))

    def test_preview_generated(self):
        errors, _, rig = validate_rig.validate_rig(self.rig_path)
        self.assertEqual(errors, [])
        preview = self.base / "preview.png"
        validate_rig.render_preview(rig, self.out / "parts", preview)
        self.assertTrue(preview.is_file())
        with Image.open(preview) as im:
            # 傾げ左右＋正面の 3 枚並び
            self.assertEqual(im.size, (CANVAS * 3, CANVAS))

    def _rewrite_rig(self, mutate):
        rig = json.loads(self.rig_path.read_text(encoding="utf-8"))
        mutate(rig)
        self.rig_path.write_text(json.dumps(rig), encoding="utf-8")
        return rig

    def test_legacy_name_warns_and_fix_names_migrates(self):
        # mouth_lip_open を旧名 mouth_open へ戻し、ファイルも旧名にする
        def to_legacy(rig):
            for p in rig["parts"]:
                if p["id"] == "mouth_lip_open":
                    p["id"] = "mouth_open"
                    p["name"] = "mouth_open"
                    p["src"] = p["src"].replace("mouth_lip_open.png", "mouth_open.png")

        self._rewrite_rig(to_legacy)
        parts = self.out / "parts"
        (parts / "mouth_lip_open.png").rename(parts / "mouth_open.png")

        errors, warnings, _ = validate_rig.validate_rig(self.rig_path)
        self.assertTrue(any("旧仕様" in w and "mouth_open" in w for w in warnings))

        messages = validate_rig.fix_legacy_names(self.rig_path, parts)
        self.assertTrue(any("mouth_open -> mouth_lip_open" in m for m in messages))
        self.assertTrue((parts / "mouth_lip_open.png").is_file())
        self.assertFalse((parts / "mouth_open.png").exists())
        rig = json.loads(self.rig_path.read_text(encoding="utf-8"))
        ids = [p["id"] for p in rig["parts"]]
        self.assertIn("mouth_lip_open", ids)
        self.assertNotIn("mouth_open", ids)
        # 移行後は旧名警告が消える
        _, warnings, _ = validate_rig.validate_rig(self.rig_path)
        self.assertFalse(any("旧仕様" in w for w in warnings))

    def test_fix_names_skips_when_target_exists(self):
        def add_legacy(rig):
            legacy = dict(rig["parts"][0])
            legacy["id"] = "mouth_open"
            legacy["zIndex"] = 999
            rig["parts"].append(legacy)

        self._rewrite_rig(add_legacy)
        messages = validate_rig.fix_legacy_names(
            self.rig_path, self.out / "parts"
        )
        self.assertTrue(any("スキップ" in m for m in messages))
        rig = json.loads(self.rig_path.read_text(encoding="utf-8"))
        self.assertIn("mouth_open", [p["id"] for p in rig["parts"]])

    def test_central_ornament_split_warns(self):
        # 首元の星が headwear_R/L に半分ずつ入り、中心で接している状態
        parts = self.out / "parts"
        for name, box in (
            ("headwear_R", (85, 115, 100, 130)),
            ("headwear_L", (100, 115, 115, 130)),
        ):
            arr = np.zeros((15, 15, 4), dtype=np.uint8)
            arr[:, :] = (240, 200, 60, 255)
            Image.fromarray(arr, mode="RGBA").save(parts / f"{name}.png")

        def add_pair(rig):
            for i, (pid, x) in enumerate((("headwear_R", 85), ("headwear_L", 100))):
                rig["parts"].append(
                    {
                        "id": pid,
                        "name": pid,
                        "group": "accessory",
                        "zIndex": 100 + i,
                        "pivot": [0.5, 0.6],
                        "bounds": {"x": x, "y": 115, "w": 15, "h": 15},
                        "src": f"./parts/{pid}.png",
                    }
                )

        self._rewrite_rig(add_pair)
        _, warnings, _ = validate_rig.validate_rig(self.rig_path)
        self.assertTrue(any("中央飾りの二分割" in w for w in warnings))

    def test_head_pivot_above_mouth_warns(self):
        def move_pivot(rig):
            rig["mouthCenter"] = [0.5, 0.45]
            rig["headPivot"] = [0.5, 0.45]  # 口の高さ＝起点が上すぎる
            rig["neckPivot"] = [0.5, 0.40]  # headPivot より上

        self._rewrite_rig(move_pivot)
        _, warnings, _ = validate_rig.validate_rig(self.rig_path)
        self.assertTrue(any("headPivot" in w and "mouthCenter" in w for w in warnings))
        self.assertTrue(any("neckPivot" in w for w in warnings))

    def test_head_pivot_below_mouth_ok(self):
        def move_pivot(rig):
            rig["mouthCenter"] = [0.5, 0.45]
            rig["headPivot"] = [0.5, 0.55]
            rig["neckPivot"] = [0.5, 0.58]

        self._rewrite_rig(move_pivot)
        _, warnings, _ = validate_rig.validate_rig(self.rig_path)
        self.assertFalse(any("headPivot" in w and "mouthCenter" in w for w in warnings))


if __name__ == "__main__":
    unittest.main()
