/**
 * playback-manager.ts — 単一再生マネージャー雛形（フレームワーク非依存）
 *
 * 通常会話・履歴「読み上げ」・タップ／なでなでの一言など、すべての音声再生を
 * このモジュール最上位のシングルトン 1 つに集約するための雛形。
 * React の useRef 等に分散させると連打時に音声が重なるため、必ずここを通す。
 *
 * 保証する仕様:
 * - 世代番号 playbackSeq: 新規再生・停止のたびに +1 し、すべての await の直後で
 *   `seq !== playbackSeq` なら古い処理を即座に捨てる（fetch / arrayBuffer /
 *   decodeAudioData / resume の後すべて）。
 * - 新規再生時に前回を完全停止: AudioBufferSourceNode を stop & disconnect、
 *   <audio> を pause & src クリア、進行中 fetch を AbortController で中断、
 *   DelayNode を切断・破棄して作り直す（110ms 分の残響が次と重なるのを防ぐ）。
 * - 80〜120ms デバウンス: 直前の受理から debounceMs 以内の多重発火は弾く
 *   （現在の再生は止めない）。
 * - リップシンク分岐: source -> AnalyserNode（遅延なし、解析専用）と
 *   source -> DelayNode(0.11) -> destination（スピーカー側だけ 110ms 遅延）。
 *   表情タグの発火時刻にも同じ +0.11 秒を足すこと（expression-timeline.ts 参照）。
 * - iOS アンロック: ユーザージェスチャの同期処理内で unlock() を呼ぶ。
 *   resume() にはタイムアウトを設け、失敗したら「アンロック済み」にしない。
 *
 * 使い方:
 * ```ts
 * import { playbackManager } from "./playback-manager";
 *
 * // 送信ボタン等の click / touchend の同期処理内で:
 * void playbackManager.unlock();
 *
 * // TTS 音声（WAV / MP3）の URL を再生する。Promise は再生終了（または
 * // 停止・差し替え・エラー）で解決する。
 * const result = await playbackManager.playUrl(ttsUrl, {
 *   onStarted: ({ durationSeconds }) => startExpressionTimeline(durationSeconds),
 *   onEnded: ({ reason }) => { if (reason === "ended") backToNormalSoon(); },
 * });
 *
 * // リップシンク描画ループでは毎フレーム最新の analyser を読む
 * // （再生ごとに作り直すため、参照を保持し続けないこと）。
 * const analyser = playbackManager.analyser;
 * ```
 *
 * 外部依存なし。ブラウザ専用（window / AudioContext が必要）。
 */

/** 再生が終わった理由。 */
export type PlaybackEndReason =
  /** 最後まで再生し切った（DelayNode の 110ms テール込み）。 */
  | "ended"
  /** stopAll() で明示的に止められた。 */
  | "stopped"
  /** 次の再生に差し替えられた。 */
  | "superseded"
  /** fetch / decode / resume 等で失敗した。 */
  | "error";

export interface PlaybackEndedInfo {
  seq: number;
  reason: PlaybackEndReason;
  /** 再生できた音声長（秒）。開始前に終わった場合は undefined。 */
  durationSeconds?: number;
  error?: unknown;
}

export interface PlaybackStartedInfo {
  seq: number;
  durationSeconds: number;
  /**
   * この再生専用の AnalyserNode。リップシンク解析に使う。
   * <audio> 要素経路では解析できないため null。
   */
  analyser: AnalyserNode | null;
}

export interface PlaybackResult {
  /** デバウンスで弾かれた場合は "debounced"（reason は付かない）。 */
  status: "finished" | "debounced";
  seq: number;
  reason?: PlaybackEndReason;
  durationSeconds?: number;
  error?: unknown;
}

export interface PlaybackManagerOptions {
  /**
   * 多重発火を弾く間隔（ms）。既定 100。仕様どおり 80〜120 にクランプする。
   */
  debounceMs?: number;
  /** スピーカー側の遅延（秒）。既定 0.11（110ms）。 */
  delaySeconds?: number;
  /** AudioContext.resume() のタイムアウト（ms）。既定 2000。 */
  resumeTimeoutMs?: number;
  /** AnalyserNode の fftSize。既定 256。 */
  analyserFftSize?: number;
  /** 全再生共通の開始コールバック（個別指定が優先）。 */
  onStarted?: (info: PlaybackStartedInfo) => void;
  /** 全再生共通の終了コールバック（個別指定が優先）。 */
  onEnded?: (info: PlaybackEndedInfo) => void;
}

