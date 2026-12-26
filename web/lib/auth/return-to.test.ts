import { describe, expect, it } from 'vitest';
import { safeReturnTo, withReturnTo } from './return-to';

const O = 'https://campfire-jwst.org';

describe('safeReturnTo', () => {
  it('keeps the path, query and hash of this origin', () => {
    expect(safeReturnTo('/map?field=cosmos&ra=150.1#x', O)).toBe('/map?field=cosmos&ra=150.1#x');
    expect(safeReturnTo(`${O}/cli-auth?code=AB`, O)).toBe('/cli-auth?code=AB');
  });
  it.each([null, '', 'https://evil.com/x', '//evil.com', `${O}//evil.com`, 'javascript:alert(1)', 'http://['])(
    'refuses %s', (param) => expect(safeReturnTo(param, O)).toBe('/'));
  it.each(['/login', '/login?redirect=/x', '/signup?a=1', '/welcome'])(
    'does not return to %s', (param) => expect(safeReturnTo(param, O)).toBe('/'));
  it('is not fooled by a page whose name starts like one', () => {
    expect(safeReturnTo('/login-help', O)).toBe('/login-help');
  });
});

describe('withReturnTo', () => {
  it('carries the page, encoded, and reads back', () => {
    const href = withReturnTo('/signup', '/nirspec?q=[1]&page=2');
    expect(safeReturnTo(new URL(href, O).searchParams.get('redirect'), O)).toBe('/nirspec?q=[1]&page=2');
  });
  it.each([null, '', '/', '/login?redirect=%2Fx', '/signup'])('is the bare page for %s', (target) => {
    expect(withReturnTo('/login', target)).toBe('/login');
  });
});
