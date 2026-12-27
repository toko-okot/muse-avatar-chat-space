#!/usr/bin/env bash
# ensure-tts-server.sh — Irodori-TTS 常駐サーバー（irodori-cpu serve）の
# 起動保証スクリプト雛形。
#
# 役割:
#   - 既に health OK なら何もしないで終了する（冪等）。
#   - 落ちていたら、永続ボイスディレクトリにある全キャラクターの声ファイルを
#     --add-voice で一括登録して起動する（VM 入れ替え・再起動で他キャラの
#     声が消えないようにするため）。
#   - flock で二重起動を防止する（スペース開封時・ヘルスチェック・手動実行が
#     同時に走ってもサーバーは 1 つだけ）。
#   - 起動後は health が通るまで待ち（タイムアウト付き）、ダミー文「あ」を
#     1 回合成して破棄するウォームアップまで完了させる。
#   - host は 127.0.0.1（localhost 限定）。0.0.0.0 で外部公開しないこと
#     （不正リクエストによる CPU 枯渇の原因になる）。
#
# 使い方:
#   ensure-tts-server.sh              # 必要ならバックグラウンド起動して待つ
#   ensure-tts-server.sh --foreground # systemd 用。サーバーを exec して常駐
#   ensure-tts-server.sh --warmup     # health 待ち + ウォームアップのみ
#                                     # （systemd の ExecStartPost 用）
#   ensure-tts-server.sh --check      # health 確認のみ（OK=0 / NG=1）
#   ensure-tts-server.sh -- --flag x  # -- 以降は irodori-cpu serve へ追加で渡す
#
# スペース開封時の自動復旧: スペースのサーバープロセスからこのスクリプトを
# 1 回実行し、終了コード 0 を確認してから TTS リクエストを送る。
# 稼働中でも直近 5 分以上合成していない場合は、呼び出し側でダミー文「あ」を
# 1 回送って温めると初回発話が速い（このスクリプトは health OK 時に何も
# しないため、その判断は呼び出し側で行う）。
#
# 環境変数（すべて上書き可能）:
#   TTS_BIN              irodori-cpu のパス        (既定: irodori-cpu)
#   TTS_MODEL            モデル名                  (既定: irodori-tts-v5-pdd4)
#   TTS_HOST             bind host                 (既定: 127.0.0.1)
#   TTS_PORT             ポート                    (既定: 8080)
#   TTS_THREADS          スレッド数                (既定: 2)
#   TTS_PRECISION        精度                      (既定: int8)
#   VOICES_DIR           永続ボイスディレクトリ    (既定: $HOME/irodori/voices)
#   VOICE_GLOB           声ファイルの glob         (既定: *.voice.gguf)
#   EXTRA_VOICES         追加登録 "id=path id2=path2" 形式（空白区切り）
#   TTS_ALLOW_NO_VOICE   1 なら声ファイル無しでも起動する (既定: 0)
#   HEALTH_PATH          health エンドポイント     (既定: /health)
#   HEALTH_TIMEOUT_SEC   health 待ち上限（秒）     (既定: 60)
#   HEALTH_INTERVAL_SEC  health ポーリング間隔     (既定: 1)
#   WARMUP_ENABLED       1 ならウォームアップする  (既定: 1)
#   WARMUP_TEXT          ウォームアップ文          (既定: あ)
#   WARMUP_VOICE         ウォームアップに使う声 id (既定: 登録先頭の声)
#   SPEECH_PATH          合成エンドポイント        (既定: /v1/audio/speech)
#   LOCK_FILE            flock ファイル            (既定: ${TMPDIR:-/tmp}/ensure-tts-server.lock)
#   LOG_FILE             バックグラウンド起動時のログ (既定: $HOME/irodori/tts-serve.log)
#   CURL_BIN             curl のパス               (既定: curl)
#
# 声 id の決め方: VOICES_DIR/<id>.voice.gguf の <id> 部分を声 id とする。
# 例: voices/char-a.voice.gguf -> --add-voice char-a=.../char-a.voice.gguf

set -euo pipefail