export interface PlayOptions {
  onStarted?: (info: PlaybackStartedInfo) => void;
  onEnded?: (info: PlaybackEndedInfo) => void;
  /**
   * beginRequest() で先に確保した世代番号。TTS 合成 fetch を呼び出し側で
   * 行う場合に使う（下記 beginRequest の説明参照）。省略時は新規に確保する。
   */
  seq?: number;
}

/** beginRequest() が返す、呼び出し側 fetch 用のハンドル。 */
export interface PlaybackClaim {
  seq: number;
  /** 次の再生・停止で abort される signal。fetch にそのまま渡す。 */
  signal: AbortSignal;
}

type ClaimOutcome =
  | { kind: "claimed"; claim: PlaybackClaim }
  | { kind: "debounced" }
  | { kind: "stale"; seq: number };

interface PendingPlayback {
  seq: number;
  resolve: (result: PlaybackResult) => void;
  onEnded?: (info: PlaybackEndedInfo) => void;
  durationSeconds?: number;
  /** DelayNode テール待ちタイマー（自然終了時）。 */
  tailTimer: ReturnType<typeof setTimeout> | null;
  settled: boolean;
}

const clamp = (value: number, min: number, max: number): number =>
  Math.min(max, Math.max(min, value));

export class PlaybackManager {
  private readonly debounceMs: number;
  private readonly delaySeconds: number;
  private readonly resumeTimeoutMs: number;
  private readonly analyserFftSize: number;
  private readonly defaultOnStarted?: PlaybackManagerOptions["onStarted"];
  private readonly defaultOnEnded?: PlaybackManagerOptions["onEnded"];

  private ctx: AudioContext | null = null;
  private analyserNode: AnalyserNode | null = null;
  private delayNode: DelayNode | null = null;
  private readonly sources = new Set<AudioBufferSourceNode>();
  private readonly audioElements = new Set<HTMLAudioElement>();

  /** 世代番号。新規再生・停止のたびに増える。 */
  private playbackSeq = 0;
  private abortController: AbortController | null = null;
  private pending: PendingPlayback | null = null;
  private lastAcceptedAt = 0;
  private unlocked = false;
  private silentAudioUrl: string | null = null;

  constructor(options: PlaybackManagerOptions = {}) {
    this.debounceMs = clamp(options.debounceMs ?? 100, 80, 120);
    this.delaySeconds = options.delaySeconds ?? 0.11;
    this.resumeTimeoutMs = options.resumeTimeoutMs ?? 2000;
    this.analyserFftSize = options.analyserFftSize ?? 256;
    this.defaultOnStarted = options.onStarted;
    this.defaultOnEnded = options.onEnded;
  }

  /** 現在の世代番号。呼び出し側の await 後検証にも使える。 */
  get seq(): number {
    return this.playbackSeq;
  }

  /** その世代がまだ最新か。await の直後に必ず確認すること。 */
  isCurrent(seq: number): boolean {
    return seq === this.playbackSeq;
  }

  get isPlaying(): boolean {
    return this.pending !== null;
  }

  /**
   * 現在の再生専用 AnalyserNode（再生していない間は null）。
   * 再生ごとに作り直すので、描画ループでは毎フレーム読み直すこと。
   */
  get analyser(): AnalyserNode | null {
    return this.analyserNode;
  }

  /** 共有 AudioContext（未生成なら null。unlock / 再生で生成される）。 */
  get audioContext(): AudioContext | null {
    return this.ctx;
  }

  // ---------------------------------------------------------------------------
  // iOS / 自動再生ポリシー対策のアンロック
  // ---------------------------------------------------------------------------

