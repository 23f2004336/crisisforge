/**
 * Client side of the SYNTHETIC water-stage map. The server sends HAND as one byte per pixel:
 * value v = ceil(HAND / 0.05 m) for 0..250, 251 = above 12.5 m, 254 = undetermined, 255 = outside the analysis area.
 * A pixel floods at stage h exactly when v <= round(h / 0.05), the same rule the server uses for its acreage figures.
 */

export const STEP_M = 0.05;
export const MAX_CODE = 250;

export interface AreaRow {
  stage_m: number;
  city_acres: number;
  city_share: number;
  analysis_area_acres: number;
  analysis_area_share: number;
}

export function stageCode(stage: number): number {
  return Math.round(stage / STEP_M);
}

export function isFlooded(code: number, stage: number): boolean {
  return code <= MAX_CODE && code <= stageCode(stage);
}

/** Synthetic water depth bands (stage minus HAND), as RGBA. Purple so it is never mistaken for FEMA's blues. */
export const DEPTH_BANDS: { upTo: number; rgba: [number, number, number, number]; label: string }[] = [
  { upTo: 0.5, rgba: [217, 70, 239, 95], label: "< 0.5 m" },
  { upTo: 1.5, rgba: [192, 38, 211, 140], label: "0.5 to 1.5 m" },
  { upTo: Infinity, rgba: [126, 34, 206, 180], label: "> 1.5 m" },
];

/** RGBA for every possible pixel value at a stage (256 entries x 4 bytes). */
export function colourTable(stage: number): Uint8ClampedArray {
  const lut = new Uint8ClampedArray(256 * 4);
  const sc = stageCode(stage);
  for (let v = 0; v <= MAX_CODE; v++) {
    if (v > sc) continue;
    const depth = (sc - v) * STEP_M;
    const band = DEPTH_BANDS.find((b) => depth < b.upTo) ?? DEPTH_BANDS[DEPTH_BANDS.length - 1];
    lut.set(band.rgba, v * 4);
  }
  return lut;
}

/** Paint the flooded pixels for a stage into `out` (RGBA, 4 bytes per code). */
export function paint(codes: Uint8Array, stage: number, out: Uint8ClampedArray): void {
  const lut = new Uint32Array(colourTable(stage).buffer);
  const dst = new Uint32Array(out.buffer, out.byteOffset, codes.length);
  for (let i = 0; i < codes.length; i++) dst[i] = lut[codes[i]];
}

/** The server's acreage row for a stage (rows are every 0.1 m). */
export function rowAt(curve: AreaRow[], stage: number): AreaRow | undefined {
  let best: AreaRow | undefined;
  for (const r of curve) if (!best || Math.abs(r.stage_m - stage) < Math.abs(best.stage_m - stage)) best = r;
  return best;
}
