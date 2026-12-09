import { describe, expect, it } from 'vitest';

import type { Release } from '../types';
import { sortReleasesForDisplay } from '../utils/releaseScoring';

describe('sortReleasesForDisplay', () => {
  it('preserves Prowlarr server order instead of sorting by quality score alone', () => {
    const identified: Release = {
      source: 'prowlarr',
      source_id: 'identified',
      title: 'Dune - Frank Herbert',
      extra: { identity_status: 'identified', custom_score: 100 },
    };
    const uncertain: Release = {
      source: 'prowlarr',
      source_id: 'uncertain',
      title: 'Dune - adaptation',
      extra: { identity_status: 'uncertain', custom_score: 500 },
    };
    const serverOrder = [identified, uncertain];

    const sorted = sortReleasesForDisplay(serverOrder, ['dune'], ['frank herbert']);

    expect(sorted).toBe(serverOrder);
    expect(sorted.map((release) => release.source_id)).toEqual(['identified', 'uncertain']);
  });

  it('preserves server order even when every Prowlarr result is rejected and unscored', () => {
    const rejected: Release = {
      source: 'prowlarr',
      source_id: 'rejected',
      title: 'Dune',
      extra: { identity_status: 'rejected' },
    };
    const anotherRejected: Release = {
      source: 'prowlarr',
      source_id: 'rejected-2',
      title: 'Dune - Frank Herbert',
      extra: { identity_status: 'rejected' },
    };
    const serverOrder = [rejected, anotherRejected];

    expect(sortReleasesForDisplay(serverOrder, ['dune'], ['frank herbert'])).toBe(serverOrder);
  });

  it('uses the local title and author fallback for sources without server ranking', () => {
    const unrelated: Release = {
      source: 'jackett',
      source_id: 'unrelated',
      title: 'Other book',
    };
    const matching: Release = {
      source: 'jackett',
      source_id: 'matching',
      title: 'Dune - Frank Herbert',
      extra: { author: 'Frank Herbert' },
    };

    const sorted = sortReleasesForDisplay([unrelated, matching], ['dune'], ['frank herbert']);

    expect(sorted[0]).toBe(matching);
  });
});
