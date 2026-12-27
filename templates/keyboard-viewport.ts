/**
 * keyboard-viewport.ts — ソフトウェアキーボード時に下部 UI だけ持ち上げる雛形
 *
 * ルート・ヘッダー・背景・アバターは
 * `position: fixed; inset: 0; height: 100dvh; overflow: hidden;` で完全固定し、
 * キーボードが開いたときは visualViewport を監視して
 * 「下部のチャット履歴＋入力バーだけ」をキーボード上端へ持ち上げる。
 * ヘッダーやアバターは一切動かさない。外部依存なし、フレームワーク非依存。
 *
 * 使い方 A（推奨）: CSS 変数を受け取り、下部 UI の配置に使う。
 * ```ts
 * import { watchKeyboardViewport } from "./keyboard-viewport";
 *
 * const dispose = watchKeyboardViewport(); // 既定で --keyboard-inset-bottom を設定
 * // コンポーネント破棄時: dispose();
 * ```
 * ```css
 * .bottom-ui {
 *   position: fixed;
 *   left: 0; right: 0;
 *   bottom: calc(env(safe-area-inset-bottom) + var(--keyboard-inset-bottom, 0px));
 * }
 * ```
 * 注意: safe-area-inset-bottom は親と子で二重に適用しないこと（余白過多になる）。
 *
 * 使い方 B: コールバックで状態を受け取る（React の state 反映など）。
 * ```ts
 * const dispose = watchKeyboardViewport({
 *   cssVariable: null, // CSS 変数は使わない
 *   onChange: ({ keyboardInsetBottom, isKeyboardOpen }) => {
 *     setKeyboardInset(keyboardInsetBottom);
 *   },
 * });
 * ```
 *
 * 使い方 C: 要素を直接 transform で持ち上げる（既存 transform と競合しない
 * 場合のみ。競合するなら A を使う）。
 * ```ts
 * const dispose = watchKeyboardViewport({ liftElements: [bottomUiElement] });
 * ```
 */

/** visualViewport から計算したキーボード状態。 */
export interface KeyboardViewportState {
  /**
   * レイアウトビューポート下端からキーボード上端までの高さ（px）。
   * キーボードが閉じていれば 0。下部 UI をこの分だけ持ち上げる。
   */
  keyboardInsetBottom: number;
  /** keyboardInsetBottom がしきい値を超えているか。 */
  isKeyboardOpen: boolean;
  /** visualViewport.height（px）。未対応環境では layoutViewportHeight と同じ。 */
  visualViewportHeight: number;
  /** visualViewport.offsetTop（px）。 */
  visualViewportOffsetTop: number;
  /** window.innerHeight（px）。 */
  layoutViewportHeight: number;
}

export interface KeyboardViewportOptions {
  /** 状態が変わるたびに呼ばれる（初回登録時にも 1 回呼ばれる）。 */
  onChange?: (state: KeyboardViewportState) => void;
  /**
   * 設定する CSS 変数名。既定 "--keyboard-inset-bottom"。
   * null を渡すと CSS 変数を設定しない。
   */
  cssVariable?: string | null;
  /** CSS 変数を設定する要素。既定は document.documentElement。 */
  cssVariableTarget?: HTMLElement;
  /**
   * transform: translateY(-inset) で直接持ち上げる要素（下部 UI のみ）。
   * 解除時に元の transform へ戻す。既存の transform がある要素には使わない。
   */
  liftElements?: readonly HTMLElement[];
  /**
   * キーボードが開いていると判定する inset のしきい値（px）。既定 80。
   * ブラウザのツールバー伸縮など小さな変動を開閉と誤判定しないため。
   */
  openThresholdPx?: number;
}

/**
 * 現在のキーボード inset を 1 回だけ計算する。
 * inset = innerHeight - (visualViewport.height + visualViewport.offsetTop)
 * visualViewport 未対応・SSR 環境では 0 を返す。
 */
