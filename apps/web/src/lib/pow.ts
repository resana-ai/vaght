/** The proof-of-work "captcha": no third-party service (reCAPTCHA is unreliable in Iran). */
export async function solveChallenge(nonce: string, bits: number): Promise<number> {
  const encoder = new TextEncoder();
  for (let counter = 0; ; counter += 1) {
    const digest = new Uint8Array(await crypto.subtle.digest("SHA-256", encoder.encode(`${nonce}:${counter}`)));
    let zeros = 0;
    for (const byte of digest) {
      if (byte === 0) {
        zeros += 8;
        continue;
      }
      zeros += Math.clz32(byte) - 24;
      break;
    }
    if (zeros >= bits) return counter;
    if (counter % 2000 === 1999) await new Promise((resolve) => setTimeout(resolve, 0)); // let the page breathe
  }
}
