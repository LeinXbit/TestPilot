import { describe, expect, it } from 'vitest';
import { fmtMs, fmtTokens, pct, shortId } from './format';

describe('format helpers', () => {
  it('formats durations in ms and seconds', () => {
    expect(fmtMs(420)).toBe('420 ms');
    expect(fmtMs(1530)).toBe('1.5 s');
    expect(fmtMs(null)).toBe('—');
  });

  it('formats tokens compactly', () => {
    expect(fmtTokens(950)).toBe('950');
    expect(fmtTokens(1530)).toBe('1.5k');
    expect(fmtTokens(2_400_000)).toBe('2.40M');
  });

  it('normalises percentages from 0..1 ratios', () => {
    expect(pct(0.931, 1)).toBe('93.1%');
    expect(pct(93.1, 1)).toBe('93.1%');
  });

  it('shortens ids safely', () => {
    expect(shortId('c301cdc9-b9f7')).toBe('c301cdc9');
    expect(shortId(null)).toBe('—');
  });
});