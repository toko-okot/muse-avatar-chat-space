# Muse フルスタック・チャットスペース設計仕様（Android・iPhone 両対応）

## 1. 基本アーキテクチャ

- **基盤：** Muse フルスタック・スペース（TypeScript / React / サーバーアクション / SQLite＋Drizzle ORM 等）。
- **専用会話履歴・設定保存：** スペース独自のテーブルで会話履歴・設定（背景画像、背景ぼかし、表示サイズ `"bust" | "full"`、小物着脱状態）を永続保存する。
- **描画層の完全分離：** `AvatarStage` モジュールを会話ロジック・音声管理・UI レイアウトから切り離し、Phase 1（静止立ち絵）から Phase 3（WebGL2 Live2D 風）へ無改造で差し替えられるようにする。

```ts
export interface AvatarStageProps {
  expression: ExpressionKey;
  isSpeaking: boolean;
  analyserNode: AnalyserNode | null;
  framingMode: "bust" | "full"; // デフォルトは "bust"（上半身クローズアップ）
  lookDirection?: { x: number; y: number } | null;
  activeProps?: Record<string, boolean>; // 例: { glasses: true }
  onTapArea?: (area: "head" | "face" | "body") => void;
  onPatStart?: () => void;
  onPatMove?: (dx: number) => void;
  onPatEnd?: () => void;
}
```

---

## 2. 画面構成：上半身クローズアップ ＆ 没入型レイアウト

全身立ち絵を入力素材としつつ、スマホ縦画面での見やすさ・親近感を最大化するため、**デフォルトは「上半身クローズアップ構図」**とする。

### 2-1. フレーミング仕様（縦横比完全固定 ＆ 上部ボタン非干渉）
- **共通ルール①：縦横比の完全維持（等方スケーリング厳守）**
  - 上半身・全身のどちらでも、アバター画像やキャンバスが**縦に伸びたり横に潰れたりしないこと**（`scaleX === scaleY` 厳守）。
  - Phase 1（静止立ち絵）：`width: 100%; height: 100%; object-fit: contain;` で元画像の縦横比を保ったまま、**均一倍率の `transform: scale(s) translateY(...)`**（`transform-origin: center top` 推奨）のみで上半身ズームを行う。`object-fit: fill` や幅・高さの非等方指定は禁止。
  - Phase 3（WebGL2 / Canvas2D）：モデルの元キャンバス比（`rig.canvasWidth / rig.canvasHeight`）を崩さないよう、**ピクセル基準の等方スケール（X・Y 同一倍率）**で投影・描画し、画面アスペクト比の違いは余白（ビューポート幅・高さ）側で吸収する。
- **共通ルール②：上部ヘッダーボタンとの非干渉（上半身・全身の両モード必須）**
  - `headerSafeTop = env(safe-area-inset-top) + ヘッダー実高さ（目安 64〜76px） + 余白（8〜16px）` をアバター描画の上限ラインとして定義する。
  - アバターステージ自体に `padding-top: calc(env(safe-area-inset-top) + 72px)` を設けるか、WebGL2 / Canvas2D 側の描画計算で **モデルの最上端（アホ毛の頂点）の画面 Y 座標 >= `headerSafeTop`** を常に保証する。
- **上半身モード（デフォルト `framingMode: "bust"`）：**
  - 上記の `headerSafeTop` のすぐ下に頭頂部（アホ毛）が収まり、そこから胸元・腰上あたりまでが大きく映る均一倍率で表示する。
- **全身モード（`framingMode: "full"`）：**
  - 設定画面のトグルでいつでも全身表示へ切り替え可能。この場合も頭頂部が上部ボタンに被らないよう `headerSafeTop` より下の領域（`headerSafeTop` 〜 入力バー上端）に縦横比維持で収める。

### 2-2. レイヤー構成（背面 → 前面）
1. **背景層**
   - Phase 0 で選択した背景画像（ユーザーアップロード / Muse 自動生成 `9:16` / 単色グラデーション）を `object-fit: cover` で全画面表示。
   - 設定画面から背景画像の差し替えと、背景の軽いぼかし（`blur(2px〜4px)`）の ON/OFF が可能。
   - **アップロード時のセキュリティ検証（必須）：**
     - 許可する MIME / 拡張子は **PNG / JPEG / WebP のみ**（SVG はスクリプト埋め込みによる XSS リスクがあるため禁止）。
     - ファイルサイズ上限を設定する（例：最大 10MB）。
     - サーバー保存時はユーザー送信のファイル名を使わず、**UUID 等へリネーム**して固定ディレクトリへ保存する（パストラバーサル防止）。
2. **アバター層**
   - 背景の上に立ち絵または WebGL2 キャンバスを配置。