  /**
   * オーディオセッションをアンロックする。
   * 必ず click / touchend 等のユーザージェスチャの「同期処理内」で呼ぶこと
   * （await を挟んだ後では iOS Safari で効かない）。
   *
   * 無音バッファ再生 + playsinline 無音 <audio> 再生 + resume()（タイムアウト
   * 付き）を行う。失敗した場合は unlocked フラグを立てず、次回ジェスチャで
   * 再試行できるようにする。戻り値はアンロックできたかどうか。
   */
  unlock(): Promise<boolean> {
    const ctx = this.ensureContext();
    if (!ctx) return Promise.resolve(false);

    // 同期処理内で無音バッファを鳴らす（iOS のアンロック条件）。
    try {
      const silent = ctx.createBuffer(1, 1, ctx.sampleRate);
      const source = ctx.createBufferSource();
      source.buffer = silent;
      source.connect(ctx.destination);
      source.start(0);
    } catch {
      // 無音バッファが作れなくても resume の成否で判定する。
    }
    this.playSilentAudioElement();

    return this.resumeWithTimeout(ctx).then((ok) => {
      // resume が通って初めて「アンロック済み」にする。
      // 中断・タイムアウト時はフラグを誤保持しない。
      this.unlocked = ok;
      return ok;
    });
  }

  get isUnlocked(): boolean {
    return this.unlocked && this.ctx?.state === "running";
  }

  // ---------------------------------------------------------------------------
  // 世代の確保（呼び出し側で TTS fetch をする場合）
  // ---------------------------------------------------------------------------

  /**
   * 再生権を先に確保する。前回再生を完全停止し、世代番号を進める。
   * デバウンスで弾かれた場合は null。
   *
   * 使い方（TTS 合成を呼び出し側で行う場合）:
   * ```ts
   * const claim = playbackManager.beginRequest();
   * if (!claim) return; // 連打デバウンス
   * const res = await fetch(ttsEndpoint, { signal: claim.signal, ... });
   * if (!playbackManager.isCurrent(claim.seq)) return; // await 後は必ず検証
   * const data = await res.arrayBuffer();
   * if (!playbackManager.isCurrent(claim.seq)) return;
   * await playbackManager.playArrayBuffer(data, { seq: claim.seq });
   * ```
   */
  beginRequest(): PlaybackClaim | null {
    const now = performance.now();
    if (now - this.lastAcceptedAt < this.debounceMs) return null;
    this.lastAcceptedAt = now;

    const seq = ++this.playbackSeq;
    this.stopCurrent("superseded");
    this.abortController = new AbortController();
    return { seq, signal: this.abortController.signal };
  }

  // ---------------------------------------------------------------------------
  // 再生 API
  // ---------------------------------------------------------------------------

  /**
   * URL から音声を取得して再生する。fetch は次回再生・停止で中断される。
   * init.signal はマネージャー所有のため渡さないこと（渡しても上書きする）。
   */
  async playUrl(url: string, options: PlayOptions & { init?: RequestInit } = {}): Promise<PlaybackResult> {
    const outcome = this.claimFor(options);
    if (outcome.kind === "debounced") return { status: "debounced", seq: this.playbackSeq };
    if (outcome.kind === "stale") return this.settleStale(outcome.seq);
    const claim = outcome.claim;
    const { seq } = claim;

    try {
      const res = await fetch(url, { ...options.init, signal: claim.signal });
      if (!this.isCurrent(seq)) return this.settleStale(seq);
      if (!res.ok) throw new Error(`audio fetch failed: HTTP ${res.status}`);
      const data = await res.arrayBuffer();
      if (!this.isCurrent(seq)) return this.settleStale(seq);
      return await this.playArrayBuffer(data, { ...options, seq });
    } catch (error) {
      if (!this.isCurrent(seq)) return this.settleStale(seq);
      return this.failPlayback(seq, options, error);
    }
  }

