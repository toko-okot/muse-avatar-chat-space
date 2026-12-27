/**
 * lipsync.ts — 音声駆動リップシンク（母音判定＋口メッシュ変形パラメータ）の雛形。
 *
 * 方針（実地フィードバックに基づく既定）:
 * - 口形は「元の開き口 1 枚のメッシュ変形」で作る。生成した母音別パーツへの
 *   差し替えは、顔に当てた実寸プレビューで承認が取れた場合のみ。
 * - 再生音声のスペクトルから母音（あ/い/う/え/お）を判定し、変形目標へ
 *   平滑化して遷移させる。母音の切り替わりで形が滑らかに移る。
 * - 横幅には上限を必ず付ける。音量は厚み・開き具合にだけ効かせ、大きな声の
 *   「い」で口角が際限なく伸びる（口裂け）状態を作らない。
 * - 音量は対数圧縮＋クランプしてから使う。無音では閉じ口へ戻す。
 *
 * 使い方:
 *   const lip = new LipSyncAnalyzer(analyserNode, { sampleRate: ctx.sampleRate });
 *   // 毎フレーム:
 *   const shape = lip.update();
 *   // shape.scaleX / scaleY を口パーツのメッシュ変形（または拡縮）に適用する。
 *   // scale は元の開き口パーツの bounds に対する倍率。
 *
 * AnalyserNode が無い環境では analyzeSpectrum(freqDb, rms) を直接呼べる。
 * 数値はすべて出発点であり、キャラクター・声ごとに調整すること。
 */

export type Vowel = "a" | "i" | "u" | "e" | "o";
export type MouthState = Vowel | "closed";

export interface MouthShape {
  /** 現在の母音（無音時は "closed"）。 */
  vowel: MouthState;
  /** 開き具合 0..1（音量由来、対数圧縮済み）。 */
  openness: number;
  /** 元の開き口 bounds に対する横倍率（上限でクランプ済み）。 */
  scaleX: number;
  /** 元の開き口 bounds に対する縦倍率。 */
  scaleY: number;
  /** 口角の上がり具合 -1..1（い/えで正、う/おで負寄り）。 */
  cornerLift: number;
  /** 口の厚み（縦方向の実効サイズ目安）。発話中は最小厚みを下回らない。 */
  thickness: number;
}

export interface LipSyncOptions {
  /** AudioContext.sampleRate。ビン番号計算に必須（44.1kHz/48kHz で変わる）。 */
  sampleRate?: number;
  /** AnalyserNode.fftSize（既定 256）。 */
  fftSize?: number;
  /** これ未満の RMS を無音とみなす（既定 0.01）。 */
  silenceRms?: number;
  /** 横倍率の上限（元の口幅比、既定 1.3）。口裂け防止の要。 */
  maxScaleX?: number;
  /** 縦倍率の上限（既定 1.6）。 */
  maxScaleY?: number;
  /**
   * 顔幅に対する口幅の上限比（任意）。mouthToFaceRatio と併せて指定すると
   * maxScaleX より厳しい方でクランプする。例: 顔幅の 0.45 まで。
   */
  maxWidthRatioOfFace?: number;
  /** 元の口幅 ÷ 顔幅（maxWidthRatioOfFace 使用時に必要）。 */
  mouthToFaceRatio?: number;
  /** 発話中の最小厚み（scaleY 換算、既定 0.18）。 */
  minThickness?: number;
  /** 変形の平滑化係数 0..1（大きいほど速く追従、既定 0.45）。 */
  smoothing?: number;
  /**
   * 母音切り替えのヒステリシス。候補母音のスコアが現母音の
   * この倍率を超えるか、switchFrames フレーム連続で勝った場合のみ切り替える。
   */
  hysteresisMargin?: number;
  /** 母音切り替えに必要な連続勝利フレーム数（既定 3）。 */
  switchFrames?: number;
}

interface VowelTarget {
  scaleX: number;
  scaleY: number;
  cornerLift: number;
}

/**
 * 母音ごとの変形目標（出発点）。
 * あ=縦に大きく、い=横広で平たく、う=窄めて丸く、え=横広で浅く、お=窄めて縦長。
 */
export const VOWEL_TARGETS: Record<Vowel, VowelTarget> = {
  a: { scaleX: 1.05, scaleY: 1.5, cornerLift: 0.0 },
  i: { scaleX: 1.28, scaleY: 0.45, cornerLift: 0.6 },
  u: { scaleX: 0.55, scaleY: 0.7, cornerLift: -0.3 },
  e: { scaleX: 1.2, scaleY: 0.65, cornerLift: 0.4 },
  o: { scaleX: 0.7, scaleY: 1.15, cornerLift: -0.2 },
};

export const CLOSED_TARGET: VowelTarget = {
  scaleX: 1.0,
  scaleY: 0.08,
  cornerLift: 0.0,
};

const VOWELS: Vowel[] = ["a", "i", "u", "e", "o"];

function clamp(value: number, min: number, max: number): number {
  return Math.min(max, Math.max(min, value));
}

