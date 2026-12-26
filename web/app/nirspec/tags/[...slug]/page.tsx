'use client';

import React, { useState } from 'react';
import Link from 'next/link';
import { SignInLink } from '@/components/auth/SignInLink';
import { useParams, useRouter } from 'next/navigation';
import { useQueryClient } from '@tanstack/react-query';
import { Breadcrumbs } from '@/components/ui/Breadcrumbs';
import { Card } from '@/components/ui/Card';
import { Button } from '@/components/ui/Button';
import { AddFromCatalogDialog } from '@/components/lists/AddFromCatalogDialog';
import { ListBadge } from '@/components/lists/ListBadge';
import { ListForm } from '@/components/lists/ListForm';
import { ListMembersTable } from '@/components/lists/ListMembersTable';
import { useListDetailQuery } from '@/lib/hooks/useListsQuery';
import { deleteList, leaveSharedList } from '@/lib/actions/lists';
import { useAuth } from '@/lib/contexts/AuthContext';
import {
  LogIn,
  Loader2,
  Tag,
  ExternalLink,
  Edit2,
  Trash2,
  User,
  Users,
  Calendar,
  Hash,
  LogOut,
} from 'lucide-react';

export default function ListDetailPage() {
  const params = useParams();
  const router = useRouter();
  const slug = Array.isArray(params.slug) ? params.slug.join('/') : (params.slug as string);
  const { user, userProfile, loading: authLoading } = useAuth();
  const queryClient = useQueryClient();

  const [page, setPage] = useState(1);
  const [isEditing, setIsEditing] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [leaving, setLeaving] = useState(false);
  const [addingFromCatalog, setAddingFromCatalog] = useState(false);

  const { data, isLoading, refetch } = useListDetailQuery(slug, page, !authLoading && !!user);
  const list = data?.list ?? null;
  const members = data?.members ?? [];
  const totalMembers = data?.totalMembers ?? 0;
  const error = data?.error ?? null;

  const isOwner = !!user && !!list && list.created_by === user.id;
  const canManage = isOwner && !list?.is_system;

  /** The tag is gone for this viewer: no list still offers it. */
  const forgetTag = () => {
    queryClient.removeQueries({ queryKey: ['listDetail', slug] });
    for (const key of ['listsOverview', 'myLists', 'listsMembership', 'availableLists']) {
      queryClient.invalidateQueries({ queryKey: [key] });
    }
    router.push('/nirspec/tags');
  };

  const handleDelete = async () => {
    if (!list || !confirm(`Delete "${list.name}"? This will remove all memberships. This cannot be undone.`)) {
      return;
    }
    setDeleting(true);
    const result = await deleteList(list.id);
    if (result.error) {
      alert(result.error);
      setDeleting(false);
    } else {
      forgetTag();
    }
  };

  const handleLeave = async () => {
    if (!list || !confirm(`Leave "${list.name}"? You will lose access unless it is public or shared with you again.`)) {
      return;
    }
    setLeaving(true);
    const result = await leaveSharedList(list.id);
    if (result.error) {
      alert(result.error);
      setLeaving(false);
    } else {
      forgetTag();
    }
  };

  const handleAdded = () => {
    for (const key of ['listDetail', 'listsOverview', 'myLists', 'listsMembership']) {
      queryClient.invalidateQueries({ queryKey: [key] });
    }
  };

  const breadcrumbs = [
    { label: 'CAMPFIRE', href: '/' },
    { label: 'NIRSpec', href: '/nirspec' },
    { label: 'Tags', href: '/nirspec/tags' },
    { label: list?.name ?? slug },
  ];

  if (!authLoading && !user) {
    return (
      <div className="container mx-auto px-4 py-8">
        <Breadcrumbs items={breadcrumbs} className="mb-6" />
        <div className="flex flex-col items-center justify-center py-16 text-center">
          <div className="w-16 h-16 bg-card rounded-full flex items-center justify-center mb-6">
            <LogIn className="w-8 h-8 text-text-secondary" />
          </div>
          <h2 className="text-2xl font-semibold text-text-primary mb-2">
            Sign in to view this tag
          </h2>
          <SignInLink
            className="inline-flex items-center gap-2 px-6 py-3 bg-primary text-on-primary rounded-lg hover:bg-primary-hover transition-colors mt-4"
          >
            <LogIn className="w-5 h-5" />
            Sign In
          </SignInLink>
        </div>
      </div>
    );
  }

  if (isLoading || authLoading) {
    return (
      <div className="container mx-auto px-4 py-8">
        <Breadcrumbs items={breadcrumbs} className="mb-6" />
        <div className="flex items-center justify-center py-16">
          <Loader2 className="w-8 h-8 animate-spin text-primary" />
          <span className="ml-3 text-text-secondary">Loading tag...</span>
        </div>
      </div>
    );
  }

  if (error || !list) {
    return (
      <div className="container mx-auto px-4 py-8">
        <Breadcrumbs items={breadcrumbs} className="mb-6" />
        <div className="bg-red-50 dark:bg-red-950 border border-red-200 dark:border-red-900 rounded-lg p-4">
          <p className="text-red-800 dark:text-red-400">{error || 'Tag not found'}</p>
        </div>
      </div>
    );
  }

  return (
    <div className="container mx-auto px-4 py-8">
      <Breadcrumbs items={breadcrumbs} className="mb-6" />

      <div className="max-w-5xl mx-auto space-y-6">
        {/* Header */}
        <Card className="p-6">
          {isEditing ? (
            <ListForm
              mode="edit"
              list={list}
              onSuccess={() => {
                setIsEditing(false);
                refetch();
              }}
              onCancel={() => setIsEditing(false)}
            />
          ) : (
            <>
              <div className="flex items-start justify-between mb-4">
                <div className="flex items-center gap-3">
                  {list.icon && <span className="text-2xl">{list.icon}</span>}
                  {list.color && !list.icon && (
                    <span
                      className="w-6 h-6 rounded-full flex-shrink-0"
                      style={{ backgroundColor: list.color }}
                    />
                  )}
                  <div>
                    <h1 className="text-2xl font-bold text-text-primary">
                      {list.name}
                    </h1>
                    <div className="mt-1 flex items-center gap-2">
                      <span className="text-sm font-mono text-text-secondary">#{list.slug}</span>
                      <ListBadge visibility={list.visibility} isSystem={list.is_system} size="md" />
                      {!isOwner && list.shared_role && (
                        <span className="inline-flex items-center gap-1 rounded-full font-medium text-xs px-2 py-0.5 bg-violet-50 dark:bg-violet-950 text-violet-700 dark:text-violet-300">
                          <Users className="w-3 h-3" />
                          Shared with you · {list.shared_role === 'editor' ? 'can edit' : 'can view'}
                        </span>
                      )}
                    </div>
                  </div>
                </div>

                {canManage && (
                  <div className="flex items-center gap-2">
                    <Button variant="secondary" size="sm" onClick={() => setIsEditing(true)}>
                      <Edit2 className="w-4 h-4 mr-1" />
                      Edit
                    </Button>
                    <Button
                      variant="secondary"
                      size="sm"
                      onClick={handleDelete}
                      disabled={deleting}
                      className="text-red-600 dark:text-red-400 hover:bg-red-50 dark:hover:bg-red-950"
                    >
                      {deleting ? (
                        <Loader2 className="w-4 h-4 animate-spin" />
                      ) : (
                        <Trash2 className="w-4 h-4" />
                      )}
                    </Button>
                  </div>
                )}

                {!isOwner && list.shared_role && (
                  <Button
                    variant="secondary"
                    size="sm"
                    onClick={handleLeave}
                    disabled={leaving}
                    title="Remove your access to this shared tag"
                  >
                    {leaving ? (
                      <Loader2 className="w-4 h-4 animate-spin mr-1" />
                    ) : (
                      <LogOut className="w-4 h-4 mr-1" />
                    )}
                    Leave
                  </Button>
                )}
              </div>

              {list.description && (
                <p className="text-text-secondary mb-4">
                  {list.description}
                </p>
              )}

              <div className="flex flex-wrap items-center gap-4 text-sm text-text-secondary">
                <span className="inline-flex items-center gap-1.5">
                  <Hash className="w-4 h-4" />
                  {totalMembers.toLocaleString()} {totalMembers === 1 ? 'object' : 'objects'}
                </span>
                {list.creator_name && (
                  <span className="inline-flex items-center gap-1.5">
                    <User className="w-4 h-4" />
                    {list.creator_name}
                  </span>
                )}
                <span className="inline-flex items-center gap-1.5">
                  <Calendar className="w-4 h-4" />
                  Created {new Date(list.created_at).toLocaleDateString()}
                </span>
              </div>

              {/* Action buttons */}
              <div className="mt-4 pt-4 border-t border-border">
                <Link
                  href={`/nirspec?view=objects&tags=${list.id}`}
                  className="inline-flex items-center gap-2 px-4 py-2 text-sm font-medium bg-primary text-on-primary rounded-lg hover:bg-primary-hover transition-colors"
                >
                  <ExternalLink className="w-4 h-4" />
                  View in NIRSpec
                </Link>
              </div>
            </>
          )}
        </Card>

        {/* Members Table */}
        <div>
          <div className="mb-4 flex items-center justify-between">
            <h2 className="text-lg font-semibold text-text-primary flex items-center gap-2">
              <Tag className="w-5 h-5 text-primary" />
              Members
            </h2>
            {canManage && userProfile?.can_comment && (
              <button
                type="button"
                onClick={() => setAddingFromCatalog(true)}
                className="px-2 py-1.5 text-sm text-text-secondary hover:text-text-primary transition-colors"
              >
                Add from a catalog
              </button>
            )}
          </div>
          <ListMembersTable
            members={members}
            totalMembers={totalMembers}
            page={page}
            pageSize={50}
            onPageChange={setPage}
          />
        </div>
      </div>

      {addingFromCatalog && (
        <AddFromCatalogDialog
          list={list}
          onClose={() => setAddingFromCatalog(false)}
          onAdded={handleAdded}
        />
      )}
    </div>
  );
}
