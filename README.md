# muse-avatar-chat-space

全身立ち絵 1 枚から、**Muse** 上で動く音声会話・表情変化・Live2D 風アニメーション対応のチャットスペースを構築するための **Agent Skill (`SKILL.md`)** と **補助スクリプト集** です。  
Android・iPhone（iOS）両方のスマートフォン縦画面および PC ブラウザに対応しています。

> [!IMPORTANT]
> **実機確認の範囲について:** サンプルキャラクター（mochi）のスペースで実機確認済みなのは **Android** です。iOS / PC 向けの対策（自動再生アンロック、入力欄 16px、Canvas2D フォールバック等）は設計・仕様として組み込んでいますが、実機での確認はまだ十分ではありません。試した端末での結果は Issue で教えていただけると助かります。  
1 枚の立ち絵に不足しがちな「閉じ目」「閉じ口（または開き口）」も、スキル内の手順で元絵を観察した生成補完＋比較プレビュー確認まで自動案内します。

> [!NOTE]
> 足りない箇所、改善したい箇所はMuseにお願いしてみてください。

## デモ（動作例）

全身立ち絵から構築した会話アバタースペースのかわいい動作イメージです。

<p align="center">
  <img width="260" alt="mochi-1" src="https://github.com/user-attachments/assets/935c8a1e-ea40-420e-bf1c-c31dc3ea7aa3" />
  <img width="260" alt="mochi-2" src="https://github.com/user-attachments/assets/d60cf42c-b699-42f6-8d96-5b87ef966c22" />
  <img width="260" alt="mochi-3" src="https://github.com/user-attachments/assets/8e5fbeaf-1bde-45ae-8328-c672a1882869" />
</p>

## できること

1. **環境調査・背景設定・TTS 5 候補オーディション・常駐化（Phase 0）**
   - すでに Muse 環境に TTS がある場合は既存環境をそのまま再利用（再インストール・モデル破壊を防止）。既存キャラの声・承認済みパーツ・背景も棚卸しして流用し、声オーディションやレイヤー分割をやり直しません。
   - VM 入れ替えで TTS サーバーが消えても、VM プロセスとは独立した見張り（定期タスク／hook 等）と開封時自動復旧で起こし直します。
   - 未導入の場合は **Irodori-TTS** または **Chibi-TTS**（実験的候補。5 候補オーディションは Irodori-TTS 前提）等の導入を案内します。
   - 新規ボイス作成時は、特徴の異なる **5 候補を一括生成して聴き比べ**、気に入った声を選んで確定できます。
   - 背景画像は **ユーザーアップロード / 立ち絵に合わせた自動生成 / 単色・グラデーション** から選択可能です。
2. **まずは静止立ち絵で動くチャットスペースを構築（Phase 1）**
   - **Android・iPhone 両対応**の縦画面没入型レイアウト（キャラの上半身を大きく見せるクローズアップ構図をデフォルト採用。設定で全身表示へ切替可能）。
   - テキスト入力＋Web Speech API ハンズフリー通話モード（無操作自動 OFF 付き）＋自動読み上げ（iOS/Android Autoplay 対策・連打重なり防止・TTS 3 段階自動復旧フォールバック）。
   - 後から Live2D 風描画へ差し替えやすいモジュール分離設計。
