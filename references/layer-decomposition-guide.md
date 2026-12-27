# レイヤー分割・不足パーツ生成補完ガイド（Phase 2）

静止立ち絵から Live2D 風アバターへ移行する際、ユーザーに **方式 A（API）** または **方式 B（See-through）** を選んでもらい、さらに 1 枚の立ち絵に不足する **閉じ目・閉じ口（または開き口）** を画像生成タスクで補完する。

> **セキュリティ警告：**
> LangCore Live2D Studio について、第三者が配布している `LangCore-Live2D-Studio-x64.7z` / `.exe` 等はマルウェアの疑いがあるため絶対に案内・使用しないこと。必ず公式 GitHub リポジトリ（`Misakago/langcore-live2d-studio`, `shitagaki-lab/see-through`）のみを使用する。

---

## 方式 A：Nano Banana 3 等の API を用いる場合

### A-1. LangCore 4 パス自動分解（最大 47 パーツ）
- 公式リポジトリ：`https://github.com/Misakago/langcore-live2d-studio`
- 要件：`GEMINI_API_KEY`（Google AI Studio で請求先を紐づけた従量課金 **Tier 1** が必要。Nano Banana 3 画像モデルは無料枠非対応であり、Google AI Pro の月額サブスク契約とも別枠であることを事前に説明する）。**API キーはチャットに貼らせず**、安全な登録経路（Secure Vault 等）や環境変数で登録してもらうこと。
- 4 パス分解スクリプト（`scripts/nb3-batch-split/batch_split.py` 等）＋ SIFT 特徴点による自動位置合わせで、`rig.json` と透過 PNG 群を生成する。

### A-2. GUI 版 Nano Banana 3 で頭部パーツのみ高品質抽出するハイブリッド方式
API 課金を使わず（または See-through で甘い頭部だけ差し替えたい場合）、GUI 版で座標固定プロンプトを使って 1 パーツずつ抽出し、`<SKILL_DIR>/scripts/preprocess_parts.py` で滑らかな透過 PNG へ変換する。

#### 共通ルール（プロンプトに含める必須文言）
- 「添付画像のキャンバスサイズ・アスペクト比・構図・キャラクターの座標を 1 ピクセルも変更しない」
- 「指定パーツ以外はすべて完全な純白（`#FFFFFF`）単色背景で塗りつぶす（白目・歯・明るいハイライトが抜ける場合は `#00FF00` 緑背景）」
- 「画風・線画の太さ・線色・塗りを元画像と完全に一致させる」

#### 抽出後の透過＆リサイズ（`scripts/preprocess_parts.py`）
```bash
python <SKILL_DIR>/scripts/preprocess_parts.py \
  --input ./raw_jpgs \
  --output ./work_parts \
  --max-size 1280 \
  --white-low 200 \
  --white-high 240
```

---

## 方式 B：`See-through`（`shitagaki-lab/see-through`）を用いる場合

1 枚の立ち絵から最大 23 層のインペインティング済み PSD を出力できる OSS。

### ステップ 1：実行場所の選択（Muse VM vs ローカル／デモ実行）

#### B-1. Muse VM で実行できるか事前確認
```bash
nvidia-smi || echo "NO_GPU"
free -h
df -h .
```
- **実行目安：** 1280 解像度で bf16 約 12〜16GB VRAM、`--group_offload` で約 10GB VRAM、NF4 量子化／Block Swap で約 8GB VRAM。
- **GPU が無い／VRAM 8GB 未満の場合：** Muse VM 上での実行は現実的ではないため、事実を伝えて **B-2（オンラインデモ）または B-3（ローカル PC 実行）** を案内する。

#### B-2. オンラインデモで実行する（Muse のブラウザ、またはユーザー自身）
オンラインデモへ渡す入力画像は、デモ側の処理が安定しやすい「白背景・正方形」に整えたものを用意すると失敗が少ない（透過 PNG の原本は保持し、後工程では透過のまま扱う）。外部デモへ立ち絵画像を送信する点は事前に明示して了承を得ること。

**オンラインデモ（GPU 不要・1 日 1〜2 回程度）：**
- Hugging Face Space: `https://huggingface.co/spaces/24yearsold/see-through-demo`
- ModelScope Demo: `https://modelscope.cn/studios/ljsabc/See-Through`

