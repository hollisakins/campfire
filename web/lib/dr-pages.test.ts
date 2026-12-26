import { describe, expect, it } from 'vitest';
import { drPagesAccess, drPagesInNav, drPagesViewer, parseDrPagesMode } from './dr-pages';

const anon = drPagesViewer(null);
const user = drPagesViewer({ isAdmin: false, isLinkAccount: false });
const admin = drPagesViewer({ isAdmin: true, isLinkAccount: false });

describe('parseDrPagesMode', () => {
  it('accepts admin and all, case-insensitively', () => {
    expect(parseDrPagesMode('admin')).toBe('admin');
    expect(parseDrPagesMode(' ALL ')).toBe('all');
  });
  it('is off for anything else', () => {
    expect(parseDrPagesMode(undefined)).toBe('off');
    expect(parseDrPagesMode('')).toBe('off');
    expect(parseDrPagesMode('true')).toBe('off');
  });
});

describe('drPagesAccess', () => {
  it('404s everyone while off', () => {
    for (const v of [anon, user, admin]) expect(drPagesAccess('off', v)).toBe('not-found');
  });
  it('shows admins only in admin mode', () => {
    expect(drPagesAccess('admin', admin)).toBe('show');
    expect(drPagesAccess('admin', user)).toBe('not-found');
    expect(drPagesAccess('admin', anon)).toBe('not-found');
  });
  it('shows signed-in accounts and prompts the signed-out in all mode', () => {
    expect(drPagesAccess('all', user)).toBe('show');
    expect(drPagesAccess('all', admin)).toBe('show');
    expect(drPagesAccess('all', anon)).toBe('sign-in');
  });
  it('shows everyone, signed in or not, in public mode', () => {
    expect(parseDrPagesMode(' Public ')).toBe('public');
    for (const v of [anon, user, admin]) expect(drPagesAccess('public', v)).toBe('show');
    expect(drPagesInNav('public', anon)).toBe(true);
  });
  it('takes a share link for a signed-out visitor', () => {
    expect(drPagesViewer({ isAdmin: false, isLinkAccount: true })).toEqual(anon);
    expect(user).toEqual({ signedIn: true, isAdmin: false });
    expect(admin).toEqual({ signedIn: true, isAdmin: true });
  });
  it('offers the nav entry exactly when the page shows', () => {
    expect(drPagesInNav('admin', admin)).toBe(true);
    expect(drPagesInNav('admin', user)).toBe(false);
    expect(drPagesInNav('all', anon)).toBe(false);
  });
});
