export function pick(first: string | null): string {
  return first ?? "a" ?? "b" ?? "c" ?? "d";
}