3. **希望に応じてレイヤー分割・不足パーツ補完 → Live2D 風アバターへ移行（Phase 2〜3）**
   - **API 方式（Nano Banana 3 等）** または **See-through 方式**（Muse VM 実行 / Muse ブラウザでのオンラインデモ実行 / ローカル PC・手動デモ実行＋VM 上スクリプト後処理）を選択可能。透過 PNG 立ち絵は白背景へ変換せず透過のまま扱います。
   - 1 枚の立ち絵で不足する **閉じ目・閉じ口（または開き口）** は、元絵をよく観察した画像生成タスクで補完し、閉じ目は下瞼の高さに合わせて「開いた顔 vs 閉じた顔」の比較プレビュー確認後に組み込みます。任意で笑顔の∩目（閉じ目と同じ大きさに合わせる）も追加できます。
   - 中央飾り（首飾り・ブローチ等）の二分割チェック、旧仕様パーツ名の移行、首かしげ起点のチェックを検証スクリプトが警告します。
   - **WebGL2 描画 ＋ PC 版 Canvas2D アニメーション自動フォールバック：** PC 版 Chrome 等で WebGL2 の取得・描画に失敗した場合でも静止画に落とさず、同じ `rig.json` とパーツ PNG で瞬き・視線・揺れ・基本 10 表情（＋任意の `angry` 等）・リップシンク・タップ／なでなでがすべて動く Canvas2D レンダラへ自動切替します（WebGL2 復旧の定期再試行付き）。
   - 共通 `headPivot`（顎〜首付け根）に基づく首傾げ階層変換（FK）、元の開き口のメッシュ変形による母音（あいうえお）リップシンク（横幅上限付きで口裂け防止）、強度調整できる基本 10 表情（＋任意の `angry` 等）の文脈・タイムライン遷移、タップ／なでなで／小物着脱リアクションまで対応します。
   - 表情は強さより先に「見分け」を確保します。各表情を必須要素と禁止要素のセットで定義し、混同しやすい組（照れ／怒り／拗ね／困り／真剣／ドヤ顔）をコンタクトシートの顔アップ並びで確認します。照れの既定は目を細めない可愛い寄り（`shy_cute_wide`）です。
   - なでなでは長押しだけでなく、頭をタップして左右に指を動かす操作でも即判定します（横ドラッグ即開始・縦ドラッグは無効・離してもタップと重ならない状態遷移として定義）。
   - スペースのアイコン（キャラの顔が分かる正方形画像）と表示モード（既定は上半身、保存設定優先）は完了条件として確認し、未確認のまま「完了」と報告しません。

## ディレクトリ構成

```text
muse-avatar-chat-space/
├── README.md                                 # このファイル
├── SKILL.md                                  # Muse 用 Agent Skill 本体（Phase 0〜3 の進行手順）
├── requirements.txt                          # スクリプト用 Python 依存パッケージ
├── LICENSE                                   # CC BY-NC 4.0
├── .gitignore
├── references/
│   ├── tts-setup-guide.md                    # Irodori / Chibi-TTS 導入・5 候補オーディション・常駐化＆自動復旧指針
│   ├── space-architecture.md                 # Android/iOS 対応・アイコン化ヘッダー・上半身フレーミング・単一再生マネージャー
│   ├── layer-decomposition-guide.md          # NB3 API / See-through / 不足パーツ生成補完（下瞼合わせ）ガイド
│   ├── webgl2-rigging-and-expressions.md     # WebGL2/Canvas2D フォールバック・首傾げ FK・表情の見分け・リップシンク・タッチ仕様
│   └── verification-checklist.md             # Phase 別実機確認チェックリスト・強制失敗手順・報告ルール
├── templates/                                # 検証済み部品の雛形（流用してキャラごとに調整）
│   ├── playback-manager.ts                   # 単一再生マネージャー
│   ├── expression-timeline.ts                # 表情タグのパースと発火時刻計算
│   ├── lipsync.ts                            # 母音判定＋口メッシュ変形パラメータ（横幅上限付き）
│   ├── nade-gesture.ts                       # タップ／なでなで判定ステートマシン（横ドラッグ即判定）
│   ├── keyboard-viewport.ts                  # visualViewport で下部 UI のみ持ち上げ
│   ├── ensure-tts-server.sh                  # TTS 常駐サーバーの自動復旧スクリプト雛形
│   └── tts-serve.service.example              # systemd ユニット雛形
├── scripts/
│   ├── extract_psd.py                        # See-through 等の PSD から同サイズ透過 PNG を一括書き出し
│   ├── preprocess_parts.py                   # 白背景の滑らかな透過抜き・共通スケールリサイズ・アンカー付与/除去
│   ├── build_rig.py                          # 左右パーツ自動分割＋トリミング＋rig.json / character.json 一括生成
│   ├── trim_parts.py                         # 個別パーツの余白再トリミング＋rig.json の bounds 自動更新
│   └── validate_rig.py                       # rig.json 整合チェック＋合成プレビュー生成
└── tests/
    └── test_scripts.py                       # スクリプトの unittest（合成 PNG 使用）
```

## 使い方（Muse への導入）