TTS_BIN="${TTS_BIN:-irodori-cpu}"
TTS_MODEL="${TTS_MODEL:-irodori-tts-v5-pdd4}"
TTS_HOST="${TTS_HOST:-127.0.0.1}"
TTS_PORT="${TTS_PORT:-8080}"
TTS_THREADS="${TTS_THREADS:-2}"
TTS_PRECISION="${TTS_PRECISION:-int8}"
VOICES_DIR="${VOICES_DIR:-$HOME/irodori/voices}"
VOICE_GLOB="${VOICE_GLOB:-*.voice.gguf}"
EXTRA_VOICES="${EXTRA_VOICES:-}"
TTS_ALLOW_NO_VOICE="${TTS_ALLOW_NO_VOICE:-0}"
HEALTH_PATH="${HEALTH_PATH:-/health}"
HEALTH_TIMEOUT_SEC="${HEALTH_TIMEOUT_SEC:-60}"
HEALTH_INTERVAL_SEC="${HEALTH_INTERVAL_SEC:-1}"
WARMUP_ENABLED="${WARMUP_ENABLED:-1}"
WARMUP_TEXT="${WARMUP_TEXT:-あ}"
WARMUP_VOICE="${WARMUP_VOICE:-}"
SPEECH_PATH="${SPEECH_PATH:-/v1/audio/speech}"
LOCK_FILE="${LOCK_FILE:-${TMPDIR:-/tmp}/ensure-tts-server.lock}"
LOG_FILE="${LOG_FILE:-$HOME/irodori/tts-serve.log}"
CURL_BIN="${CURL_BIN:-curl}"

BASE_URL="http://${TTS_HOST}:${TTS_PORT}"

log() {
  printf '[ensure-tts] %s\n' "$*" >&2
}

die() {
  log "ERROR: $*"
  exit 1
}

usage() {
  sed -n '2,54p' "$0" | sed 's/^# \{0,1\}//'
}

# --- 引数 -------------------------------------------------------------------
MODE="ensure"
EXTRA_SERVE_ARGS=()
while [[ $# -gt 0 ]]; do
  case "$1" in
    --foreground) MODE="foreground"; shift ;;
    --warmup)     MODE="warmup"; shift ;;
    --check)      MODE="check"; shift ;;
    -h|--help)    usage; exit 0 ;;
    --)           shift; EXTRA_SERVE_ARGS+=("$@"); break ;;
    *)            die "不明な引数: $1（--help 参照）" ;;
  esac
done

# --- 検証 -------------------------------------------------------------------
is_uint() { [[ "$1" =~ ^[0-9]+$ ]]; }
is_uint "$TTS_PORT"           || die "TTS_PORT が数値ではありません: $TTS_PORT"
is_uint "$TTS_THREADS"        || die "TTS_THREADS が数値ではありません: $TTS_THREADS"
is_uint "$HEALTH_TIMEOUT_SEC" || die "HEALTH_TIMEOUT_SEC が数値ではありません: $HEALTH_TIMEOUT_SEC"
command -v "$CURL_BIN" >/dev/null 2>&1 || die "curl が見つかりません: $CURL_BIN"
if [[ "$MODE" == "ensure" || "$MODE" == "foreground" ]]; then
  command -v flock >/dev/null 2>&1 || die "flock が見つかりません（util-linux）"
fi

# --- health -----------------------------------------------------------------
health_ok() {
  "$CURL_BIN" -fsS --max-time 2 "${BASE_URL}${HEALTH_PATH}" >/dev/null 2>&1
}

# health が通るまで待つ。第 2 引数にサーバー PID を渡すと、プロセスが
# 先に死んだら即座に失敗させる。
wait_for_health() {
  local timeout_sec="$1"
  local server_pid="${2:-}"
  # HEALTH_INTERVAL_SEC に小数（0.5 等）を許すため、締切時刻で判定する。
  local deadline=$(( $(date +%s) + timeout_sec ))
  while true; do
    if health_ok; then
      return 0
    fi
    if [[ -n "$server_pid" ]] && ! kill -0 "$server_pid" 2>/dev/null; then
      log "サーバープロセス (pid=$server_pid) が health 確認前に終了しました"
      return 1
    fi
    if [[ "$(date +%s)" -ge "$deadline" ]]; then
      log "health 待ちがタイムアウトしました (${timeout_sec}s): ${BASE_URL}${HEALTH_PATH}"
      return 1
    fi
    sleep "$HEALTH_INTERVAL_SEC"
  done
}