#### B-3. ユーザーがローカル PC で実行する手順
ローカル実行では、元の立ち絵が透過 PNG なら白背景へ変換せず透過のまま入力してよい。

**ローカル PC（Windows PowerShell / NVIDIA GPU 8GB〜16GB+）：**
```powershell
git clone https://github.com/shitagaki-lab/see-through.git
cd see-through

# 仮想環境作成（PowerShell 実行ポリシー回避＆UTF-8 モード必須）
python -m venv .venv
Set-ExecutionPolicy -ExecutionPolicy RemoteSigned -Scope Process
.\.venv\Scripts\Activate.ps1
$env:PYTHONUTF8=1
python -m pip install --upgrade pip

# PyTorch (CUDA 12.8 推奨) と依存パッケージ
pip install torch==2.8.0+cu128 torchvision==0.23.0+cu128 torchaudio==2.8.0+cu128 --index-url https://download.pytorch.org/whl/cu128
pip install -r requirements.txt

# Windows では symlink の代わりに assets をコピー
Copy-Item -Recurse -Force common\assets assets
```

**推論コマンド（VRAM 別）：**
```powershell
# VRAM 16GB 以上（標準 bf16）
python inference/scripts/inference_psd.py --srcp path\to\character.png --save_to_psd

# VRAM 12GB 目安（group offload）
python inference/scripts/inference_psd.py --srcp path\to\character.png --save_to_psd --group_offload

# VRAM 8GB 目安（Block Swap または NF4 量子化）
python inference/scripts/inference_psd_blockswap.py --srcp path\to\character.png --save_to_psd
# または pip install -r requirements-inference-bnb.txt の後:
# python inference/scripts/inference_psd_quantized.py --srcp path\to\character.png --save_to_psd --resolution 1024
```
出力は `workspace/layerdiff_output/` に `.psd` として保存される。

### ステップ 2：Muse VM 上での自動後処理（左右分割・`rig.json` 生成）
ユーザーが `.psd` またはパーツ PNG 群をアップロードしたら、**Muse VM 上で本スキルのスクリプトを実行**する。

```bash
python <SKILL_DIR>/scripts/build_rig.py \
  --psd uploaded_character.psd \
  --output ./out_model \
  --model-name <char_id> \
  --src-prefix ./characters/<char_id>/parts \
  --write-character-json
```

---

## ステップ 2-1：中央飾りの二分割チェック（必須）

分割結果に、**中心線を跨ぐ一体物が左右レイヤーに半分ずつ入っている**ケースがあります（実例：首元の星が `headwear_R/L` に半分ずつ入り、揺れで分かれた）。以下を確認してください。

- 首飾り・ブローチ・チョーカー中央飾り・リボンの結び目・中央の髪飾り等は、左右分割せず**単一パーツ**として切り出し直す。
- 追従先を決める：頭の動きに付くもの（髪飾り等）は頭側、首・体に付くもの（首飾り・チョーカー・ブローチ等）は体・首側。判断表は `references/webgl2-rigging-and-expressions.md` を参照。
- `scripts/validate_rig.py` は左右ペアの bounds が中心付近で接している場合に「中央飾りの二分割の可能性」を警告します。`--preview` の傾げ左右プレビューでも、傾けたときに飾りが分かれないか目視確認してください。
- 既存の承認済みパーツを流用する場合も、このチェックは省略しないでください。

## ステップ 2-2：旧仕様パーツ名の移行表

古い rig やパーツ群を流用する場合、以下の旧名が残っていることがあります。`scripts/validate_rig.py --fix-names` で自動移行できるものは移行し、できないものは手動で直してください。

| 旧名 | 現行名 | 自動移行 |
| --- | --- | --- |
| `mouth_open` | `mouth_lip_open` | 可（id / src / ファイル名） |
| `mouth_close` | `mouth_closed` | 可 |
| `eye_R_close` / `eye_L_close` | `eye_R_closed` / `eye_L_closed` | 可 |
| `eyewear` | `glasses` | 可 |
| `eye_close`（左右 1 枚） | `eye_R_closed` / `eye_L_closed` | 不可（左右分割が必要） |
| `mouth` | `mouth_lip_open` または `mouth_closed` | 不可（開き口か閉じ口かの判定が必要。`build_rig.py --mouth-state` 参照） |

---

