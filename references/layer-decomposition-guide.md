# レイヤー分割・パーツ準備ガイド（Phase 2）

静止立ち絵から Live2D 風アバターへ移行する際、ユーザーに **方式 A（API）** または **方式 B（See-through）** を選んでもらう。

> **セキュリティ警告：**
> LangCore Live2D Studio について、第三者が配布している `LangCore-Live2D-Studio-x64.7z` / `.exe` 等はマルウェアの疑いがあるため絶対に案内・使用しないこと。必ず公式 GitHub リポジトリ（`Misakago/langcore-live2d-studio`, `shitagaki-lab/see-through`）のみを使用する。

---

## 方式 A：Nano Banana 3 等の API を用いる場合

### A-1. LangCore 4 パス自動分解（最大 47 パーツ）
- 公式リポジトリ：`https://github.com/Misakago/langcore-live2d-studio`
- 要件：`GEMINI_API_KEY`（Google AI Studio で請求先を紐づけた従量課金 **Tier 1** が必要。Nano Banana 3 画像モデルは無料枠非対応であり、Google AI Pro の月額サブスク契約とも別枠であることを事前に説明する）。
- 4 パス分解スクリプト（`scripts/nb3-batch-split/batch_split.py` 等）＋ SIFT 特徴点による自動位置合わせで、`rig.json` と透過 PNG 群を生成する。

### A-2. GUI 版 Nano Banana 3 で頭部パーツのみ高品質抽出するハイブリッド方式
API 課金を使わず（または See-through で甘い頭部だけ差し替えたい場合）、GUI 版で座標固定プロンプトを使って 1 パーツずつ抽出し、`scripts/preprocess_parts.py` で滑らかな透過 PNG へ変換する。

#### 共通ルール（プロンプトに含める必須文言）
- 「添付画像のキャンバスサイズ・アスペクト比・構図・キャラクターの座標を 1 ピクセルも変更しない」
- 「指定パーツ以外はすべて完全な純白（`#FFFFFF`）単色背景で塗りつぶす（白目・歯・明るいハイライトが抜ける場合は `#00FF00` 緑背景）」
- 「画風・線画の太さ・線色・塗りを元画像と完全に一致させる」

#### 主な抽出対象パーツ
- **必須：** `face`（目・眉・口・鼻・前髪を消した影なしフラット肌ベース）、`eyewhite`（白目）、`irides`（瞳）、`eyelash`（上まつ毛＋必要なら下まつ毛）、`eye_close`（閉じ目線）、`eyebrow`（眉）、`mouth_close`（閉じ口）、`mouth_open`（開き口）、`hair_bangs`（中央前髪）
- **横向き品質アップ・任意：** `hair_side`（左右の横髪。元画像＋抽出済み前髪の 2 枚を添付して「前髪以外の中髪のみ抽出」とすると重複しにくい）、`ahoge`（アホ毛）、`glasses` / `eyewear`（メガネ）

#### 抽出後の透過＆リサイズ（`scripts/preprocess_parts.py`）
```bash
python scripts/preprocess_parts.py \
  --input ./raw_jpgs \
  --output ./work_parts \
  --max-size 1280 \
  --white-low 200 \
  --white-high 240
```
- 先に元解像度でフェザリング＋カラーデコンタミネーション透過を行い、最後に LANCZOS で 1280px へ縮小することでジャギーと白フチを抑える。
- お絵かきソフトで開いたときに透過余白が自動トリミングされて高さ 1280px が崩れる場合は `--marker-size 4 --top-marker` で角に緑アンカーを付与し、最終書き出し前に消去する。

---

## 方式 B：`See-through`（`shitagaki-lab/see-through`）を用いる場合

1 枚の立ち絵から最大 23 層のインペインティング済み PSD を出力できる OSS。

### ステップ 1：実行場所の選択（Muse VM vs ローカル実行）

#### B-1. Muse VM で実行できるか事前確認
Muse VM 上で以下を確認する：
```bash
nvidia-smi || echo "NO_GPU"
free -h
df -h .
```
- **実行目安：** 1280 解像度で bf16 約 12〜16GB VRAM、`--group_offload` で約 10GB VRAM、NF4 量子化／Block Swap で約 8GB VRAM。
- **GPU が無い／VRAM 8GB 未満の場合：** Muse VM 上での実行は現実的ではないため、ユーザーへ正直に報告し **B-2（ローカル GPU 実行、または Hugging Face ZeroGPU Space デモ）** を案内する。

#### B-2. ユーザーがローカル PC（またはオンラインデモ）で実行する手順
ユーザーへ以下の手順を案内し、生成された **`.psd`（または PNG 一式）をそのまま Muse へアップロード**してもらう。

**オンラインデモ（GPU 不要・1 日 1〜2 回程度）：**
- Hugging Face Space: `https://huggingface.co/spaces/24yearsold/see-through-demo`
- ModelScope Demo: `https://modelscope.cn/studios/ljsabc/See-Through`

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
# PSD をそのまま渡して展開＋左右自動分割＋トリミング＋rig.json 一括生成
python scripts/build_rig.py \
  --psd uploaded_character.psd \
  --output ./out_model \
  --model-name <char_id> \
  --src-prefix ./characters/<char_id>/parts \
  --write-character-json
```

> **See-through 出力の補完ポイント：**
> See-through の 23 層出力には `eye_close`（閉じ目）や `mouth_open`（開き口）が含まれない場合がある。未同梱の場合は、ユーザーに「①まずは既存パーツだけで組み込む（簡易開閉）、②GUI 画像生成やペイントソフトで `eye_close.png` / `mouth_open.png` / `hair_side.png` だけ追加して差し替える」の選択肢を提示する。
