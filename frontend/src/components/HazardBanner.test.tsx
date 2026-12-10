import { describe, expect, it } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import { SyntheticBanner, SYNTHETIC_FALLBACK_LABEL } from "./HazardBanner";

describe("SyntheticBanner", () => {
  it("always states that the scenario is synthetic and not a forecast", () => {
    for (const label of [undefined, "", "SYNTHETIC screening scenario. Not a forecast."]) {
      const html = renderToStaticMarkup(<SyntheticBanner label={label} stage={3.5} />);
      expect(html).toContain("Synthetic");
      expect(html).toMatch(/not a forecast/i);
      expect(html).toContain("3.5 m");
      expect(html).not.toMatch(/<button/);       // nothing to close it with
    }
    expect(SYNTHETIC_FALLBACK_LABEL).toMatch(/not a forecast/i);
  });
});
