// what a server shows when it has no banner of its own: a dark grey gradient with a soft light,
// placed a little differently for each server so two of them side by side don't look identical
export function defaultBanner(id: string): string {
  const n = Number(BigInt(id) % 997n)
  return `radial-gradient(80% 150% at ${12 + (n % 76)}% 0%, rgb(255 255 255 / .18), transparent 65%), linear-gradient(${120 + (n % 60)}deg, #2e2e34, #131316 78%)`
}
