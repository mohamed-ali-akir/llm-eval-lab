import { describe, expect, it } from "vitest";
import { pourcent } from "./format";

describe("pourcent", () => {
  it("arrondit", () => expect(pourcent(0.876)).toBe("88%"));
  it("gère l'absence de valeur", () => expect(pourcent(null)).toBe("—"));
});