## ステップ 3：不足パーツ（閉じ目・閉じ口／開き口）の画像生成補完フロー（必須）

1 枚の立ち絵では「目を閉じた状態」と「元絵とは反対の口状態」が存在しないため、See-through 等の出力だけでは瞬きやリップシンクが不完全になる。**コードによる単純な曲線描画ではなく、画像生成（編集）タスクで元絵を観察して補完する**のが最も自然で高品質になる。

不足パーツには、必須の閉じ目・口のほかに、任意の**笑顔の∩目（`eye_smile_R` / `eye_smile_L`）**があります（後述 3-3）。生成パーツはどれも、**顔に当てた実寸の比較プレビューで承認を得てから**組み込んでください。生成直後の大きさのまま組み込むと、顔に対して大きすぎる・位置がずれる事故が起きます（実例：笑顔の目と母音口パーツの両方で発生）。

### 3-1. 不足パーツの判定ルール
- **`eye_close`（閉じ目）：** ほぼ確実に不足するため原則生成する。
- **口パーツの判定：**
  - 元の立ち絵が **開き口** の場合 → 既存 `mouth` を `mouth_lip_open` として登録し、**`mouth_closed`（閉じ口）** を生成する。
  - 元の立ち絵が **閉じ口** の場合 → 既存 `mouth` を `mouth_closed` として登録し、**`mouth_lip_open`（開き口）** を生成する。

### 3-2. 画像生成（編集）による作成手順
1. 元の立ち絵（または顔領域のアップ）を入力画像として、画像生成・編集タスクで **「画風・線色・線幅・顔の位置座標・髪型を一切変えず、両目を自然に閉じて口を閉じた（または開けた）顔」** を生成する。
   - **観察ポイント：** 元の立ち絵の上まつ毛の色・目尻の跳ね方・二重ライン・唇の輪郭色・下唇の影を忠実に再現させる。
2. 生成された顔画像と元の顔ベース（`face_base`）の差分、または単色背景抽出により、**閉じ目ライン（左右分割して `eye_R_closed` / `eye_L_closed`）** と **口パーツ（`mouth_closed` または `mouth_lip_open`）** を透過 PNG として切り出す。
3. **閉じ目の縦位置合わせ（重要）：**
   - `eye_R_closed` / `eye_L_closed` の配置位置（`bounds.y`）は目の上下中央ではなく、**元の立ち絵の下瞼の高さ（虹彩の下端が接していた位置）に下端合わせ**する。これにより瞬きしたときに目が上に浮いて見える違和感を防げる。
4. **比較プレビュー確認ゲート：**
   - 補完したパーツを `rig.json` へ組み込んだ状態で、**「左：開いた顔 / 右：補完した閉じた顔（＋開き口）」の比較プレビュー画像** を出力してユーザーへ提示する。
   - ユーザーから OK が出てから Phase 3 の WebGL2 組み込みへ進む。

### 3-3. 笑顔の∩目（`eye_smile_R/L`、任意）の生成補完

笑顔時に目が∩型の弧になる表現が欲しい場合、任意パーツとして生成します。

1. **生成：** 元の立ち絵の顔領域を観察した画像生成（編集）タスクで、画風・まつ毛の色と太さを合わせた∩型の閉じ目を生成し、左右パーツとして切り出す。
2. **大きさ合わせ（重要）：** 生成直後は大きすぎることが多いため、**既存の閉じ目（`eye_*_closed`）と同じ幅・同じライン（下瞼の高さ）**に合わせて縮小・配置する。開いた目ではなく閉じ目に合わせるのが目安です。
3. **比較プレビュー確認ゲート：** 「通常の目 / 笑顔の目」「閉じ目 / 笑顔の目」を顔に当てた比較プレビューを提示し、大きさと位置の OK を得てから組み込む。
4. **組み込みと適用範囲：** 虹彩が縦に潰れてフェードし、まつ毛が弧に変形しながら∩目へ滑らかに切り替わる方式にする。適用の初期値は **`happy` のみ**とし、`excited` は目を大きく見開く形、`shy` には∩目を付けない（既定の照れ `shy_cute_wide` は目を開いて虹彩を見せる形。全てのポジティブ表情に∩目を付けると、表情の違いが消えてしまいます）。キャラごとの好みは設定として保存する（`references/webgl2-rigging-and-expressions.md` 参照）。
