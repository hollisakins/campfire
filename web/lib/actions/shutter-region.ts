'use server';

import { createClient } from '@/lib/supabase/server';
import { formatDs9Region, type ShutterRow } from '@/lib/utils/shutter-region';


export interface ShutterRegionResult {
  text?: string;
  filename?: string;
  error?: string;
}

export async function generateShutterRegion(
  objectName: string,
  fovArcsec: number = 5,
): Promise<ShutterRegionResult> {
  const supabase = await createClient();

  const radius = Math.min(30, Math.max(1, fovArcsec));

  const { data: obj, error: objErr } = await supabase
    .from('objects')
    .select('ra, dec, field')
    .eq('object_name', objectName)
    .single();

  if (objErr || !obj) {
    return { error: 'Object not found' };
  }

  const { data, error } = await supabase.rpc('get_nearby_shutters', {
    p_ra: obj.ra,
    p_dec: obj.dec,
    p_radius_arcsec: radius,
    p_field: obj.field,
  });

  if (error) {
    return { error: error.message };
  }

  const shutters = (data ?? []) as ShutterRow[];

  const text = formatDs9Region(shutters, objectName);
  const filename = `${objectName}_shutters.reg`;
  return { text, filename };
}
