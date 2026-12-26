import { NextRequest, NextResponse } from 'next/server';
import { getRequestPrincipal } from '@/lib/auth/identity';
import { ecsvText, type EcsvColumn } from '@/lib/ecsv';
import { runSql, SqlError } from '@/lib/server/sql';

const NAME = /^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$/;
const KEY = ['instrument', 'field', 'tile', 'filter', 'pixel_scale'] as const;
const NO_STORE = { 'Cache-Control': 'private, no-store' };

/**
 * GET /api/imaging/mosaic-inputs?instrument=&field=&tile=&filter=&pixel_scale=[&epoch=]
 *
 * The exposures a live mosaic was drizzled from, with the WCS each had, as an
 * ECSV file: the mosaic's rows of the SQL table `mosaic_inputs`, read as the
 * caller through the same connection as POST /api/v1/sql. A release has the
 * table among its own (/api/dr/table).
 */
export async function GET(request: NextRequest) {
  const principal = await getRequestPrincipal();
  if (!principal) return NextResponse.json({ error: 'Unauthorized' }, { status: 401, headers: NO_STORE });
  const notFound = () => NextResponse.json({ error: 'Not found' }, { status: 404, headers: NO_STORE });
  if (!principal.access.canReadLive) return notFound();

  const sp = request.nextUrl.searchParams;
  const mosaic = Object.fromEntries(KEY.map((k) => [k, sp.get(k) ?? '']));
  const epoch = sp.get('epoch') || null;
  // the names go into the query as constants: none may hold a quote
  if (!KEY.every((k) => NAME.test(mosaic[k])) || (epoch && !NAME.test(epoch))) {
    return NextResponse.json({ error: 'Invalid mosaic' }, { status: 400, headers: NO_STORE });
  }

  try {
    const described = await runSql(principal.access,
      `SELECT column_name, type, unit, description FROM catalog.model_columns
       WHERE table_name = 'mosaic_inputs' AND 'catalog' = ANY(surfaces) ORDER BY position`);
    const columns = described.rows.map(([name, type, unit, description]) => ({ name, type, unit, description }) as EcsvColumn);
    const result = await runSql(principal.access,
      `SELECT ${columns.map((c) => c.name).join(', ')} FROM mosaic_inputs
       WHERE ${KEY.map((k) => `${k} = '${mosaic[k]}'`).join(' AND ')} AND epoch ${epoch ? `= '${epoch}'` : 'IS NULL'}
       ORDER BY exposure`);
    if (!result.rows.length) return notFound();
    const name = ['mosaic', mosaic.instrument, mosaic.filter, mosaic.field, mosaic.pixel_scale, mosaic.tile, ...(epoch ? [epoch] : []), 'exposures'].join('_');
    return new NextResponse(ecsvText(columns, result.rows, { table: 'mosaic_inputs', ...mosaic, ...(epoch ? { epoch } : {}) }), {
      headers: { ...NO_STORE, 'Content-Type': 'text/plain; charset=utf-8', 'Content-Disposition': `attachment; filename="${name}.ecsv"` },
    });
  } catch (err) {
    if (err instanceof SqlError) return NextResponse.json({ error: err.message }, { status: err.status, headers: NO_STORE });
    console.error('mosaic inputs:', err);
    return NextResponse.json({ error: 'Failed to read the exposures' }, { status: 500, headers: NO_STORE });
  }
}
