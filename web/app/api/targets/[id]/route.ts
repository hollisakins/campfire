import { NextResponse } from 'next/server';

/**
 * PATCH /api/targets/[id]
 *
 * Removed — inspection state lives on objects now. Use PATCH
 * /api/objects/[id]/inspect or PATCH /api/spectra/[id]/mark.
 */
export async function PATCH() {
  return NextResponse.json(
    {
      error: 'gone',
      message:
        'Target inspection has moved to PATCH /api/objects/[id]/inspect. ' +
        'A spectrum\'s do-not-use mark goes to PATCH /api/spectra/[id]/mark.',
    },
    { status: 410 }
  );
}
