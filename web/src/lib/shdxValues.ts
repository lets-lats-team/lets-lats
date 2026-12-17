export function valid(v: unknown): v is number {
  return typeof v === 'number' && Number.isFinite(v) && v >= 0;
}

export function close(v: unknown, expected: number, tolerance = 0.00001) {
  return valid(v) && Math.abs(v - expected) <= tolerance + Number.EPSILON * Math.max(1, v, expected);
}

export function diameter(value: unknown): number | null {
  if (typeof value === 'string' && /^\d+(?:\.\d+)?$/.test(value)) value = Number(value);
  return valid(value) && value > 0 ? value : null;
}