  /** ArrayBuffer（WAV / MP3 等）を decode して再生する。 */
  async playArrayBuffer(data: ArrayBuffer, options: PlayOptions = {}): Promise<PlaybackResult> {
    const outcome = this.claimFor(options);
    if (outcome.kind === "debounced") return { status: "debounced", seq: this.playbackSeq };
    if (outcome.kind === "stale") return this.settleStale(outcome.seq);
    const claim = outcome.claim;
    const { seq } = claim;

    const ctx = this.ensureContext();
    if (!ctx) return this.failPlayback(seq, options, new Error("Web Audio API is not available"));

    try {
      const resumed = await this.resumeWithTimeout(ctx);
      if (!this.isCurrent(seq)) return this.settleStale(seq);
      if (!resumed) throw new Error("AudioContext.resume() timed out or was rejected");

      // decodeAudioData はバッファを detach するのでコピーを渡す。
      const buffer = await ctx.decodeAudioData(data.slice(0));
      if (!this.isCurrent(seq)) return this.settleStale(seq);
      return this.startBufferSource(ctx, buffer, seq, options);
    } catch (error) {
      if (!this.isCurrent(seq)) return this.settleStale(seq);
      return this.failPlayback(seq, options, error);
    }
  }

  /** Blob を再生する（arrayBuffer 化して playArrayBuffer へ委譲）。 */
  async playBlob(blob: Blob, options: PlayOptions = {}): Promise<PlaybackResult> {
    const outcome = this.claimFor(options);
    if (outcome.kind === "debounced") return { status: "debounced", seq: this.playbackSeq };
    if (outcome.kind === "stale") return this.settleStale(outcome.seq);
    const claim = outcome.claim;
    const { seq } = claim;
    try {
      const data = await blob.arrayBuffer();
      if (!this.isCurrent(seq)) return this.settleStale(seq);
      return await this.playArrayBuffer(data, { ...options, seq });
    } catch (error) {
      if (!this.isCurrent(seq)) return this.settleStale(seq);
      return this.failPlayback(seq, options, error);
    }
  }

  /** decode 済み AudioBuffer をそのまま再生する。 */
  async playAudioBuffer(buffer: AudioBuffer, options: PlayOptions = {}): Promise<PlaybackResult> {
    const outcome = this.claimFor(options);
    if (outcome.kind === "debounced") return { status: "debounced", seq: this.playbackSeq };
    if (outcome.kind === "stale") return this.settleStale(outcome.seq);
    const claim = outcome.claim;
    const { seq } = claim;

    const ctx = this.ensureContext();
    if (!ctx) return this.failPlayback(seq, options, new Error("Web Audio API is not available"));

    const resumed = await this.resumeWithTimeout(ctx);
    if (!this.isCurrent(seq)) return this.settleStale(seq);
    if (!resumed) {
      return this.failPlayback(seq, options, new Error("AudioContext.resume() timed out or was rejected"));
    }
    return this.startBufferSource(ctx, buffer, seq, options);
  }

  /**
   * <audio> 要素で再生するフォールバック経路
   * （iOS サイレントスイッチ時に Web Audio が出音しない端末向け等）。
   * この経路では AnalyserNode / DelayNode を通らないためリップシンク解析は
   * できない。要素はマネージャーに登録され、次回再生・停止で pause & src
   * クリアされる。src を省略すると要素の現在の src を使う。
   */
  async playAudioElement(
    element: HTMLAudioElement,
    src: string | undefined,
    options: PlayOptions = {},
  ): Promise<PlaybackResult> {
    const outcome = this.claimFor(options);
    if (outcome.kind === "debounced") return { status: "debounced", seq: this.playbackSeq };
    if (outcome.kind === "stale") return this.settleStale(outcome.seq);
    const claim = outcome.claim;
    const { seq } = claim;

    this.audioElements.add(element);
    element.setAttribute("playsinline", "");
    if (src !== undefined) element.src = src;

    const pending = this.pendingFor(seq, options);
    const onEnded = (): void => {
      element.removeEventListener("ended", onEnded);
      element.removeEventListener("error", onError);
      if (this.isCurrent(seq)) this.finishPending(seq, "ended");
    };
    const onError = (): void => {
      element.removeEventListener("ended", onEnded);
      element.removeEventListener("error", onError);
      if (this.isCurrent(seq)) {
        this.finishPending(seq, "error", element.error ?? new Error("audio element error"));
      }
    };
    element.addEventListener("ended", onEnded);
    element.addEventListener("error", onError);

    try {
      await element.play();
    } catch (error) {
      element.removeEventListener("ended", onEnded);
      element.removeEventListener("error", onError);
      if (!this.isCurrent(seq)) return this.settleStale(seq);
      this.finishPending(seq, "error", error);
      return pending.promise;
    }
    if (!this.isCurrent(seq)) {
      // play() 待ちの間に差し替えられた。stopCurrent 側で pause 済みのはずだが念のため。
      element.pause();
      return this.settleStale(seq);
    }
    pending.durationSeconds = Number.isFinite(element.duration) ? element.duration : undefined;
    (options.onStarted ?? this.defaultOnStarted)?.({
      seq,
      durationSeconds: pending.durationSeconds ?? 0,
      // <audio> 経路では解析できない。analyser が要る場合は Web Audio 経路を使う。
      analyser: null,
    });
    return pending.promise;
  }

