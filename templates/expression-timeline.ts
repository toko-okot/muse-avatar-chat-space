/**
 * expression-timeline.ts — インライン表情タグのパースと発火時刻計算の雛形
 *
 * AI 応答に `[happy] こんにちは。[shy] ……ありがとう` のように埋め込まれた
 * 表情タグを抽出し、音声再生に合わせて表情を切り替えるための雛形。
 * 外部依存なし、フレームワーク非依存。
 *
 * 仕様:
 * - 基本 10 タグ＋登録した任意タグ（`angry` 等、`extraTags` で渡す）だけを
 *   表情として抽出する。未登録タグ（例: `[foo]`、未実装の `[angry]`）は
 *   表情にはせず、表示・読み上げテキストからは除去する。
 * - タグ除去後のテキスト（plainText）を画面表示と TTS 読み上げの両方に使う。
 *   全文を 1 回だけ合成し、タグごとに音声を分割しない。
 * - 発火時刻は、タグ除去後テキストの句読点重み付き擬似時間比率で決める:
 *   1 文字 = 1、`。！？` は追加で +7 文字分、`、…` は追加で +3.5 文字分
 *   （句読点の後の間を近似する）。比率 × 音声長（秒）に、スピーカー側
 *   DelayNode 分の +0.11 秒を足した時刻に表情を切り替える。
 *   （解析側 AnalyserNode は遅延なし、出音だけ 110ms 遅れるため。
 *    playback-manager.ts 参照。）
 *
 * 使い方:
 * ```ts
 * import {
 *   parseExpressionTags,
 *   buildExpressionTimeline,
 *   scheduleExpressionTimeline,
 * } from "./expression-timeline";
 *
 * const parsed = parseExpressionTags(aiReply); // "[happy] やった。[shy] えへへ"
 * showText(parsed.plainText);                  // "やった。 えへへ"
 * const audio = await synthesizeTts(parsed.plainText); // タグなし全文を 1 回合成
 *
 * await playbackManager.playArrayBuffer(audio, {
 *   onStarted: ({ durationSeconds }) => {
 *     const events = buildExpressionTimeline(parsed, durationSeconds);
 *     cancelTimeline = scheduleExpressionTimeline(events, setExpression, {
 *       endAtSeconds: durationSeconds + 0.11,
 *     });
 *   },
 *   onEnded: () => cancelTimeline?.(),
 * });
 * ```
 *
 * 新規発話の開始時・発話終了時は必ず前回のスケジュールを cancel すること
 * （古いタイマーが次の発話の表情を上書きする事故を防ぐ）。
 */

/** 基本の表情タグ（全 10 種）。順序は仕様の並びに合わせる。 */
export const EXPRESSION_TAGS = [
  "normal",
  "happy",
  "shy",
  "thinking",
  "surprised",
  "troubled",
  "pouting",
  "smug",
  "serious",
  "excited",
] as const;

export type ExpressionTag = (typeof EXPRESSION_TAGS)[number];

/**
 * 任意表情の候補キー。`angry`（怒り）は任意の 11 番目として推奨し、
 * `sleepy` / `laugh` 等もキャラに合わせて追加してよい。
 * 実装したものだけを `extraTags` で登録すること（未登録のタグは
 * 表情にならず、表示・読み上げから除去だけされる）。
 */
export const OPTIONAL_EXPRESSION_TAGS = ["angry", "sleepy", "laugh"] as const;
export type OptionalExpressionTag = (typeof OPTIONAL_EXPRESSION_TAGS)[number];

const KNOWN_TAGS: ReadonlySet<string> = new Set(EXPRESSION_TAGS);

/** 文字列が基本（＋登録した任意）の表情タグかどうか（大文字小文字は区別しない）。 */
export function isExpressionTag(
  value: string,
  extraTags: readonly string[] = [],
): boolean {
  const name = value.toLowerCase();
  return (
    KNOWN_TAGS.has(name) || extraTags.some((tag) => tag.toLowerCase() === name)
  );
}

export interface ParseExpressionTagsOptions<Tag extends string = ExpressionTag> {
  /**
   * 実装済みの任意表情キー（例: ["angry"]）。ここに登録したタグだけが
   * 表情として抽出される。
   */
  extraTags?: readonly Tag[];
}