3. **上部ヘッダー（1 行固定・改行禁止・補助ボタンはアイコン統一）**
   - 左側：ステータスドット＋キャラ名（ゴシック体／`sans-serif`）＋固定幅の状態ラベル（`待ってる` / `聞いてる` / `考え中` / `練習中` / `お話し中` / `またね`）をまとめた半透明ピル。
     - **3 文字以上のキャラ名でも改行させない：** キャラ名要素には `min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap;` を設定し、状態ラベルには `white-space: nowrap; flex-shrink: 0;` を設定する。
   - 右側：`通話 / 通話中` トグルピル（`white-space: nowrap; flex-shrink: 0;` で **「通話\n中」のような縦改行を完全禁止**）＋補助アイコンボタン群。
     - **離席・設定・履歴・小物着脱** などの補助ボタンはテキストを置かず、**アイコンのみの丸ボタン（`36〜40px` 正円、`flex-shrink: 0`、`aria-label` / `title` 付き）** に統一してスマホ幅での窮屈さ・改行を防ぐ。
4. **共通一言トースト（尻尾なし・シンプルな角丸四角形）**
   - タップ・なでなで・小物着脱の一言を表示する共通トースト。
   - 吹き出しの三角形（尻尾）は下向きになってキャラの方を向かない違和感が出やすいため**付けない**。**半透明ダーク背景（例：`rgba(18, 20, 28, 0.72)`＋軽い `backdrop-filter: blur(6px)`）・角丸の四角形（`border-radius: 14px`）・白文字のみ**のシンプルなデザインにする。
   - チャット履歴欄から切り離しつつ、`bottom: calc(下部入力UI高さ + 履歴欄高さ + 12px)` の相対配置で、**履歴上端と重ならず、かつアバターの口元・顎より下の胸元付近**に収める。
5. **チャット履歴オーバーレイ（下部）**
   - 背面に下部ダークグラデーションを敷き、キャラクターに重ねても文字がはっきり読めるようにする。
   - ユーザー発言は右寄せのコンパクトなピル、アシスタント発言は左寄せの半透明ダークカード（キャラ名・本文・`読み上げ` ボタン）。
   - 折りたたみ時の高さは最新 1 往復が収まる高さ（目安 `166px`）とし、このエリア内のみ縦スクロール可・新着時は最下部へ自動スクロール。
6. **入力バー（最下部固定）**
   - マイクボタン・テキスト入力欄（半透明ダークピル）・送信ボタンを横一列に配置。

---

## 3. スマホ全般（Android ＋ iPhone / iOS）対応の必須ルール

Android Chrome だけでなく **iPhone（iOS Safari / Chrome for iOS）** でも崩れず・無音にならず動作させるため、以下を標準仕様とする。

1. **画面ロックとセーフエリア**
   - `<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">` を設定する。
   - ルート・ヘッダー・背景・アバターは `position: fixed; inset: 0; height: 100dvh; overflow: hidden;` で完全固定し、ページ全体のバウンススクロール（`overscroll-behavior: none`）を禁止する。
   - 上部ヘッダーに `env(safe-area-inset-top)`、最下部入力バーに `env(safe-area-inset-bottom)` を適用する（親と子での二重適用を禁止し、余白過多を防ぐ）。
   - ソフトウェアキーボード展開時は `window.visualViewport`（`height` と `offsetTop`）を監視し、**下部のチャット履歴＋入力バーだけ**をキーボード上端へ持ち上げる。ヘッダーやアバターは一切動かさない。
2. **iOS 入力欄の自動ズーム防止**
   - `input` / `textarea` のフォントサイズは必ず **`font-size: 16px` 以上**にする（16px 未満だと iOS Safari でフォーカス時に画面が強制ズームしてレイアウトが崩れる）。
3. **タップ時の四角い枠（フォーカス枠／透過画像枠）と長押し誤動作の完全防止**
   - キャラをタップした際に透過前の矩形バウンディングボックス（フォーカスリング・タップハイライト・選択枠）が表示されないよう、**アバターの親コンテナと内部の `<img>` / `<canvas>` の両方**へ以下を適用する：
     ```css
     outline: none;
     border: none;
     box-shadow: none;
     -webkit-tap-highlight-color: transparent;
     -webkit-touch-callout: none;
     -webkit-user-select: none;
     user-select: none;
     -webkit-user-drag: none;
     touch-action: manipulation;
     ```
   - `:focus` / `:focus-visible` / `:active` の各擬似クラスでも `outline: none; box-shadow: none;` を明示する。
   - 立ち絵の `<img>` には `draggable={false}` を設定し、アバター全体を `<button>` で囲ったり不要な `tabIndex` を付与しない（タップ・なでなで判定は親コンテナの Pointer Events で行う）。
