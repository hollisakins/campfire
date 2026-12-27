import { describe, expect, it } from 'vitest';
import { mayComment } from './may-comment';

describe('mayComment (supabase/tests/check_comment_rights.sql pins the same cases)', () => {
  it.each([
    ['an internal account', { is_internal: true }, true],
    ['an admin', { is_admin: true, is_internal: false }, true],
    ['an outside account', { is_internal: false }, false],
    ['a group login', { is_internal: true, is_group_account: true }, false],
    ['a share link', { is_internal: true, is_link_account: true }, false],
    ['no profile', null, false],
  ])('%s: %#', (_, profile, may) => expect(mayComment(profile)).toBe(may));
});
