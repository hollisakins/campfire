'use client';

/**
 * Deleting a comment. The database keeps the row and decides who may change it
 * (`set_comment_deleted`): its author or an admin deletes, whoever deleted it
 * or an admin restores. The list marks the comment (`onChange`) and shows
 * "Undo" in its place until the list is next read.
 */

import React, { useState } from 'react';
import { Loader2, Trash2 } from 'lucide-react';
import { createClient } from '@/lib/supabase/client';
import { useAuth } from '@/lib/contexts/AuthContext';
import { useReadOnly } from '@/lib/sources/client';
import type { Comment } from '@/lib/types';

interface CommentDeletionProps {
  comment: Pick<Comment, 'id' | 'user_id'>;
  onChange: (id: number, deleted: boolean) => void;
}

function useSetDeleted({ comment, onChange }: CommentDeletionProps, deleted: boolean) {
  const [state, setState] = useState<'idle' | 'pending' | 'failed'>('idle');
  const run = async () => {
    setState('pending');
    const { error } = await createClient().rpc('set_comment_deleted', { p_comment_id: comment.id, p_deleted: deleted });
    if (error) {
      console.error('Error changing comment:', error);
      setState('failed');
      return;
    }
    setState('idle');
    onChange(comment.id, deleted);
  };
  return { state, run };
}

/** Shown to the comment's author and to admins, on the live catalog. */
export function DeleteCommentButton(props: CommentDeletionProps) {
  const { user, userProfile } = useAuth();
  const readOnly = useReadOnly();
  const { state, run } = useSetDeleted(props, true);
  if (readOnly || !user || (user.id !== props.comment.user_id && !userProfile?.is_admin)) return null;
  return (
    <>
      {state === 'failed' && <span role="alert" className="text-xs text-danger">Not deleted</span>}
      <button
        type="button"
        aria-label="Delete comment"
        title="Delete"
        disabled={state === 'pending'}
        onClick={() => { void run(); }}
        className="-my-1 inline-flex h-7 w-7 shrink-0 items-center justify-center rounded text-text-tertiary transition-colors hover:bg-card-hover hover:text-danger disabled:opacity-50"
      >
        {state === 'pending' ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Trash2 className="h-3.5 w-3.5" />}
      </button>
    </>
  );
}

/** What stands in a deleted comment's place. */
export function DeletedComment(props: CommentDeletionProps) {
  const { state, run } = useSetDeleted(props, false);
  return (
    <p role="status" className="text-xs text-text-secondary">
      Comment deleted.{' '}
      <button
        type="button"
        disabled={state === 'pending'}
        onClick={() => { void run(); }}
        className="font-medium text-primary hover:underline disabled:opacity-50"
      >
        Undo
      </button>
      {state === 'failed' && <span role="alert" className="ml-2 text-danger">Not restored</span>}
    </p>
  );
}
