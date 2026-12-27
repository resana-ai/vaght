import { describe, expect, it } from "vitest";
import { solveChallenge } from "./pow";

async function leadingZeroBits(nonce: string, counter: number): Promise<number> {
  const digest = new Uint8Array(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(`${nonce}:${counter}`)));
  let zeros = 0;
  for (const byte of digest) {
    if (byte === 0) zeros += 8;
    else return zeros + Math.clz32(byte) - 24;
  }
  return zeros;
}

describe("the proof-of-work captcha", () => {
  it("finds a counter whose hash has the asked number of leading zero bits", async () => {
    const counter = await solveChallenge("nonce-1", 10);
    expect(await leadingZeroBits("nonce-1", counter)).toBeGreaterThanOrEqual(10);
  });

  it("is deterministic for a nonce", async () => {
    expect(await solveChallenge("same", 8)).toBe(await solveChallenge("same", 8));
  });

  it("needs nothing for zero bits", async () => {
    expect(await solveChallenge("any", 0)).toBe(0);
  });
});
