import { describe, expect, it } from 'vitest';
import { hasVersions } from './PageVersionSelector';

describe('the live pages that have versions', () => {
  it('are the NIRSpec catalog pages and one field\'s imaging page', () => {
    for (const p of ['/nirspec', '/nirspec/', '/nirspec/objects/J1', '/nirspec/metadata/programs/glass', '/nirspec/etc', '/imaging/cosmos', '/imaging/cosmos/']) {
      expect(hasVersions(p), p).toBe(true);
    }
  });
  it('are not the tag lists, the field list, the cutout tool or anything else', () => {
    for (const p of ['/nirspec/tags', '/nirspec/tags/mine', '/imaging', '/imaging/', '/imaging/cosmos/cutouts', '/map', '/', '/nirspecx']) {
      expect(hasVersions(p), p).toBe(false);
    }
  });
});
