'use client';

import React, { useEffect, useRef } from 'react';
import { Button } from '@/components/ui/Button';
import { ObjectListsSection, type ObjectListsSectionHandle } from '@/components/spectra/ObjectListsSection';
import { ConflictBanner } from '@/components/spectra/inspection/ConflictBanner';
import { useAuth } from '@/lib/contexts/AuthContext';
import { REDSHIFT_QUALITY, getContrastColor } from '@/lib/flags';
import type { InspectionState } from '@/lib/hooks/useInspectionState';
import { Save, Loader2, AlertCircle, CheckCircle } from 'lucide-react';

interface FloatingInspectionPanelProps {
  objectId: number;
  ra: number;
  dec: number;
  inspection: InspectionState;
}

export const FloatingInspectionPanel: React.FC<FloatingInspectionPanelProps> = ({
  objectId,
  ra,
  dec,
  inspection,
}) => {
  const { user, userProfile, canComment, isLinkAccount } = useAuth();
  // Every signed-in CAMPFIRE account sees the panel for the object's tags
  // (read-only for one that may not comment); the redshift controls are inspectors'.
  // Link accounts see no lists at all (select_lists), so nothing to show.
  const visible = !!user && !isLinkAccount;
  const canTag = visible && canComment;
  const canEdit = visible && !!userProfile?.can_inspect;

  const setRedshiftQuality = inspection.setRedshiftQuality;
  const save = inspection.save;
  const { hasChanges, saving, redshiftQuality } = inspection;

  const overrideInputRef = useRef<HTMLInputElement>(null);
  const listsRef = useRef<ObjectListsSectionHandle>(null);

  useEffect(() => {
    if (!canEdit && !canTag) return;
    const handler = (e: KeyboardEvent) => {
      if (e.metaKey || e.ctrlKey || e.altKey) return;
      const target = e.target as HTMLElement | null;
      const tag = target?.tagName;
      if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || target?.isContentEditable) {
        return;
      }
      if (e.key.toLowerCase() === 't') {
        if (!canTag) return;
        e.preventDefault();
        listsRef.current?.openDropdown();
        return;
      }
      if (!canEdit) return;
      if (e.key >= '1' && e.key <= '4') {
        setRedshiftQuality(parseInt(e.key));
        return;
      }
      switch (e.key.toLowerCase()) {
        case 'o':
          e.preventDefault();
          overrideInputRef.current?.focus();
          overrideInputRef.current?.select();
          break;
        case 's':
          if (hasChanges && !saving && redshiftQuality !== 0) {
            e.preventDefault();
            save();
          }
          break;
      }
    };
    document.addEventListener('keydown', handler);
    return () => document.removeEventListener('keydown', handler);
  }, [canEdit, canTag, setRedshiftQuality, save, hasChanges, saving, redshiftQuality]);

  if (!visible) return null;

  const qualityOptions = REDSHIFT_QUALITY.filter(q => q.value > 0);

  return (
    <div className="fixed bottom-4 left-1/2 -translate-x-1/2 z-40 bg-card border border-border rounded-xl shadow-xl px-3 sm:px-5 py-3 w-max max-w-[calc(100vw-1rem)] lg:max-w-5xl">
      {canEdit && inspection.versionConflict && inspection.conflictInfo && (
        <div className="mb-2">
          <ConflictBanner
            conflict={inspection.conflictInfo}
            pendingRedshiftInspected={inspection.redshiftInspected}
            pendingRedshiftQuality={inspection.redshiftQuality}
            onDiscard={() => window.location.reload()}
          />
        </div>
      )}

      {canEdit && !inspection.versionConflict && inspection.saveError && (
        <div className="mb-2 p-2 bg-red-50 dark:bg-red-950 border border-red-200 dark:border-red-900 rounded flex items-center gap-2 text-sm">
          <AlertCircle className="w-4 h-4 text-red-600 dark:text-red-400 flex-shrink-0" />
          <span className="text-red-800 dark:text-red-400">{inspection.saveError}</span>
        </div>
      )}

      {canEdit && inspection.saveSuccess && (
        <div className="mb-2 p-2 bg-green-50 dark:bg-green-950 border border-green-200 dark:border-green-900 rounded flex items-center gap-2 text-sm">
          <CheckCircle className="w-4 h-4 text-green-600 dark:text-green-400 flex-shrink-0" />
          <span className="text-green-800 dark:text-green-400">Saved</span>
        </div>
      )}

      <div className="flex flex-col gap-2">
        <div className="flex items-center justify-center">
          <ObjectListsSection ref={listsRef} objectId={objectId} ra={ra} dec={dec} dropdownPlacement="top" />
        </div>

        {canEdit && (<>
        <div className="h-px bg-border" />

        <div className="flex flex-wrap items-center justify-center gap-x-3 gap-y-2">
          <div className="flex items-center gap-2 text-base">
            <span className="text-text-secondary">z:</span>
            {inspection.redshiftQuality === 1 ? (
              <span className="font-mono text-text-secondary line-through">
                {inspection.currentRedshift?.toFixed(4) ?? '\u2014'}
              </span>
            ) : (
              <span className="font-mono font-semibold text-text-primary">
                {inspection.currentRedshift?.toFixed(4) ?? '\u2014'}
              </span>
            )}
          </div>

          <div className="relative">
            <input
              ref={overrideInputRef}
              type="number"
              step="0.0001"
              value={inspection.redshiftInspected}
              onChange={e => inspection.setRedshiftInspected(e.target.value)}
              placeholder="Override"
              className="w-36 pl-2.5 pr-7 py-1.5 text-sm font-mono border border-border dark:border-border-strong rounded bg-background dark:bg-card-hover text-text-primary placeholder:text-text-tertiary focus:outline-none focus:ring-1 focus:ring-primary [appearance:textfield] [&::-webkit-inner-spin-button]:appearance-none [&::-webkit-outer-spin-button]:appearance-none"
            />
            <kbd className="pointer-events-none absolute right-2 top-1/2 -translate-y-1/2 font-mono text-xs text-text-secondary opacity-60">O</kbd>
          </div>

          <div role="radiogroup" aria-label="Redshift quality" className="flex flex-wrap items-center justify-center gap-1.5">
            {qualityOptions.map(q => {
              const isSelected = inspection.redshiftQuality === q.value;
              return (
                <button
                  key={q.value}
                  type="button"
                  role="radio"
                  aria-checked={isSelected}
                  onClick={() => setRedshiftQuality(q.value)}
                  className={`px-2.5 py-1.5 text-sm font-medium rounded transition-all
                    ${isSelected
                      ? 'ring-2 ring-offset-1 dark:ring-offset-card ring-text-primary'
                      : 'border border-border dark:border-border-strong hover:bg-background dark:hover:bg-card-hover text-text-primary'
                    }`}
                  style={isSelected ? { backgroundColor: q.color, color: getContrastColor(q.color) } : undefined}
                  title={`${q.label} \u2014 ${q.description}`}
                >
                  <kbd className="font-mono text-xs opacity-60 mr-1">{q.value}</kbd>
                  {q.short}
                </button>
              );
            })}
          </div>

          <div className="hidden md:block flex-1" />

          <div className="md:min-w-[88px] flex justify-end">
            {inspection.redshiftQuality === 0 ? (
              <span className="text-sm text-amber-600 dark:text-amber-400 flex items-center gap-1">
                <AlertCircle className="w-3.5 h-3.5" /> Set quality
              </span>
            ) : inspection.hasChanges ? (
              <span className="text-sm text-amber-600 dark:text-amber-400">Unsaved</span>
            ) : null}
          </div>

          <Button
            variant="primary"
            size="sm"
            onClick={() => inspection.save()}
            disabled={!inspection.hasChanges || inspection.saving || inspection.redshiftQuality === 0}
          >
            {inspection.saving ? (
              <Loader2 className="w-4 h-4 animate-spin" />
            ) : (
              <>
                <Save className="w-4 h-4 mr-1" />
                Save
                <kbd className="ml-1.5 font-mono text-xs opacity-70">S</kbd>
              </>
            )}
          </Button>
        </div>
        </>)}
      </div>
    </div>
  );
};