/** RMS を対数圧縮して 0..1 の開き具合にする。大きな声で際限なく開かない。 */
export function levelFromRms(rms: number, silenceRms = 0.01): number {
  if (!Number.isFinite(rms) || rms <= silenceRms) return 0;
  const db = 20 * Math.log10(rms);
  // -40dB..-6dB を 0..1 へ。-6dB 以上は頭打ち。
  return clamp((db + 40) / 34, 0, 1);
}

/** 周波数帯域 [lowHz, highHz) の平均エネルギー（線形振幅）。 */
export function bandEnergy(
  freqDb: Float32Array,
  sampleRate: number,
  fftSize: number,
  lowHz: number,
  highHz: number,
): number {
  const binHz = sampleRate / fftSize;
  const start = Math.max(0, Math.floor(lowHz / binHz));
  const end = Math.min(freqDb.length, Math.ceil(highHz / binHz));
  if (end <= start) return 0;
  let sum = 0;
  for (let i = start; i < end; i++) {
    const db = freqDb[i];
    if (Number.isFinite(db)) sum += Math.pow(10, db / 20);
  }
  return sum / (end - start);
}

export interface BandFeatures {
  /** 300〜700Hz（あ/お/う の基盤）。 */
  low: number;
  /** 700〜1200Hz（あ/え/お）。 */
  mid: number;
  /** 1500〜3800Hz（い/え の高域。声によっては 3.2〜3.4kHz 付近が強い）。 */
  high: number;
  /** 3800〜6000Hz（い の補助）。 */
  veryHigh: number;
}

export function bandFeatures(
  freqDb: Float32Array,
  sampleRate: number,
  fftSize: number,
): BandFeatures {
  return {
    low: bandEnergy(freqDb, sampleRate, fftSize, 300, 700),
    mid: bandEnergy(freqDb, sampleRate, fftSize, 700, 1200),
    high: bandEnergy(freqDb, sampleRate, fftSize, 1500, 3800),
    veryHigh: bandEnergy(freqDb, sampleRate, fftSize, 3800, 6000),
  };
}

/**
 * 帯域特徴から母音スコアを計算する（大きいほどその母音らしい）。
 * 声質で最適な重みは変わるため、持続母音テストで確認して調整すること。
 */
export function vowelScores(f: BandFeatures): Record<Vowel, number> {
  const total = f.low + f.mid + f.high + f.veryHigh + 1e-9;
  const low = f.low / total;
  const mid = f.mid / total;
  const high = f.high / total;
  const veryHigh = f.veryHigh / total;
  return {
    // あ: 低〜中域が強く、高域もそこそこある（高域の有無が お との分かれ目）。
    a: low * 0.8 + mid * 1.0 + high * 0.8 + Math.min(high * 4, 0.15),
    // い: 高域が支配的で低域が弱い。
    i: high * 1.8 + veryHigh * 1.2 - low * 0.6,
    // う: 低域のみで中・高域が弱い。
    u: low * 1.8 - mid * 0.5 - high * 0.8,
    // え: 中域＋高域。
    e: mid * 1.3 + high * 1.3 - veryHigh * 0.2,
    // お: 低〜中域で高域が弱い（うより中域があり、あより高域がない）。
    o: low * 1.3 + mid * 1.0 - high * 0.7 + Math.max(0, 0.1 - high * 2),
  };
}

export function classifyVowel(f: BandFeatures): Vowel {
  const scores = vowelScores(f);
  let best: Vowel = "a";
  for (const v of VOWELS) {
    if (scores[v] > scores[best]) best = v;
  }
  return best;
}

export class LipSyncAnalyzer {
  private analyser: AnalyserNode | null;
  private sampleRate: number;
  private fftSize: number;
  private silenceRms: number;
  private maxScaleX: number;
  private maxScaleY: number;
  private minThickness: number;
  private smoothing: number;
  private hysteresisMargin: number;
  private switchFrames: number;

  private freqDb: Float32Array;
  private timeDomain: Float32Array;

  private currentVowel: MouthState = "closed";
  private candidateVowel: Vowel | null = null;
  private candidateFrames = 0;
  private shape: MouthShape = {
    vowel: "closed",
    openness: 0,
    scaleX: CLOSED_TARGET.scaleX,
    scaleY: CLOSED_TARGET.scaleY,
    cornerLift: 0,
    thickness: CLOSED_TARGET.scaleY,
  };

  constructor(analyser: AnalyserNode | null, options: LipSyncOptions = {}) {
    this.analyser = analyser;
    this.sampleRate = options.sampleRate ?? 48000;
    this.fftSize = options.fftSize ?? analyser?.fftSize ?? 256;
    this.silenceRms = options.silenceRms ?? 0.01;
    this.maxScaleY = options.maxScaleY ?? 1.6;
    this.minThickness = options.minThickness ?? 0.18;
    this.smoothing = clamp(options.smoothing ?? 0.45, 0.01, 1);
    this.hysteresisMargin = options.hysteresisMargin ?? 1.15;
    this.switchFrames = Math.max(1, options.switchFrames ?? 3);

    let maxScaleX = options.maxScaleX ?? 1.3;
    if (
      options.maxWidthRatioOfFace !== undefined &&
      options.mouthToFaceRatio !== undefined &&
      options.mouthToFaceRatio > 0
    ) {
      // 顔幅比の上限を元の口幅比へ換算し、厳しい方を採用する。
      maxScaleX = Math.min(
        maxScaleX,
        options.maxWidthRatioOfFace / options.mouthToFaceRatio,
      );
    }
    this.maxScaleX = Math.max(0.1, maxScaleX);

    this.freqDb = new Float32Array(this.fftSize / 2);
    this.timeDomain = new Float32Array(this.fftSize);
  }

