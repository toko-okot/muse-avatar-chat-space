/**
 * nade-gesture.ts — タップ／なでなで判定の純粋なステートマシン雛形。
 *
 * DOM には依存しない。呼び出し側が Pointer Events（マウス含む）を
 * pointerDown / pointerMove / pointerUp / pointerCancel へ変換して渡し、
 * 長押し判定のために setTimeout 等から tick(now) を呼ぶ。
 *
 * 判定（既定）:
 * - 頭・髪エリアで pointerdown したら pending（判定待ち）になる。
 * - 横移動が閾値（既定 16px、目安 12〜24px）に達し、かつ |dx| が |dy| の
 *   1.5 倍より大きければ、長押しを待たず即なでなで開始（nade-start）。
 *   「タップして左右に指を動かす」操作がそのまま撫でになることが要点。
 * - 大きく動かさず約 0.5 秒保持してもなでなで開始（tick で判定）。
 * - どちらにもならず指が離れたら tap を 1 回だけ確定する。
 * - 縦方向へ大きく動いたらその接触は無効化し（履歴スクロール等と競合
 *   させない）、離しても tap もなでなでも出さない。
 * - なでなで中に指を離したら nade-end だけを出し、tap は重ねない。
 *   ボイスは開始時に 1 回だけ発火させ、離した後も最後まで再生すること。
 *
 * 呼び出し側の責務:
 * - アバターステージに `touch-action: none`（または横方向だけ奪う設定）を
 *   付け、ブラウザのスクロール／引っ張り更新にジェスチャを奪われない
 *   ようにする。履歴欄などスクロールさせたい領域には付けない。
 * - pointerdown 時に setPointerCapture し、pointercancel も必ず渡す。
 * - 部位判定（頭／髪／顔／体）は呼び出し側で行い、頭・髪以外は
 *   nadeEligible: false で渡す（その場合は tap のみ）。
 * - nade-move の deltaX / velocityX を頭・髪の揺れへ追従させ、
 *   往復ストロークでも向きが自然に反転するようにする。
 *
 * 数値はすべて出発点であり、キャラクター・画面サイズごとに調整すること。
 */

export type NadeGestureState = "idle" | "pending" | "nade" | "suppressed";

export interface NadePointerInput {
  pointerId: number;
  x: number;
  y: number;
  /** performance.now() 相当のミリ秒。 */
  time: number;
  /** 部位名（任意。イベントへそのまま引き継ぐ）。 */
  area?: string;
  /**
   * なでなで対象エリア（頭・髪）かどうか。既定 true。
   * false の接触は横ドラッグ・長押しでもなでなでにならず、tap のみ。
   */
  nadeEligible?: boolean;
}

export type NadeGestureEvent =
  | {
      type: "nade-start";
      pointerId: number;
      area?: string;
      /** 開始理由: 横ドラッグ即判定か、長押し保持か。 */
      reason: "horizontal-drag" | "long-press";
      x: number;
      y: number;
      time: number;
    }
  | {
      type: "nade-move";
      pointerId: number;
      area?: string;
      x: number;
      y: number;
      time: number;
      /** 前回位置からの横移動量（px）。揺れの向き・量に使う。 */
      deltaX: number;
      deltaY: number;
      /** 接触開始位置からの累計移動量（px）。 */
      totalDx: number;
      totalDy: number;
      /** 横方向の速度（px/秒）。符号で向きが分かる。 */
      velocityX: number;
    }
  | {
      type: "nade-end";
      pointerId: number;
      area?: string;
      reason: "release" | "cancel";
      x: number;
      y: number;
      time: number;
      totalDx: number;
      totalDy: number;
    }
  | {
      type: "tap";
      pointerId: number;
      area?: string;
      x: number;
      y: number;
      time: number;
      durationMs: number;
    };

export interface NadeGestureOptions {
  /** 横ドラッグでなでなで開始とみなす横移動量（px、既定 16、目安 12〜24）。 */
  horizontalThresholdPx?: number;
  /** 横優位の条件: |dx| > |dy| × この倍率（既定 1.5）。 */
  horizontalDominanceRatio?: number;
  /** 長押しでなでなで開始とみなす保持時間（ms、既定 500）。 */
  longPressMs?: number;
  /**
   * 縦方向へこの量（px）を超えて動き、かつ縦優位なら接触を無効化する
   * （既定は horizontalThresholdPx と同じ）。
   */
  verticalSuppressThresholdPx?: number;
}

interface ActivePointer {
  pointerId: number;
  area?: string;
  nadeEligible: boolean;
  startX: number;
  startY: number;
  startTime: number;
  lastX: number;
  lastY: number;
  lastTime: number;
}

export class NadeGesture {
  private readonly horizontalThresholdPx: number;
  private readonly horizontalDominanceRatio: number;
  private readonly longPressMs: number;
  private readonly verticalSuppressThresholdPx: number;
  private readonly onEvent: (event: NadeGestureEvent) => void;

  private state: NadeGestureState = "idle";
  private active: ActivePointer | null = null;

  constructor(
    onEvent: (event: NadeGestureEvent) => void,
    options: NadeGestureOptions = {},
  ) {
    this.onEvent = onEvent;
    this.horizontalThresholdPx = options.horizontalThresholdPx ?? 16;
    this.horizontalDominanceRatio = options.horizontalDominanceRatio ?? 1.5;
    this.longPressMs = options.longPressMs ?? 500;
    this.verticalSuppressThresholdPx =
      options.verticalSuppressThresholdPx ?? this.horizontalThresholdPx;
  }