1. キャラクターの**全身立ち絵**（背景透過 PNG 推奨。白背景でも可）を用意します。
2. Muse に立ち絵を添付し、このリポジトリの URL とともに次のように依頼します。
   > muse-avatar-chat-space (https://github.com/toko-okot/muse-avatar-chat-space.git) のスキルを使って、この立ち絵の会話アバタースペースを作って。キャラクター名は「〇〇」、口調は「〜」でお願い。
   *(スキルディレクトリへ直接導入する場合は `~/.agents/skills/muse-avatar-chat-space/` 等へ `git clone https://github.com/toko-okot/muse-avatar-chat-space.git` してください)*

3. Muse が以下の順に確認しながら進めてくれます。
   - **Step 1:** 既存 TTS・背景画像（アップロード / 自動生成 / 単色）の確認 → 新規ボイスの場合は **5 候補から選択** ＆ 常駐化
   - **Step 2:** まずは静止立ち絵（上半身クローズアップ構図）で動く会話スペースを作成・実機確認
   - **Step 3:** Live2D 風に移行したいか確認 → 分割方式（Nano Banana 3 API / See-through）の選択 → 不足パーツ（閉じ目・口）を生成補完＆プレビュー確認
   - **Step 4:** WebGL2 アバター＋リップシンク＋基本 10 表情（＋任意表情）＋タップ／なでなで反応の組み込み

## スクリプト単体の使い方

Python 3.10+ 環境で依存パッケージをインストールしてください。

```bash
pip install -r requirements.txt
```

### 1. PSD からレイヤー PNG を一括抽出（See-through 出力向け）
```bash
python scripts/extract_psd.py --psd path/to/character.psd --output ./parts_raw
```

### 2. 白背景パーツ画像（GUI 生成等）の滑らかな透過＆1280px リサイズ
```bash
python scripts/preprocess_parts.py --input ./raw_jpgs --output ./parts_raw --max-size 1280
```
- `eyewear` / `glasses` を含むファイル名は内側の白も透過します（`--remove-inner-keywords` で変更可。`front_hair` の白ハイライトを抜かないため `front` は既定に含めていません）。
- リサイズはセット全体で共通スケールを適用し、パーツ間の相対位置を保ちます（サイズが揃っていない入力は警告表示）。
- お絵かきソフトでの座標ズレ防止用アンカーが必要な場合は `--marker-size 4 --top-marker` を付けてください。`build_rig.py` へ渡す前に `--strip-marker` でアンカーを除去してください。

### 3. パーツ PNG 群（または PSD）から `rig.json`＋`parts/` を自動生成
```bash
# PNG フォルダから生成（左右ペアの自動分割・pivot 統一・zIndex 連番付与）
python scripts/build_rig.py \
  --input ./parts_raw \
  --output ./out_model \
  --model-name mychar \
  --src-prefix ./characters/mychar/parts \
  --write-character-json

# PSD を直接渡してワンショット生成することも可能
python scripts/build_rig.py \
  --psd path/to/character.psd \
  --output ./out_model \
  --model-name mychar
```

パーツサイズ不一致・不足パーツ・未知ファイル・左右分割の切断線接触は警告表示されます。`--strict`（サイズ不一致をエラー化）、`--split-x`（切断位置調整）、`--mouth-state open|closed`（`mouth.png` の登録先）、`--accent` / `--license` / `--creator-name`（character.json 用。ライセンスは未指定なら書かれません）が使えます。

### 4. 手直ししたパーツの余白トリミング＆`rig.json` の `bounds` 自動更新
```bash
python scripts/trim_parts.py \
  --rig ./out_model/rig.json \
  --parts-dir ./out_model/parts \
  --targets eye_R_lashes_lower eye_L_lashes_lower
```

`--dry-run` で変更内容だけを先に確認できます。

### 5. rig.json の整合チェック＆合成プレビュー

```bash
python scripts/validate_rig.py \
  --rig ./out_model/rig.json \
  --preview ./out_model/preview.png
```

必須フィールド・パーツファイル存在・bounds・pivot・id/zIndex 重複・必須パーツ不足に加え、旧仕様パーツ名、中央飾りの二分割の可能性、`headPivot` が口より上にある場合を警告します。プレビューは傾げ左右＋正面（pivot マーカー付き）の 3 枚並びで、中央飾り・チョーカー・首の継ぎ目も確認できます。旧名は `--fix-names` で自動移行できます（`mouth_open` → `mouth_lip_open` 等）。

なお `templates/ensure-tts-server.sh` は、リポジトリへの push で実行権限が引き継がれないため、コピー後に `chmod +x` が必要です。

### スクリプトのテスト

```bash
python -m unittest discover -s tests -v
```

## セキュリティ・ライセンス上の注意

- 外部ツールとして **LangCore Live2D Studio** や **See-through** を利用する場合は、必ず公式 GitHub リポジトリのみを利用してください。第三者が配布している非公式 Windows インストーラー（`LangCore-Live2D-Studio-x64.7z` / `.exe` 等）はマルウェアの疑いがあるため絶対にダウンロード・実行しないでください。
- 外部 OSS（`Misakago/langcore-live2d-studio` の AGPL-3.0、`shitagaki-lab/see-through` 等）のライセンス条件は、公開・再配布を行う場合に各リポジトリの `LICENSE` を確認してください。

## 使用技術・関連リポジトリ

本スキルおよびスクリプトは、以下の技術・オープンソースプロジェクトを活用（または連携）しています。

### レイヤー分割・Live2D 風描画
- **[LangCore Live2D Studio](https://github.com/Misakago/langcore-live2d-studio)** (`AGPL-3.0-only`) — 4 パス自動分解・`rig.json` 仕様・WebGL2 2.5D アバター描画のベース
- **[banana-live2d-player](https://github.com/banana-live2d/banana-live2d-player)** — LangCore が採用する WebGL2 / Physics3 描画・物理演算エンジン
- **[See-through](https://github.com/shitagaki-lab/see-through)** (SIGGRAPH 2026) — 単一アニメ画像からのレイヤー分解・PSD 出力
  - オンラインデモ: [Hugging Face Space](https://huggingface.co/spaces/24yearsold/see-through-demo) / [ModelScope Demo](https://modelscope.cn/studios/ljsabc/See-Through)

### 音声合成（TTS）・音声認識・Web 技術
- **[Irodori-TTS](https://github.com/Aratako/Irodori-TTS)**（`MIT License`）— テキスト制御 TTS 本体・モデル
- **[irodori-cpu](https://github.com/nyosegawa/irodori-cpu)**（`Apache-2.0`）— CPU のみで高速動作する Irodori-TTS ランタイム（PDD4 等に対応）
- **Chibi-TTS** — 導入候補として案内（本スキルでは導入手順未整備の実験的候補）
- **Web Audio API**（`AudioContext` / `AnalyserNode` / `DelayNode`）— 音声駆動リップシンク・遅延同期
- **Web Speech API**（`SpeechRecognition`）— ブラウザ音声入力・ハンズフリー通話モード
- **WebGL2 / Canvas2D** — 軽量アバター描画・ステンシルクリッピング（PC 版等で WebGL2 失敗時は Canvas2D アニメーションへ自動フォールバック）

### Python スクリプト依存ライブラリ
- `Pillow` / `NumPy` / `OpenCV` (`opencv-python-headless`。GUI 不要で VM 環境でも導入しやすいため headless 版を使用) / `psd-tools`

## フィードバック

不具合や「この端末では動いた／動かなかった」という報告は GitHub Issue へお願いします。その際、以下を書いていただけると切り分けが速くなります。

- 端末・OS・ブラウザ（例：Android / Chrome、iPhone / Safari、PC / Chrome）
- どの Phase で起きたか（Phase 1 の静止立ち絵か、Phase 3 の Live2D 風か）
- 症状と再現手順
- あれば `[tts-timing]` / `[expression]` ログの抜粋（個人情報は伏せてください）

## ライセンス

- 本リポジトリ内のスキル定義・ドキュメント・Python スクリプトは **[CC BY-NC 4.0](./LICENSE)**（表示 - 非営利）で提供します。**商用利用は不可**です。
- `README.md` 内のデモ GIF に写っているサンプルキャラクター画像（`mochi`）は本ライセンスの対象外です（権利は作者に帰属します）。
- 外部ツール・リポジトリ（LangCore Live2D Studio、See-through、各 TTS 等）は、それぞれの公式ライセンスに従ってください。
