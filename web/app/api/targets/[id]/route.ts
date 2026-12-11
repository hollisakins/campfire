import { NextResponse } from 'next/server';

/**
 * PATCH /api/targets/[id]
 *
 * Removed — inspection state lives on objects now. Use PATCH
 * /api/objects/[id]/inspect or PATCH /api/spectra/[id]/dq.
 */
export async function PATCH() {
  return NextResponse.json(
    {
      error: 'gone',
      message:
        'Target inspection has moved to PATCH /api/objects/[id]/inspect. ' +
        'Per-spectrum DQ flags go to PATCH /api/spectra/[id]/dq.',
    },
    { status: 410 }
  );
}