export function getKeyboardViewportState(openThresholdPx = 80): KeyboardViewportState {
  if (typeof window === "undefined") {
    return {
      keyboardInsetBottom: 0,
      isKeyboardOpen: false,
      visualViewportHeight: 0,
      visualViewportOffsetTop: 0,
      layoutViewportHeight: 0,
    };
  }
  const layoutViewportHeight = window.innerHeight;
  const vv = window.visualViewport;
  if (!vv) {
    return {
      keyboardInsetBottom: 0,
      isKeyboardOpen: false,
      visualViewportHeight: layoutViewportHeight,
      visualViewportOffsetTop: 0,
      layoutViewportHeight,
    };
  }
  const inset = Math.max(0, layoutViewportHeight - (vv.height + vv.offsetTop));
  // 小数 px のジッタで CSS 変数・再描画が暴れないよう整数化する。
  const keyboardInsetBottom = Math.round(inset);
  return {
    keyboardInsetBottom,
    isKeyboardOpen: keyboardInsetBottom > openThresholdPx,
    visualViewportHeight: vv.height,
    visualViewportOffsetTop: vv.offsetTop,
    layoutViewportHeight,
  };
}

/**
 * visualViewport（resize / scroll）と window resize を監視し、
 * 下部 UI を持ち上げるための inset を通知・反映し続ける。
 *
 * - 登録直後に現在状態を 1 回反映する。
 * - 変化がなければ onChange を呼ばない（無駄な再描画防止）。
 * - 戻り値は解除関数。リスナー解除・CSS 変数削除・transform 復元を行う。
 *   複数回呼んでも安全。
 */
export function watchKeyboardViewport(
  options: KeyboardViewportOptions = {},
): () => void {
  const threshold = options.openThresholdPx ?? 80;
  const cssVariable =
    options.cssVariable === undefined ? "--keyboard-inset-bottom" : options.cssVariable;
  const liftElements = options.liftElements ?? [];

  if (typeof window === "undefined" || typeof document === "undefined") {
    return () => undefined;
  }

  const cssTarget = options.cssVariableTarget ?? document.documentElement;
  const originalTransforms = new Map<HTMLElement, string>();
  for (const element of liftElements) {
    originalTransforms.set(element, element.style.transform);
  }

  let disposed = false;
  let frameId: number | null = null;
  let lastInset: number | null = null;
  let lastOpen: boolean | null = null;

  const apply = (): void => {
    frameId = null;
    if (disposed) return;
    const state = getKeyboardViewportState(threshold);

    if (cssVariable) {
      cssTarget.style.setProperty(cssVariable, `${state.keyboardInsetBottom}px`);
    }
    for (const element of liftElements) {
      element.style.transform =
        state.keyboardInsetBottom > 0
          ? `translateY(${-state.keyboardInsetBottom}px)`
          : (originalTransforms.get(element) ?? "");
    }

    if (state.keyboardInsetBottom !== lastInset || state.isKeyboardOpen !== lastOpen) {
      lastInset = state.keyboardInsetBottom;
      lastOpen = state.isKeyboardOpen;
      options.onChange?.(state);
    }
  };

  // resize / scroll は高頻度に発火するので rAF で 1 フレームにまとめる。
  const scheduleApply = (): void => {
    if (disposed || frameId !== null) return;
    frameId = window.requestAnimationFrame(apply);
  };

  const vv = window.visualViewport;
  vv?.addEventListener("resize", scheduleApply);
  vv?.addEventListener("scroll", scheduleApply);
  window.addEventListener("resize", scheduleApply);
  window.addEventListener("orientationchange", scheduleApply);

  // 初回は即時反映（キーボードを開いた状態でマウントされてもずれない）。
  apply();

  return () => {
    if (disposed) return;
    disposed = true;
    vv?.removeEventListener("resize", scheduleApply);
    vv?.removeEventListener("scroll", scheduleApply);
    window.removeEventListener("resize", scheduleApply);
    window.removeEventListener("orientationchange", scheduleApply);
    if (frameId !== null) {
      window.cancelAnimationFrame(frameId);
      frameId = null;
    }
    if (cssVariable) cssTarget.style.removeProperty(cssVariable);
    for (const element of liftElements) {
      element.style.transform = originalTransforms.get(element) ?? "";
    }
  };
}
