'use client';

import React from 'react';
import { DQ_FLAGS } from '@/lib/flags';
import type { ObjectDetail } from '@/lib/types';

interface MemberSpectraTableProps {
  object: ObjectDetail;
}

/**
 * Compact summary table for the inspection dashboard right panel.
 * One row per member spectrum (across all member targets) showing
 * grating, observation, z_auto, SNR, DQ, and the photometric redshift (with
 * its 68% range) last, when the object has one. Read-only — DQ editing happens
 * on the object detail page's spectrum cards.
 */
export const MemberSpectraTable: React.FC<MemberSpectraTableProps> = ({ object }) => {
  const rows = object.member_targets.flatMap(m =>
    m.spectra.map(s => ({
      key: `${m.target_name}::${s.grating}`,
      grating: s.grating,
      observation: m.observation,
      programSlug: m.program_slug,
      snr: s.signal_to_noise,
      zAuto: s.redshift_auto,
      dqMask: s.dq_flags ?? 0,
      isSelected: object.redshift_auto != null && s.redshift_auto != null
        && Math.abs(s.redshift_auto - object.redshift_auto) < 1e-6,
    }))
  );

  if (rows.length === 0) return null;

  return (
    <div className="px-4 py-3 border-b border-border">
      <h3 className="text-xs font-semibold text-text-secondary uppercase mb-2">
        Member spectra ({rows.length})
      </h3>
      <div className="overflow-x-auto">
        <table className="w-full text-[11px]">
          <thead className="bg-table-header">
            <tr className="text-text-secondary">
              <th className="text-left font-medium pb-1 pr-2">Grating</th>
              <th className="text-left font-medium pb-1 pr-2">Obs</th>
              <th className="text-right font-medium pb-1 pr-2">z_auto</th>
              <th className="text-right font-medium pb-1 pr-2">S/N</th>
              <th className="text-left font-medium pb-1">DQ</th>
            </tr>
          </thead>
          <tbody>
            {rows.map(r => {
              const dqDefs = DQ_FLAGS.filter(f => (r.dqMask & f.value) !== 0);
              return (
                <tr key={r.key} className="border-t border-border/30">
                  <td className="py-1 pr-2 font-mono text-text-primary">
                    {r.grating}
                    {r.isSelected && (
                      <span className="ml-1 text-emerald-600 dark:text-emerald-400" title="Drives objects.redshift_auto">
                        ★
                      </span>
                    )}
                  </td>
                  <td className="py-1 pr-2 text-text-secondary truncate max-w-[80px]" title={`${r.programSlug} · ${r.observation}`}>
                    {r.observation}
                  </td>
                  <td className="py-1 pr-2 text-right font-mono text-text-primary">
                    {r.zAuto != null ? r.zAuto.toFixed(4) : '—'}
                  </td>
                  <td className="py-1 pr-2 text-right font-mono text-text-primary">
                    {r.snr != null ? r.snr.toFixed(1) : '—'}
                  </td>
                  <td className="py-1">
                    {dqDefs.length === 0 ? (
                      <span className="text-text-secondary dark:text-text-tertiary">—</span>
                    ) : (
                      <div className="flex flex-wrap gap-0.5">
                        {dqDefs.map(f => (
                          <span
                            key={f.key}
                            className="inline-block px-1 rounded text-[9px] font-medium"
                            style={{ backgroundColor: f.color, color: '#1a1a1a' }}
                            title={f.label}
                          >
                            {f.short}
                          </span>
                        ))}
                      </div>
                    )}
                  </td>
                </tr>
              );
            })}
            {object.photo_z != null && (
              <tr className="border-t border-border">
                <td className="py-1 pr-2 text-text-primary">Photo-z</td>
                <td
                  className="py-1 pr-2 text-text-secondary truncate max-w-[80px]"
                  title={object.photometry?.catalog_name}
                >
                  {object.photometry?.catalog_name ?? '—'}
                </td>
                <td className="py-1 pr-2 text-right font-mono text-text-primary">
                  {object.photo_z.toFixed(4)}
                </td>
                <td colSpan={2} className="py-1 font-mono text-text-secondary whitespace-nowrap">
                  {object.photo_z_err_lo != null && object.photo_z_err_hi != null && (
                    <>({object.photo_z_err_lo.toFixed(2)}&ndash;{object.photo_z_err_hi.toFixed(2)})</>
                  )}
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>
    </div>
  );
};