/** パースで見つかった 1 つのタグ。 */
export interface ParsedExpressionTag<Tag extends string = ExpressionTag> {
  tag: Tag;
  /** plainText 内での位置（コードポイント単位のインデックス）。 */
  plainIndex: number;
  /**
   * plainText の先頭からこのタグ位置までの句読点重み付き長さ。
   * 発火比率 = weightedIndex / 全体の重み付き長さ。
   */
  weightedIndex: number;
}

export interface ParsedExpressionText<Tag extends string = ExpressionTag> {
  /** タグをすべて除去したテキスト。表示と TTS 読み上げに使う。 */
  plainText: string;
  /** 基本＋登録した任意タグのみ、出現順。未登録タグは含まれない（除去だけされる）。 */
  tags: ParsedExpressionTag<Tag>[];
  /** plainText 全体の句読点重み付き長さ。 */
  totalWeightedLength: number;
}

/**
 * タグ記法: `[happy]` のように角括弧で囲んだ英字始まりの単語。
 * `[ happy ]` のような空白入り、大文字表記も許容する。
 * この形に一致するものは既知・未知を問わずテキストから除去する
 * （未知のものは表情として扱わない）。
 */
const TAG_PATTERN = /\[\s*([A-Za-z][A-Za-z0-9_-]*)\s*\]/g;

/** 句読点の追加重み（文字数換算）。 */
const PUNCTUATION_WEIGHTS: Readonly<Record<string, number>> = {
  "。": 7,
  "！": 7,
  "？": 7,
  "、": 3.5,
  "…": 3.5,
};

/**
 * 1 文字（コードポイント）の重み付き長さ。
 * 通常の文字は 1、句読点は 1 + 追加重み。
 */
export function weightedCharLength(char: string): number {
  return 1 + (PUNCTUATION_WEIGHTS[char] ?? 0);
}

/** 文字列全体の句読点重み付き長さ。 */
export function weightedTextLength(text: string): number {
  let total = 0;
  for (const char of text) total += weightedCharLength(char);
  return total;
}

/**
 * 表情タグをパースする。
 * 基本 10 タグ＋ `extraTags` に登録した任意タグは出現位置付きで抽出し、
 * 未登録タグは除去のみ行う。
 */
export function parseExpressionTags<Tag extends string = ExpressionTag>(
  text: string,
  options: ParseExpressionTagsOptions<Tag> = {},
): ParsedExpressionText<ExpressionTag | Tag> {
  const extraTags = options.extraTags ?? [];
  const tags: ParsedExpressionTag<ExpressionTag | Tag>[] = [];
  let plainText = "";
  let plainIndex = 0; // コードポイント単位
  let weightedIndex = 0;
  let lastEnd = 0;

  const appendPlain = (chunk: string): void => {
    plainText += chunk;
    for (const char of chunk) {
      plainIndex++;
      weightedIndex += weightedCharLength(char);
    }
  };

  for (const match of text.matchAll(TAG_PATTERN)) {
    const index = match.index ?? 0;
    appendPlain(text.slice(lastEnd, index));
    const name = (match[1] ?? "").toLowerCase();
    if (isExpressionTag(name, extraTags)) {
      tags.push({
        tag: name as ExpressionTag | Tag,
        plainIndex,
        weightedIndex,
      });
    }
    // 未登録タグはここで捨てる（plainText にも tags にも入れない）。
    lastEnd = index + match[0].length;
  }
  appendPlain(text.slice(lastEnd));

  return { plainText, tags, totalWeightedLength: weightedIndex };
}

/** タグ除去後テキストだけが欲しい場合の近道。 */
export function stripExpressionTags(
  text: string,
  options: ParseExpressionTagsOptions<string> = {},
): string {
  return parseExpressionTags(text, options).plainText;
}

/** 音声再生に同期させる 1 回の表情切替。 */
export interface ExpressionEvent<Tag extends string = ExpressionTag> {
  tag: Tag;
  /** 再生開始（source.start）からの発火時刻（秒）。DelayNode 分を含む。 */
  atSeconds: number;
  /** 句読点重み付き擬似時間比率（0〜1）。 */
  ratio: number;
  /** plainText 内での位置（コードポイント単位）。 */
  plainIndex: number;
}

