import { describe, expect, it } from 'vitest';
import { parseDrTag } from './tag';

describe('parseDrTag', () => {
  it('accepts the database tag shape verbatim', () => {
    expect(parseDrTag('DR2026.1')).toBe('DR2026.1');
    expect(parseDrTag('DR-seed')).toBe('DR-seed');
    expect(parseDrTag('dr-seed')).toBe('dr-seed'); // never lowercased or uppercased
  });
  it('refuses anything else', () => {
    expect(parseDrTag('')).toBeNull();
    expect(parseDrTag('D')).toBeNull();
    expect(parseDrTag('-DR')).toBeNull();
    expect(parseDrTag('DR 1')).toBeNull();
    expect(parseDrTag('DR/1')).toBeNull();
    expect(parseDrTag('../x')).toBeNull();
    expect(parseDrTag('a'.repeat(65))).toBeNull();
    expect(parseDrTag(null)).toBeNull();
    expect(parseDrTag(undefined)).toBeNull();
  });
});
