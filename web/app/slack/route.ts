import { NextResponse } from 'next/server';

// The docs link to /slack, never to the invite itself, so the invite can be
// replaced (SLACK_INVITE_URL in the web container's environment) without
// editing a page. Read per request: a new value needs a restart, not a build.
export const dynamic = 'force-dynamic';

export function GET() {
  const url = process.env.SLACK_INVITE_URL?.trim();
  if (!url || !/^https:\/\//.test(url)) {
    return new NextResponse('Not found', { status: 404 });
  }
  return NextResponse.redirect(url, 302);
}