  getState(): NadeGestureState {
    return this.state;
  }

  pointerDown(input: NadePointerInput): void {
    // 同時接触は最初の 1 本だけを追う（2 本目で判定を壊さない）。
    if (this.active !== null) return;
    this.active = {
      pointerId: input.pointerId,
      area: input.area,
      nadeEligible: input.nadeEligible ?? true,
      startX: input.x,
      startY: input.y,
      startTime: input.time,
      lastX: input.x,
      lastY: input.y,
      lastTime: input.time,
    };
    this.state = "pending";
  }

  pointerMove(input: NadePointerInput): void {
    const active = this.active;
    if (active === null || input.pointerId !== active.pointerId) return;

    const deltaX = input.x - active.lastX;
    const deltaY = input.y - active.lastY;
    const totalDx = input.x - active.startX;
    const totalDy = input.y - active.startY;
    const dtSeconds = Math.max(1, input.time - active.lastTime) / 1000;
    const velocityX = deltaX / dtSeconds;
    active.lastX = input.x;
    active.lastY = input.y;
    active.lastTime = input.time;

    if (this.state === "pending" && active.nadeEligible) {
      const absDx = Math.abs(totalDx);
      const absDy = Math.abs(totalDy);
      if (
        absDx >= this.horizontalThresholdPx &&
        absDx > absDy * this.horizontalDominanceRatio
      ) {
        // 長押しを待たず、横ドラッグの時点で即開始する。
        this.state = "nade";
        this.onEvent({
          type: "nade-start",
          pointerId: active.pointerId,
          area: active.area,
          reason: "horizontal-drag",
          x: input.x,
          y: input.y,
          time: input.time,
        });
      } else if (
        absDy >= this.verticalSuppressThresholdPx &&
        absDy > absDx * this.horizontalDominanceRatio
      ) {
        // 縦ドラッグはスクロール等へ譲り、この接触では何も出さない。
        this.state = "suppressed";
        return;
      }
    }

    if (this.state === "nade") {
      this.onEvent({
        type: "nade-move",
        pointerId: active.pointerId,
        area: active.area,
        x: input.x,
        y: input.y,
        time: input.time,
        deltaX,
        deltaY,
        totalDx,
        totalDy,
        velocityX,
      });
    }
  }

  /**
   * 長押し判定。呼び出し側が pointerdown から longPressMs 後に
   * setTimeout 等で呼ぶ（rAF で毎フレーム呼んでもよい）。
   */
  tick(now: number): void {
    const active = this.active;
    if (active === null || this.state !== "pending" || !active.nadeEligible) {
      return;
    }
    if (now - active.startTime < this.longPressMs) return;
    // 大きく動いている接触は長押し扱いにしない（横ドラッグ側で判定済み、
    // 縦ドラッグは suppressed 済みのはずだが、斜め移動の取りこぼし防止）。
    const moved = Math.hypot(
      active.lastX - active.startX,
      active.lastY - active.startY,
    );
    if (moved >= this.horizontalThresholdPx) return;
    this.state = "nade";
    this.onEvent({
      type: "nade-start",
      pointerId: active.pointerId,
      area: active.area,
      reason: "long-press",
      x: active.lastX,
      y: active.lastY,
      time: now,
    });
  }

  pointerUp(input: NadePointerInput): void {
    const active = this.active;
    if (active === null || input.pointerId !== active.pointerId) return;
    const state = this.state;
    this.active = null;
    this.state = "idle";

    if (state === "nade") {
      // 離したときに tap を重ねない。ボイスは最後まで再生し切る。
      this.onEvent({
        type: "nade-end",
        pointerId: active.pointerId,
        area: active.area,
        reason: "release",
        x: input.x,
        y: input.y,
        time: input.time,
        totalDx: input.x - active.startX,
        totalDy: input.y - active.startY,
      });
    } else if (state === "pending") {
      this.onEvent({
        type: "tap",
        pointerId: active.pointerId,
        area: active.area,
        x: input.x,
        y: input.y,
        time: input.time,
        durationMs: input.time - active.startTime,
      });
    }
    // suppressed（縦ドラッグ等）は何も出さない。
  }

  pointerCancel(input: NadePointerInput): void {
    const active = this.active;
    if (active === null || input.pointerId !== active.pointerId) return;
    const state = this.state;
    this.active = null;
    this.state = "idle";

    if (state === "nade") {
      this.onEvent({
        type: "nade-end",
        pointerId: active.pointerId,
        area: active.area,
        reason: "cancel",
        x: input.x,
        y: input.y,
        time: input.time,
        totalDx: input.x - active.startX,
        totalDy: input.y - active.startY,
      });
    }
    // pending / suppressed のキャンセルでは tap を出さない。
  }

  /** 状態を強制リセットする（画面遷移・会話開始時など）。イベントは出さない。 */
  reset(): void {
    this.active = null;
    this.state = "idle";
  }
}

/** 関数形式の近道。 */
export function createNadeGesture(
  onEvent: (event: NadeGestureEvent) => void,
  options: NadeGestureOptions = {},
): NadeGesture {
  return new NadeGesture(onEvent, options);
}