  /**
   * 併用している <audio> 要素（ブラウザ音声フォールバック等）を登録する。
   * 登録された要素は次回再生・stopAll() で pause & src クリアされる。
   * 戻り値は登録解除関数。
   */
  registerAudioElement(element: HTMLAudioElement): () => void {
    this.audioElements.add(element);
    return () => {
      this.audioElements.delete(element);
    };
  }

  // ---------------------------------------------------------------------------
  // 停止
  // ---------------------------------------------------------------------------

  /**
   * 現在の再生・進行中 fetch をすべて止める。世代番号も進めるので、
   * await 中だった古い処理は再開しても何もしない。
   */
  stopAll(): void {
    this.playbackSeq++;
    this.stopCurrent("stopped");
  }

  /** AudioContext ごと破棄する（スペース破棄時など）。通常は stopAll() で足りる。 */
  async dispose(): Promise<void> {
    this.stopAll();
    if (this.silentAudioUrl) {
      URL.revokeObjectURL(this.silentAudioUrl);
      this.silentAudioUrl = null;
    }
    const ctx = this.ctx;
    this.ctx = null;
    this.unlocked = false;
    if (ctx && ctx.state !== "closed") {
      try {
        await ctx.close();
      } catch {
        // 既に閉じていれば無視。
      }
    }
  }

  // ---------------------------------------------------------------------------
  // 内部処理
  // ---------------------------------------------------------------------------

  /**
   * options.seq があればその世代を再利用し、なければ新規に確保する。
   * 確保した時点で pending を作るので、fetch 中に差し替え・停止されても
   * onEnded が 1 回だけ呼ばれる。
   */
  private claimFor(options: PlayOptions): ClaimOutcome {
    if (options.seq !== undefined) {
      if (!this.isCurrent(options.seq)) return { kind: "stale", seq: options.seq };
      if (!this.pending || this.pending.seq !== options.seq) {
        this.createPending(options.seq, options);
      } else if (options.onEnded) {
        this.pending.onEnded = options.onEnded;
      }
      return {
        kind: "claimed",
        claim: {
          seq: options.seq,
          signal: this.abortController?.signal ?? new AbortController().signal,
        },
      };
    }
    const claim = this.beginRequest();
    if (!claim) return { kind: "debounced" };
    this.createPending(claim.seq, options);
    return { kind: "claimed", claim };
  }

  /** 既に確保済みの pending を再利用し、なければ作る。 */
  private pendingFor(
    seq: number,
    options: PlayOptions,
  ): PendingPlayback & { promise: Promise<PlaybackResult> } {
    if (this.pending && this.pending.seq === seq && !this.pending.settled) {
      const pending = this.pending as PendingPlayback & {
        promise?: Promise<PlaybackResult>;
      };
      if (!pending.promise) {
        pending.promise = new Promise<PlaybackResult>((resolve) => {
          pending.resolve = resolve;
        });
      }
      return pending as PendingPlayback & { promise: Promise<PlaybackResult> };
    }
    return this.createPending(seq, options);
  }