# --- ボイス登録 ---------------------------------------------------------------
# 永続ディレクトリの全声ファイルを --add-voice 引数へ展開する。
# 結果は VOICE_ARGS 配列と FIRST_VOICE_ID に入れる。
VOICE_ARGS=()
FIRST_VOICE_ID=""
collect_voices() {
  VOICE_ARGS=()
  FIRST_VOICE_ID=""

  if [[ -d "$VOICES_DIR" ]]; then
    local file base id
    # glob は名前順に展開される。nullglob で「無ければ空」にする。
    shopt -s nullglob
    # shellcheck disable=SC2206 # VOICE_GLOB は意図的に glob 展開する
    local files=("$VOICES_DIR"/$VOICE_GLOB)
    shopt -u nullglob
    for file in "${files[@]}"; do
      [[ -f "$file" ]] || continue
      base="$(basename "$file")"
      id="${base%.voice.gguf}"
      id="${id%.gguf}"
      if [[ ! "$id" =~ ^[A-Za-z0-9._-]+$ ]]; then
        log "声 id として使えないファイル名をスキップ: $base"
        continue
      fi
      VOICE_ARGS+=("--add-voice" "${id}=${file}")
      [[ -z "$FIRST_VOICE_ID" ]] && FIRST_VOICE_ID="$id"
    done
  else
    log "ボイスディレクトリがありません: $VOICES_DIR"
  fi

  # EXTRA_VOICES="id=path id2=path2"（パスに空白を含む場合は使えない）
  if [[ -n "$EXTRA_VOICES" ]]; then
    local entry
    for entry in $EXTRA_VOICES; do
      if [[ "$entry" != *=* ]]; then
        die "EXTRA_VOICES の形式が不正です（id=path 形式）: $entry"
      fi
      VOICE_ARGS+=("--add-voice" "$entry")
      [[ -z "$FIRST_VOICE_ID" ]] && FIRST_VOICE_ID="${entry%%=*}"
    done
  fi

  if [[ ${#VOICE_ARGS[@]} -eq 0 && "$TTS_ALLOW_NO_VOICE" != "1" ]]; then
    die "登録する声ファイルがありません（VOICES_DIR=$VOICES_DIR, VOICE_GLOB=$VOICE_GLOB）。声なしで起動する場合は TTS_ALLOW_NO_VOICE=1 を設定してください"
  fi
}

# --- ウォームアップ -------------------------------------------------------------
json_escape() {
  # JSON 文字列として最低限必要なエスケープ（\ と " と改行）。
  local s="$1"
  s="${s//\\/\\\\}"
  s="${s//\"/\\\"}"
  s="${s//$'\n'/\\n}"
  printf '%s' "$s"
}

# ダミー文を 1 回合成して破棄する。失敗しても警告のみで成功扱い
# （ウォームアップ失敗でサービス自体を落とさない）。
warmup() {
  [[ "$WARMUP_ENABLED" == "1" ]] || return 0
  local voice="${WARMUP_VOICE:-$FIRST_VOICE_ID}"
  if [[ -z "$voice" ]]; then
    # 声 id が分からない場合はディレクトリから推定を試みる。
    collect_voices_lenient
    voice="$FIRST_VOICE_ID"
  fi
  if [[ -z "$voice" ]]; then
    log "ウォームアップ用 voice id が不明なためスキップします（WARMUP_VOICE で指定可）"
    return 0
  fi
  local body
  body="$(printf '{"model":"%s","input":"%s","voice":"%s","response_format":"wav"}' \
    "$(json_escape "$TTS_MODEL")" \
    "$(json_escape "$WARMUP_TEXT")" \
    "$(json_escape "$voice")")"
  if "$CURL_BIN" -fsS --max-time 120 \
      -H 'Content-Type: application/json' \
      -d "$body" \
      "${BASE_URL}${SPEECH_PATH}" >/dev/null 2>&1; then
    log "ウォームアップ完了 (voice=$voice)"
  else
    log "警告: ウォームアップ合成に失敗しました（サーバー自体は起動しています）"
  fi
  return 0
}

# collect_voices の「声が無くても死なない」版（--warmup 単体実行用）。
collect_voices_lenient() {
  local saved="$TTS_ALLOW_NO_VOICE"
  TTS_ALLOW_NO_VOICE=1
  collect_voices
  TTS_ALLOW_NO_VOICE="$saved"
}

# --- 起動 -------------------------------------------------------------------
build_serve_command() {
  SERVE_CMD=(
    "$TTS_BIN" serve "$TTS_MODEL"
    "${VOICE_ARGS[@]}"
    --threads "$TTS_THREADS"
    --precision "$TTS_PRECISION"
    --host "$TTS_HOST"
    --port "$TTS_PORT"
    "${EXTRA_SERVE_ARGS[@]}"
  )
}

start_background() {
  command -v "$TTS_BIN" >/dev/null 2>&1 || die "TTS バイナリが見つかりません: $TTS_BIN"
  collect_voices
  build_serve_command
  mkdir -p "$(dirname "$LOG_FILE")"
  log "TTS サーバーを起動します: ${SERVE_CMD[*]}"
  # ロック fd (9) は子へ継承させない。ロックはこのスクリプトの
  # クリティカルセクション（確認→起動→health 待ち）だけを守る。
  nohup "${SERVE_CMD[@]}" >>"$LOG_FILE" 2>&1 </dev/null 9>&- &
  local pid=$!
  log "起動しました (pid=$pid, log=$LOG_FILE)。health を待ちます..."
  if ! wait_for_health "$HEALTH_TIMEOUT_SEC" "$pid"; then
    log "直近のログ: tail -n 50 $LOG_FILE"
    return 1
  fi
  log "health OK: ${BASE_URL}${HEALTH_PATH}"
  warmup
}

start_foreground() {
  command -v "$TTS_BIN" >/dev/null 2>&1 || die "TTS バイナリが見つかりません: $TTS_BIN"
  collect_voices
  build_serve_command
  log "TTS サーバーをフォアグラウンドで起動します: ${SERVE_CMD[*]}"
  # systemd 管理下では stdout/stderr は journal へ。ロック fd は閉じて exec。
  exec "${SERVE_CMD[@]}" 9>&-
}

# flock を取得する。既に別の ensure が実行中なら、その完了（health OK）を
# 待ってから成功終了する（二重起動防止）。
acquire_lock_or_wait() {
  mkdir -p "$(dirname "$LOCK_FILE")"
  exec 9>"$LOCK_FILE"
  if flock -n 9; then
    return 0 # ロック取得。このまま起動処理へ。
  fi
  log "別の ensure が実行中のため、health OK を待ちます..."
  if wait_for_health "$HEALTH_TIMEOUT_SEC"; then
    log "health OK（別プロセスが起動済み）"
    exit 0
  fi
  die "ロック保持中の ensure が完了せず、health も通りませんでした"
}

# --- メイン -------------------------------------------------------------------
case "$MODE" in
  check)
    if health_ok; then
      log "health OK: ${BASE_URL}${HEALTH_PATH}"
      exit 0
    fi
    log "health NG: ${BASE_URL}${HEALTH_PATH}"
    exit 1
    ;;

  warmup)
    # systemd ExecStartPost 用。health が通らなければ失敗（再起動対象）、
    # 合成失敗は警告のみ（warmup() 内で吸収）。
    wait_for_health "$HEALTH_TIMEOUT_SEC" || exit 1
    collect_voices_lenient
    warmup
    exit 0
    ;;

  foreground)
    if health_ok; then
      # 既に別経路で起動済み。二重起動せず、死活を監視して
      # 落ちたら異常終了する（systemd の Restart でこのスクリプトが
      # 再実行され、今度は自分で起動する）。
      log "既に health OK のため起動しません。死活監視に移ります"
      while health_ok; do
        sleep 5
      done
      die "TTS サーバーが停止しました（systemd の再起動に任せます）"
    fi
    acquire_lock_or_wait
    # ロック取得後に再確認（待っている間に起動された可能性）。
    if health_ok; then
      log "health OK（ロック取得前に起動済み）。死活監視に移ります"
      while health_ok; do
        sleep 5
      done
      die "TTS サーバーが停止しました（systemd の再起動に任せます）"
    fi
    start_foreground
    ;;

  ensure)
    # 高速パス: 既に health OK なら何もしない。
    if health_ok; then
      log "health OK（既に起動済み）。何もしません"
      exit 0
    fi
    acquire_lock_or_wait
    # ロック取得後に再確認（待っている間に起動された可能性）。
    if health_ok; then
      log "health OK（ロック取得前に起動済み）。何もしません"
      exit 0
    fi
    start_background
    ;;
esac
