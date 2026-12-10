import { describe, expect, it } from "vitest";
import { colourTable, isFlooded, paint, rowAt, stageCode } from "./hand";

describe("synthetic stage decoding", () => {
  it("uses the server's rule: code <= round(stage / 0.05)", () => {
    expect(stageCode(3.5)).toBe(70);
    expect(isFlooded(70, 3.5)).toBe(true);   // HAND in (3.45, 3.5]
    expect(isFlooded(71, 3.5)).toBe(false);
    expect(isFlooded(0, 0)).toBe(true);
    expect(isFlooded(254, 10)).toBe(false);  // undetermined never floods
    expect(isFlooded(255, 10)).toBe(false);  // outside the analysis area
    expect(isFlooded(251, 10)).toBe(false);  // above the encoded range
  });

  it("raising the stage never un-floods a pixel (monotone)", () => {
    for (let code = 0; code < 256; code++) {
      let wasFlooded = false;
      for (let s = 0; s <= 10.0001; s += 0.1) {
        const now = isFlooded(code, s);
        expect(wasFlooded && !now).toBe(false);
        wasFlooded = now;
      }
    }
  });

  it("paints flooded pixels with depth-banded colour and leaves the rest transparent", () => {
    const codes = new Uint8Array([0, 60, 69, 70, 71, 254, 255]);
    const out = new Uint8ClampedArray(codes.length * 4);
    paint(codes, 3.5, out);
    const alpha = [...codes].map((_, i) => out[i * 4 + 3]);
    expect(alpha.slice(0, 4).every((a) => a > 0)).toBe(true);
    expect(alpha.slice(4)).toEqual([0, 0, 0]);
    expect(out[3]).toBeGreaterThan(out[2 * 4 + 3]); // 3.5 m deep is darker than 0.05 m deep
    expect(colourTable(0).filter((_, i) => i % 4 === 3 && i > 3).every((a) => a === 0)).toBe(true);
  });

  it("finds the nearest acreage row", () => {
    const curve = [0, 0.1, 0.2].map((s) => ({ stage_m: s, city_acres: s * 10, city_share: 0, analysis_area_acres: 0, analysis_area_share: 0 }));
    expect(rowAt(curve, 0.14)?.stage_m).toBe(0.1);
    expect(rowAt([], 1)).toBeUndefined();
  });
});