  /**
   * 前回再生を完全停止する（世代番号は呼び出し側で進める）。
   * pending の Promise / onEnded はここで 1 回だけ確定させる。
   */
  private stopCurrent(reason: "stopped" | "superseded"): void {
    // 進行中 fetch を中断。
    this.abortController?.abort();
    this.abortController = null;

    // 全 AudioBufferSourceNode を停止・切断。
    for (const source of this.sources) {
      source.onended = null;
      try {
        source.stop();
      } catch {
        // 未開始・停止済みなら無視。
      }
      try {
        source.disconnect();
      } catch {
        // 切断済みなら無視。
      }
    }
    this.sources.clear();

    // DelayNode は切断・破棄（110ms の残響を持ち越さない）。次回に作り直す。
    if (this.delayNode) {
      try {
        this.delayNode.disconnect();
      } catch {
        // 切断済みなら無視。
      }
      this.delayNode = null;
    }
    if (this.analyserNode) {
      try {
        this.analyserNode.disconnect();
      } catch {
        // 切断済みなら無視。
      }
      this.analyserNode = null;
    }

    // 併用 <audio> をすべて止めて src を空にする。
    for (const element of this.audioElements) {
      try {
        element.pause();
        element.removeAttribute("src");
        element.load();
      } catch {
        // 要素が既に破棄されていれば無視。
      }
    }

    // 前回の Promise / コールバックを確定させる。
    if (this.pending && !this.pending.settled) {
      const pending = this.pending;
      this.pending = null;
      this.settle(pending, reason);
    } else {
      this.pending = null;
    }
  }

  private createPending(
    seq: number,
    options: PlayOptions,
  ): PendingPlayback & { promise: Promise<PlaybackResult> } {
    let resolveFn: (result: PlaybackResult) => void = () => undefined;
    const promise = new Promise<PlaybackResult>((resolve) => {
      resolveFn = resolve;
    });
    const pending: PendingPlayback = {
      seq,
      resolve: resolveFn,
      onEnded: options.onEnded ?? this.defaultOnEnded,
      tailTimer: null,
      settled: false,
    };
    this.pending = pending;
    return Object.assign(pending, { promise });
  }

  private settle(pending: PendingPlayback, reason: PlaybackEndReason, error?: unknown): void {
    if (pending.settled) return;
    pending.settled = true;
    if (pending.tailTimer !== null) {
      clearTimeout(pending.tailTimer);
      pending.tailTimer = null;
    }
    const info: PlaybackEndedInfo = {
      seq: pending.seq,
      reason,
      durationSeconds: pending.durationSeconds,
      error,
    };
    pending.resolve({ status: "finished", ...info });
    pending.onEnded?.(info);
  }

  private finishPending(seq: number, reason: PlaybackEndReason, error?: unknown): void {
    if (!this.pending || this.pending.seq !== seq) return;
    const pending = this.pending;
    this.pending = null;
    this.settle(pending, reason, error);
  }

  /** 世代が古くなった処理の戻り値（コールバックは差し替え側で確定済み）。 */
  private settleStale(seq: number): PlaybackResult {
    return { status: "finished", seq, reason: "superseded" };
  }

  private failPlayback(seq: number, options: PlayOptions, error: unknown): PlaybackResult {
    const info: PlaybackEndedInfo = { seq, reason: "error", error };
    if (this.pending && this.pending.seq === seq && !this.pending.settled) {
      this.finishPending(seq, "error", error);
    } else {
      (options.onEnded ?? this.defaultOnEnded)?.(info);
    }
    return { status: "finished", ...info };
  }

  private startBufferSource(
    ctx: AudioContext,
    buffer: AudioBuffer,
    seq: number,
    options: PlayOptions,
  ): Promise<PlaybackResult> {
    // 解析側（遅延なし）とスピーカー側（DelayNode 経由）に分岐する。
    const analyser = ctx.createAnalyser();
    analyser.fftSize = this.analyserFftSize;
    analyser.smoothingTimeConstant = 0;
    const delay = ctx.createDelay(Math.max(1, this.delaySeconds));
    delay.delayTime.value = this.delaySeconds;
    delay.connect(ctx.destination);
    this.analyserNode = analyser;
    this.delayNode = delay;

    const source = ctx.createBufferSource();
    source.buffer = buffer;
    source.connect(analyser); // リップシンク解析（destination には繋がない）
    source.connect(delay); // 実際の出音は 110ms 遅れる
    this.sources.add(source);

    const pending = this.pendingFor(seq, options);
    pending.durationSeconds = buffer.duration;

    source.onended = () => {
      this.sources.delete(source);
      try {
        source.disconnect();
      } catch {
        // 切断済みなら無視。
      }
      if (!this.isCurrent(seq)) return;
      // source の終了は遅延前。スピーカー側のテール（110ms）が鳴り終わって
      // から「再生完了」にする（表情を normal へ戻すタイミング等に効く）。
      pending.tailTimer = setTimeout(() => {
        if (this.isCurrent(seq)) this.finishPending(seq, "ended");
      }, this.delaySeconds * 1000);
    };

    source.start(0);
    (options.onStarted ?? this.defaultOnStarted)?.({
      seq,
      durationSeconds: buffer.duration,
      analyser,
    });
    return pending.promise;
  }