  /** AnalyserNode から読み取って現在の口形を返す。毎フレーム呼ぶ。 */
  update(): MouthShape {
    if (!this.analyser) return this.shape;
    // getFloatFrequencyData / getFloatTimeDomainData は lib.dom の型が
    // Float32Array<ArrayBuffer> を要求するため、通常の Float32Array を渡す。
    this.analyser.getFloatFrequencyData(
      this.freqDb as Float32Array<ArrayBuffer>,
    );
    this.analyser.getFloatTimeDomainData(
      this.timeDomain as Float32Array<ArrayBuffer>,
    );
    let sumSq = 0;
    for (let i = 0; i < this.timeDomain.length; i++) {
      sumSq += this.timeDomain[i] * this.timeDomain[i];
    }
    const rms = Math.sqrt(sumSq / Math.max(1, this.timeDomain.length));
    return this.analyzeSpectrum(this.freqDb, rms);
  }

  /** スペクトル（dB）と RMS から口形を更新する。テスト・非 Analyser 環境用。 */
  analyzeSpectrum(freqDb: Float32Array, rms: number): MouthShape {
    const level = levelFromRms(rms, this.silenceRms);

    if (level <= 0) {
      // 無音では即座に閉じ口へ戻す（平滑化でダラダラ開いたままにしない）。
      this.currentVowel = "closed";
      this.candidateVowel = null;
      this.candidateFrames = 0;
      this.shape = {
        vowel: "closed",
        openness: 0,
        scaleX: CLOSED_TARGET.scaleX,
        scaleY: CLOSED_TARGET.scaleY,
        cornerLift: 0,
        thickness: CLOSED_TARGET.scaleY,
      };
      return this.shape;
    }

    const features = bandFeatures(freqDb, this.sampleRate, this.fftSize);
    const scores = vowelScores(features);
    const best = classifyVowel(features);
    this.updateVowelWithHysteresis(best, scores);

    const vowel: Vowel =
      this.currentVowel === "closed" ? best : this.currentVowel;
    const target = VOWEL_TARGETS[vowel];

    // 音量は厚み・開き具合にだけ効かせる。横幅は母音目標で決まり、
    // 音量では伸ばさない（大きな声の「い」の口裂け防止）。
    const targetScaleX = clamp(target.scaleX, 0.1, this.maxScaleX);
    const speakingScaleY = Math.max(
      this.minThickness,
      target.scaleY * (0.35 + 0.65 * level),
    );
    const targetScaleY = clamp(speakingScaleY, this.minThickness, this.maxScaleY);

    const k = this.smoothing;
    const scaleX = clamp(
      this.shape.scaleX + (targetScaleX - this.shape.scaleX) * k,
      0.1,
      this.maxScaleX,
    );
    const scaleY = clamp(
      this.shape.scaleY + (targetScaleY - this.shape.scaleY) * k,
      this.minThickness,
      this.maxScaleY,
    );
    const cornerLift =
      this.shape.cornerLift + (target.cornerLift - this.shape.cornerLift) * k;

    this.shape = {
      vowel,
      openness: level,
      scaleX,
      scaleY,
      cornerLift: clamp(cornerLift, -1, 1),
      thickness: Math.max(this.minThickness, scaleY),
    };
    return this.shape;
  }

  private updateVowelWithHysteresis(
    best: Vowel,
    scores: Record<Vowel, number>,
  ): void {
    if (this.currentVowel === "closed" || this.currentVowel === best) {
      this.currentVowel = best;
      this.candidateVowel = null;
      this.candidateFrames = 0;
      return;
    }
    const current = this.currentVowel;
    // スコア差が十分大きければ即切り替え、小さければ連続勝利を待つ。
    if (scores[best] > scores[current] * this.hysteresisMargin) {
      this.currentVowel = best;
      this.candidateVowel = null;
      this.candidateFrames = 0;
      return;
    }
    if (this.candidateVowel === best) {
      this.candidateFrames += 1;
    } else {
      this.candidateVowel = best;
      this.candidateFrames = 1;
    }
    if (this.candidateFrames >= this.switchFrames) {
      this.currentVowel = best;
      this.candidateVowel = null;
      this.candidateFrames = 0;
    }
  }

  reset(): void {
    this.currentVowel = "closed";
    this.candidateVowel = null;
    this.candidateFrames = 0;
    this.shape = {
      vowel: "closed",
      openness: 0,
      scaleX: CLOSED_TARGET.scaleX,
      scaleY: CLOSED_TARGET.scaleY,
      cornerLift: 0,
      thickness: CLOSED_TARGET.scaleY,
    };
  }
}