export interface ExpressionTimelineOptions {
  /**
   * 発火時刻に足すオフセット（秒）。既定 0.11。
   * スピーカー側 DelayNode(0.11) で出音が遅れる分を補正する。
   * DelayNode を使わない構成では 0 を渡す。
   */
  delayOffsetSeconds?: number;
}

/**
 * パース結果と音声長から、各タグの発火時刻を計算する。
 *
 * atSeconds = (weightedIndex / totalWeightedLength) × durationSeconds
 *             + delayOffsetSeconds
 *
 * テキストが空（重み 0）の場合は比率 0 として扱う。
 * durationSeconds が不正（NaN / 負数）の場合は 0 として扱う。
 */
export function buildExpressionTimeline<Tag extends string = ExpressionTag>(
  parsed: ParsedExpressionText<Tag>,
  durationSeconds: number,
  options: ExpressionTimelineOptions = {},
): ExpressionEvent<Tag>[] {
  const offset = options.delayOffsetSeconds ?? 0.11;
  const duration =
    Number.isFinite(durationSeconds) && durationSeconds > 0 ? durationSeconds : 0;
  const total = parsed.totalWeightedLength;

  return parsed.tags.map((entry) => {
    const ratio = total > 0 ? entry.weightedIndex / total : 0;
    return {
      tag: entry.tag,
      atSeconds: ratio * duration + offset,
      ratio,
      plainIndex: entry.plainIndex,
    };
  });
}

/** テキストから直接タイムラインを作る近道（パース結果も一緒に返す）。 */
export function buildExpressionTimelineFromText<
  Tag extends string = ExpressionTag,
>(
  text: string,
  durationSeconds: number,
  options: ExpressionTimelineOptions & ParseExpressionTagsOptions<Tag> = {},
): {
  parsed: ParsedExpressionText<ExpressionTag | Tag>;
  events: ExpressionEvent<ExpressionTag | Tag>[];
} {
  const parsed = parseExpressionTags(text, options);
  return { parsed, events: buildExpressionTimeline(parsed, durationSeconds, options) };
}

export interface ScheduleExpressionOptions {
  /**
   * 発話終了時刻（再生開始からの秒、DelayNode 分込み）。
   * 指定すると、終了から returnToNormalDelaySeconds 後に "normal" へ戻す
   * イベントを自動で追加する。
   */
  endAtSeconds?: number;
  /** 発話終了後に normal へ戻すまでの遅延（秒）。既定 0.7。 */
  returnToNormalDelaySeconds?: number;
}

/**
 * タイムラインを setTimeout でスケジュールする。
 * 再生開始（source.start）の直後に呼ぶこと。atSeconds が過去のイベントは
 * 即時（次のタイマーティック）に発火する。
 *
 * 戻り値は cancel 関数。新規発話開始時・発話終了時に必ず呼んで、
 * 古いタイマーが表情を上書きしないようにすること。
 */
export function scheduleExpressionTimeline<Tag extends string = ExpressionTag>(
  events: readonly ExpressionEvent<Tag>[],
  onExpression: (
    tag: Tag | "normal",
    event: ExpressionEvent<Tag> | null,
  ) => void,
  options: ScheduleExpressionOptions = {},
): () => void {
  const startedAt = performance.now();
  const timers: ReturnType<typeof setTimeout>[] = [];
  let cancelled = false;

  const schedule = (atSeconds: number, fire: () => void): void => {
    const elapsedSeconds = (performance.now() - startedAt) / 1000;
    const waitMs = Math.max(0, (atSeconds - elapsedSeconds) * 1000);
    timers.push(
      setTimeout(() => {
        if (!cancelled) fire();
      }, waitMs),
    );
  };

  // 同時刻のイベントは出現順に発火するよう、元の順序を保って登録する。
  for (const event of events) {
    schedule(event.atSeconds, () => onExpression(event.tag, event));
  }

  if (options.endAtSeconds !== undefined) {
    const backAt = options.endAtSeconds + (options.returnToNormalDelaySeconds ?? 0.7);
    schedule(backAt, () => onExpression("normal", null));
  }

  return () => {
    cancelled = true;
    for (const timer of timers) clearTimeout(timer);
    timers.length = 0;
  };
}
