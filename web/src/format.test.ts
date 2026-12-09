import { describe, expect, it } from "vitest";
import { estBon, ms, pourcent } from "./format";

describe("pourcent", () => {
  it("arrondit", () => expect(pourcent(0.876)).toBe("88%"));
  it("gère l'absence de valeur", () => expect(pourcent(null)).toBe("—"));
});

describe("estBon", () => {
  it("score : haut = bon", () => expect(estBon(0.9, false)).toBe(true));
  it("hallucination : bas = bon", () => {
    expect(estBon(0.06, true)).toBe(true);
    expect(estBon(0.4, true)).toBe(false);
  });
});

describe("ms", () => {
  it("passe en secondes au-delà d'une seconde", () => expect(ms(1530)).toBe("1.5 s"));
  it("gère l'absence", () => expect(ms(null)).toBe("—"));
});