4. **iOS 音声再生・形式の制約**
   - TTS 出力形式は **WAV (PCM)** または **MP3 / AAC** を使用する（Ogg/Opus は iOS Safari で非対応のため禁止）。
   - 送信・マイク・タップの `click` / `touchend` の**同期処理内**で `AudioContext.resume()`＋無音バッファ再生＋`playsinline` 付き無音 `<audio>` 再生を行い、オーディオセッションを確実にアンロックする。
   - iOS でサイレントスイッチ ON 時に Web Audio API が出音しない端末挙動を軽減するため、`playsinline` 属性付き `<audio>` 要素でのフォールバック経路を維持する。
5. **WebGL2 の高 DPR / PC 描画失敗対策 ＆ Canvas2D 自動フォールバック**
   - iPhone（DPR 3）や PC の高解像度モニタ（1920×1080 以上）での描画負荷・WebGL コンテキスト失敗を防ぐため、DPR は `Math.min(window.devicePixelRatio || 1, 2)`、描画バッファ長辺も上限（例：`1600〜2048px`）にクランプする。
   - **透明キャンバス事故の防止：** WebGL2 が初期化完了しただけでは静止画フォールバックを隠さず、**実際に 1 フレーム以上ピクセル描画が成功したことを確認してから**フォールバックを隠す。
   - **アニメーション対応 Canvas2D 自動フォールバック（必須）：** PC 版 Chrome 等で WebGL2 の取得・描画に失敗した場合や `webglcontextlost` 発生時は、静止画のまま止めずに **瞬き・視線・揺れ・10 表情・リップシンク・タップ／なでなでがすべて動作する Canvas2D レンダラ** へ自動切替する。

---

## 4. グローバル単一再生マネージャー（最重要）

「読み上げ」連打やタップ・なでなで連打による**音声の重なり再生**を防ぐため、以下を徹底する。

1. **モジュール最上位のシングルトン管理：** 通常会話・履歴「読み上げ」・タップ・なでなで・小物着脱のすべてを React 外の 1 つの再生マネージャーで管理する（`useRef` に分散させない）。
2. **新規再生開始時の完全停止：**
   - 追跡中の全 `AudioBufferSourceNode` を `.stop()` & `.disconnect()`
   - 併用している `<audio>` 要素があれば `.pause()` ＆ `src = ""`
   - 進行中の TTS `fetch` を `AbortController.abort()` で中断
   - **リップシンク同期用 `DelayNode` を切断・破棄して新規作成**（約 110ms 分の残響が次の音声と重なる不具合を防止）
3. **世代番号（`playbackSeq++`）の徹底検証：** すべての `await` の直後（`fetch` / `arrayBuffer()` / `decodeAudioData()` / `audioContext.resume()` 後）に `if (seq !== currentPlaybackSeq) return;` を入れる。
4. **極短時間デバウンス：** 80〜120ms 以内の多重発火を弾く。
5. **アンロック失敗フラグの厳格管理：** 無音 `play()` が中断された場合に「アンロック済み」フラグを誤保持せず、次回操作時に再試行する。`resume()` には 1.5〜2 秒のタイムアウトを設ける。

---

## 5. 音声入力・ハンズフリー通話モード・終了検知

- **音声認識：** ブラウザの Web Speech API（`SpeechRecognition` / `webkitSpeechRecognition`）。非対応環境ではマイクボタンを控えめ表示／非活性にし、テキスト入力へ自然にフォールバック。
- **Android / iOS 両対応の通話モードループ：**
  1. 確定テキスト取得後、約 1.4 秒の無音で自動送信。
  2. 送信〜思考中〜TTS 合成中〜再生中は認識を停止（エコー誤送信防止）。再生中に届いた認識結果は破棄。
  3. 再生終了から約 0.5 秒後に認識を再開。
  4. **iOS Safari 対策：** iOS 判定時は `continuous = false`（ワンショット認識）を基本とし、`onend` で通話モード ON かつ待機中なら安全なディレイ（300〜500ms）を置いて再起動する。
  5. 通話モード ON 直後に初回挨拶等の再生キューがある場合は、**再生終了まで認識を開始せず、かつ通話 ON 処理が再生キューをキャンセルしない**ように排他制御する。
  6. **無操作時の自動 OFF（トークン保護）：** 通話モードの切り忘れや周囲の環境音誤認識による連続送信を防ぐため、有効な会話が **5〜10 分間** 発生しなかった場合は自動で通話モードを OFF にし、状態表示を `待ってる` へ戻す。
- **別れの言葉による終了：** 「さよなら」「またね」「おやすみ」「通話終了」などを短文または文末の挨拶として検出し、締めの返答を読み上げ後に通話モードとマイクを停止して `またね` 状態へ移行する。
