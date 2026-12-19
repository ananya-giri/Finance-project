/**
 * Security & formatting utilities for FinIntel React frontend.
 */

export function isSafeHttpUrl(url?: string | null): boolean {
  if (!url || typeof url !== 'string') return false;
  const trimmed = url.trim();
  if (!trimmed || trimmed.length > 2048) return false;
  try {
    const parsed = new URL(trimmed, window.location.origin);
    return parsed.protocol === 'http:' || parsed.protocol === 'https:';
  } catch {
    return false;
  }
}

export function sanitizeTickerInput(raw: string): string {
  return raw.toUpperCase().replace(/[^A-Z0-9._-]/g, '').slice(0, 20);
}