  private ensureContext(): AudioContext | null {
    if (this.ctx && this.ctx.state !== "closed") return this.ctx;
    if (typeof window === "undefined") return null;
    const Ctor =
      window.AudioContext ??
      (window as unknown as { webkitAudioContext?: typeof AudioContext }).webkitAudioContext;
    if (!Ctor) return null;
    this.ctx = new Ctor();
    return this.ctx;
  }

  /** resume() にタイムアウトを付ける。成功したら true。 */
  private async resumeWithTimeout(ctx: AudioContext): Promise<boolean> {
    if (ctx.state === "running") return true;
    let timer: ReturnType<typeof setTimeout> | null = null;
    try {
      await Promise.race([
        ctx.resume(),
        new Promise<never>((_resolve, reject) => {
          timer = setTimeout(
            () => reject(new Error("AudioContext.resume() timed out")),
            this.resumeTimeoutMs,
          );
        }),
      ]);
      // resume() 後は状態が変わっているため、絞り込みを外して再確認する。
      return (ctx.state as AudioContextState) === "running";
    } catch {
      return false;
    } finally {
      if (timer !== null) clearTimeout(timer);
    }
  }

  /**
   * playsinline 無音 <audio> を 1 回再生して iOS のオーディオセッションを
   * 開く。無音 WAV はその場で生成する（外部ファイル不要）。
   * 失敗しても unlocked 判定には使わない（resume の成否で判定する）。
   */
  private playSilentAudioElement(): void {
    try {
      if (!this.silentAudioUrl) this.silentAudioUrl = createSilentWavUrl();
      const element = new Audio(this.silentAudioUrl);
      element.setAttribute("playsinline", "");
      element.volume = 0;
      const played = element.play();
      if (played) {
        played.catch(() => {
          // 中断されてもここでは何もしない。次回ジェスチャで再試行される。
        });
      }
    } catch {
      // <audio> が使えない環境では Web Audio 側のアンロックのみで進める。
    }
  }
}

/** 50ms の無音 WAV（16bit PCM / 8kHz / モノラル）の Blob URL を作る。 */
function createSilentWavUrl(): string {
  const sampleRate = 8000;
  const frames = Math.floor(sampleRate * 0.05);
  const dataSize = frames * 2;
  const buffer = new ArrayBuffer(44 + dataSize);
  const view = new DataView(buffer);
  const writeAscii = (offset: number, text: string): void => {
    for (let i = 0; i < text.length; i++) view.setUint8(offset + i, text.charCodeAt(i));
  };
  writeAscii(0, "RIFF");
  view.setUint32(4, 36 + dataSize, true);
  writeAscii(8, "WAVE");
  writeAscii(12, "fmt ");
  view.setUint32(16, 16, true); // fmt チャンク長
  view.setUint16(20, 1, true); // PCM
  view.setUint16(22, 1, true); // モノラル
  view.setUint32(24, sampleRate, true);
  view.setUint32(28, sampleRate * 2, true); // byte rate
  view.setUint16(32, 2, true); // block align
  view.setUint16(34, 16, true); // bits per sample
  writeAscii(36, "data");
  view.setUint32(40, dataSize, true);
  // サンプルは全て 0（無音）のまま。
  return URL.createObjectURL(new Blob([buffer], { type: "audio/wav" }));
}

/**
 * アプリ全体で共有するシングルトン。
 * 通常会話・履歴読み上げ・一言リアクションはすべてこれを通すこと。
 */
export const playbackManager = new PlaybackManager();
