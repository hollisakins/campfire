'use client';

import React, { useState, useEffect, useCallback, useMemo } from 'react';
import { Card } from '@/components/ui/Card';
import { Button } from '@/components/ui/Button';
import { TablePagination } from '@/components/ui/TablePagination';
import {
  Loader2,
  RefreshCw,
  Shield,
  ShieldOff,
  Trash2,
  ChevronDown,
  ChevronUp,
  Check,
  Mail,
  X,
  UserPlus,
  Users,
  Eye,
  EyeOff,
  Dices,
  Copy,
  Search,
  UserX,
} from 'lucide-react';
import type { Program } from '@/lib/types';
import type { AdminUserRow, OrphanAuthUser } from '@/app/api/users/route';

type UserWithAccess = AdminUserRow;

interface PendingInvite {
  id: number;
  email: string;
  program_slugs: string[];
  is_admin: boolean;
  can_comment: boolean;
  can_inspect: boolean;
  is_internal: boolean;
  invited_by: string;
  invited_by_name: string | null;
  created_at: string;
}

export default function AdminUsersPage() {
  const [users, setUsers] = useState<UserWithAccess[]>([]);
  const [programs, setPrograms] = useState<Program[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [expandedUser, setExpandedUser] = useState<string | null>(null);
  const [savingUser, setSavingUser] = useState<string | null>(null);
  const [orphans, setOrphans] = useState<OrphanAuthUser[]>([]);
  const [authUnavailable, setAuthUnavailable] = useState(false);
  const [showOrphans, setShowOrphans] = useState(false);
  const [query, setQuery] = useState('');
  const [pageIndex, setPageIndex] = useState(0);
  const [pageSize, setPageSize] = useState(25);

  // Invite state
  const [invites, setInvites] = useState<PendingInvite[]>([]);
  const [showInviteForm, setShowInviteForm] = useState(false);
  const [inviteEmail, setInviteEmail] = useState('');
  const [inviteProgramSlugs, setInviteProgramSlugs] = useState<string[]>([]);
  const [inviteIsAdmin, setInviteIsAdmin] = useState(false);
  const [inviteCanComment, setInviteCanComment] = useState(true);
  const [inviteCanInspect, setInviteCanInspect] = useState(false);
  const [inviteIsInternal, setInviteIsInternal] = useState(true);
  const [sendingInvite, setSendingInvite] = useState(false);
  const [inviteError, setInviteError] = useState<string | null>(null);
  const [resendingInvite, setResendingInvite] = useState<number | null>(null);

  // Group account creation state
  const [showGroupForm, setShowGroupForm] = useState(false);
  const [groupName, setGroupName] = useState('');
  const [groupEmail, setGroupEmail] = useState('');
  const [groupUsername, setGroupUsername] = useState('');
  const [groupPassword, setGroupPassword] = useState('');
  const [showGroupPassword, setShowGroupPassword] = useState(false);
  const [groupProgramSlugs, setGroupProgramSlugs] = useState<string[]>([]);
  const [groupCanComment, setGroupCanComment] = useState(true);
  const [groupCanInspect, setGroupCanInspect] = useState(false);
  const [groupIsInternal, setGroupIsInternal] = useState(true);
  const [creatingGroup, setCreatingGroup] = useState(false);
  const [groupError, setGroupError] = useState<string | null>(null);
  // Captured at creation time so the credentials survive the form reset — the
  // password is not stored anywhere else and cannot be recovered later.
  const [groupSuccess, setGroupSuccess] = useState<{
    name: string;
    username: string;
    email: string;
    password: string;
  } | null>(null);
  const [credsCopied, setCredsCopied] = useState(false);

  // Program access and inspection rights each make an account internal (the
  // database's rule), so the box follows them.
  const inviteMustBeInternal = inviteProgramSlugs.length > 0 || inviteCanInspect;
  const groupMustBeInternal = groupProgramSlugs.length > 0 || groupCanInspect;

  const fetchInvites = useCallback(async () => {
    try {
      const response = await fetch('/api/admin/invites');
      const data = await response.json();
      if (response.ok) {
        setInvites(data.invites || []);
      }
    } catch (err) {
      console.error('Error fetching invites:', err);
    }
  }, []);

  // Dashboard quick-action intent: /admin/users?new=invite|group opens the
  // matching inline form on mount. Read from window.location (not
  // useSearchParams) to avoid the Suspense-boundary requirement.
  useEffect(() => {
    const intent = new URLSearchParams(window.location.search).get('new');
    if (intent === 'invite') setShowInviteForm(true);
    else if (intent === 'group') setShowGroupForm(true);
  }, []);

  const fetchUsers = useCallback(async () => {
    setLoading(true);
    setError(null);

    try {
      const response = await fetch('/api/users');
      const data = await response.json();

      if (!response.ok) {
        throw new Error(data.error || 'Failed to fetch users');
      }

      setUsers(data.users || []);
      setOrphans(data.orphans || []);
      setAuthUnavailable(!!data.auth_unavailable);
      setPrograms(data.programs || []);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to fetch users');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    fetchUsers();
    fetchInvites();
  }, [fetchUsers, fetchInvites]);

  const sendInvite = async () => {
    if (!inviteEmail.trim()) {
      setInviteError('Email is required');
      return;
    }

    setSendingInvite(true);
    setInviteError(null);

    try {
      const response = await fetch('/api/admin/invites', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          email: inviteEmail.trim(),
          program_slugs: inviteProgramSlugs,
          is_admin: inviteIsAdmin,
          can_comment: inviteCanComment,
          can_inspect: inviteCanInspect,
          is_internal: inviteIsInternal || inviteMustBeInternal,
        }),
      });

      const data = await response.json();

      if (!response.ok) {
        throw new Error(data.error || 'Failed to send invite');
      }

      // Reset form and refresh
      setInviteEmail('');
      setInviteProgramSlugs([]);
      setInviteIsAdmin(false);
      setInviteCanComment(true);
      setInviteCanInspect(false);
      setInviteIsInternal(true);
      setShowInviteForm(false);
      fetchInvites();
    } catch (err) {
      setInviteError(err instanceof Error ? err.message : 'Failed to send invite');
    } finally {
      setSendingInvite(false);
    }
  };

  const cancelInvite = async (inviteId: number) => {
    if (!confirm('Cancel this invite?')) return;

    try {
      const response = await fetch(`/api/admin/invites/${inviteId}`, {
        method: 'DELETE',
      });

      if (!response.ok) {
        const data = await response.json();
        throw new Error(data.error || 'Failed to cancel invite');
      }

      fetchInvites();
    } catch (err) {
      alert(err instanceof Error ? err.message : 'Failed to cancel invite');
    }
  };

  const resendInvite = async (inviteId: number, email: string) => {
    setResendingInvite(inviteId);

    try {
      const response = await fetch(`/api/admin/invites/${inviteId}/resend`, {
        method: 'POST',
      });

      const data = await response.json();

      if (!response.ok) {
        throw new Error(data.error || 'Failed to resend invite');
      }

      alert(data.message || `Invite resent to ${email}`);
    } catch (err) {
      alert(err instanceof Error ? err.message : 'Failed to resend invite');
    } finally {
      setResendingInvite(null);
    }
  };

  // Only proprietary (non-public) programs need explicit access grants
  const proprietaryPrograms = programs.filter(p => !p.is_public);

  const toggleInviteProgram = (programSlug: string) => {
    setInviteProgramSlugs(prev =>
      prev.includes(programSlug)
        ? prev.filter(s => s !== programSlug)
        : [...prev, programSlug]
    );
  };

  const toggleGroupProgram = (programSlug: string) => {
    setGroupProgramSlugs(prev =>
      prev.includes(programSlug)
        ? prev.filter(s => s !== programSlug)
        : [...prev, programSlug]
    );
  };

  const generateGroupPassword = () => {
    const bytes = new Uint8Array(12);
    crypto.getRandomValues(bytes);
    // base64url: url-safe, no padding — easy to share with a team
    const password = btoa(String.fromCharCode(...bytes))
      .replace(/\+/g, '-')
      .replace(/\//g, '_')
      .replace(/=+$/, '');
    setGroupPassword(password);
    setShowGroupPassword(true);
  };

  const resetGroupForm = () => {
    setGroupName('');
    setGroupEmail('');
    setGroupUsername('');
    setGroupPassword('');
    setShowGroupPassword(false);
    setGroupProgramSlugs([]);
    setGroupCanComment(true);
    setGroupCanInspect(false);
    setGroupIsInternal(true);
    setGroupError(null);
  };

  const createGroupAccount = async () => {
    if (!groupName.trim() || !groupEmail.trim() || !groupPassword) {
      setGroupError('Display name, email, and password are required');
      return;
    }

    setCreatingGroup(true);
    setGroupError(null);
    setGroupSuccess(null);

    try {
      const response = await fetch('/api/admin/group-accounts', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          full_name: groupName.trim(),
          email: groupEmail.trim(),
          username: groupUsername.trim() || undefined,
          password: groupPassword,
          can_comment: groupCanComment,
          can_inspect: groupCanInspect,
          is_internal: groupIsInternal || groupMustBeInternal,
          program_slugs: groupProgramSlugs,
        }),
      });

      const data = await response.json();

      if (!response.ok) {
        throw new Error(data.error || 'Failed to create group account');
      }

      setGroupSuccess({
        name: groupName.trim(),
        username: data.username,
        email: groupEmail.trim(),
        password: groupPassword,
      });
      setCredsCopied(false);
      resetGroupForm();
      setShowGroupForm(false);
      fetchUsers();
    } catch (err) {
      setGroupError(err instanceof Error ? err.message : 'Failed to create group account');
    } finally {
      setCreatingGroup(false);
    }
  };

  const toggleAdmin = async (user: UserWithAccess) => {
    setSavingUser(user.user_id);
    try {
      const response = await fetch(`/api/users/${user.user_id}`, {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ is_admin: !user.is_admin }),
      });

      if (!response.ok) {
        const data = await response.json();
        throw new Error(data.error || 'Failed to update user');
      }

      fetchUsers();
    } catch (err) {
      alert(err instanceof Error ? err.message : 'Failed to update user');
    } finally {
      setSavingUser(null);
    }
  };

  const togglePermission = async (
    user: UserWithAccess,
    field: 'can_comment' | 'can_inspect' | 'is_internal',
    value: boolean,
  ) => {
    setSavingUser(user.user_id);
    try {
      const response = await fetch(`/api/users/${user.user_id}`, {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ [field]: value }),
      });

      if (!response.ok) {
        const data = await response.json();
        throw new Error(data.error || 'Failed to update permissions');
      }

      fetchUsers();
    } catch (err) {
      alert(err instanceof Error ? err.message : 'Failed to update permissions');
    } finally {
      setSavingUser(null);
    }
  };

  const updateProgramAccess = async (user: UserWithAccess, programSlug: string, grant: boolean) => {
    setSavingUser(user.user_id);
    try {
      const newAccess = grant
        ? [...user.program_access, programSlug]
        : user.program_access.filter(s => s !== programSlug);

      const response = await fetch(`/api/users/${user.user_id}`, {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ program_access: newAccess }),
      });

      if (!response.ok) {
        const data = await response.json();
        throw new Error(data.error || 'Failed to update access');
      }

      fetchUsers();
    } catch (err) {
      alert(err instanceof Error ? err.message : 'Failed to update access');
    } finally {
      setSavingUser(null);
    }
  };

  const grantAllPrograms = async (user: UserWithAccess) => {
    setSavingUser(user.user_id);
    try {
      const allProgramSlugs = proprietaryPrograms.map(p => p.program_slug);

      const response = await fetch(`/api/users/${user.user_id}`, {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ program_access: allProgramSlugs }),
      });

      if (!response.ok) {
        const data = await response.json();
        throw new Error(data.error || 'Failed to update access');
      }

      fetchUsers();
    } catch (err) {
      alert(err instanceof Error ? err.message : 'Failed to update access');
    } finally {
      setSavingUser(null);
    }
  };

  const revokeAllPrograms = async (user: UserWithAccess) => {
    setSavingUser(user.user_id);
    try {
      // Keep any public program access, only revoke proprietary
      const publicAccess = user.program_access.filter(s => !proprietaryPrograms.some(p => p.program_slug === s));
      const response = await fetch(`/api/users/${user.user_id}`, {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ program_access: publicAccess }),
      });

      if (!response.ok) {
        const data = await response.json();
        throw new Error(data.error || 'Failed to update access');
      }

      fetchUsers();
    } catch (err) {
      alert(err instanceof Error ? err.message : 'Failed to update access');
    } finally {
      setSavingUser(null);
    }
  };

  const deleteUser = async (user: UserWithAccess) => {
    if (!confirm(`Delete user "${user.full_name}"? This cannot be undone.`)) {
      return;
    }

    try {
      const response = await fetch(`/api/users/${user.user_id}`, {
        method: 'DELETE',
      });

      if (!response.ok) {
        const data = await response.json();
        throw new Error(data.error || 'Failed to delete user');
      }

      fetchUsers();
    } catch (err) {
      alert(err instanceof Error ? err.message : 'Failed to delete user');
    }
  };

  const formatDate = (dateStr: string) => {
    return new Date(dateStr).toLocaleDateString();
  };

  const filteredUsers = useMemo(() => {
    const terms = query.trim().toLowerCase().split(/\s+/).filter(Boolean);
    if (terms.length === 0) return users;
    return users.filter(u => {
      const haystack = `${u.full_name} ${u.username} ${u.email ?? ''}`.toLowerCase();
      return terms.every(t => haystack.includes(t));
    });
  }, [users, query]);

  // Keep the page in range when a search or a deletion shrinks the list.
  const pageCount = Math.max(1, Math.ceil(filteredUsers.length / pageSize));
  const currentPage = Math.min(pageIndex, pageCount - 1);
  const pageUsers = filteredUsers.slice(currentPage * pageSize, (currentPage + 1) * pageSize);

  if (loading) {
    return (
      <div className="flex items-center justify-center py-16">
        <Loader2 className="w-8 h-8 animate-spin text-primary" />
      </div>
    );
  }

  return (
    <div>
      <div className="flex items-center justify-between mb-6">
        <h1 className="text-2xl font-semibold text-text-primary">Users</h1>
        <div className="flex gap-2">
          <Button variant="primary" size="sm" onClick={() => { setShowInviteForm(true); setShowGroupForm(false); }}>
            <UserPlus className="w-4 h-4 mr-2" />
            Invite User
          </Button>
          <Button variant="secondary" size="sm" onClick={() => { setShowGroupForm(true); setShowInviteForm(false); setGroupSuccess(null); }}>
            <Users className="w-4 h-4 mr-2" />
            Create Group Account
          </Button>
          <Button variant="secondary" size="sm" onClick={() => { fetchUsers(); fetchInvites(); }}>
            <RefreshCw className="w-4 h-4 mr-2" />
            Refresh
          </Button>
        </div>
      </div>

      {error && (
        <div className="bg-red-50 dark:bg-red-950 border border-red-200 dark:border-red-900 rounded-lg p-4 mb-6">
          <p className="text-red-800 dark:text-red-400">{error}</p>
        </div>
      )}

      {/* Invite Form Modal */}
      {showInviteForm && (
        <Card className="mb-6 p-6">
          <div className="flex items-center justify-between mb-4">
            <h2 className="text-lg font-semibold text-text-primary flex items-center gap-2">
              <Mail className="w-5 h-5" />
              Invite New User
            </h2>
            <button
              onClick={() => {
                setShowInviteForm(false);
                setInviteError(null);
              }}
              className="text-text-secondary hover:text-text-primary"
            >
              <X className="w-5 h-5" />
            </button>
          </div>

          {inviteError && (
            <div className="bg-red-50 dark:bg-red-950 border border-red-200 dark:border-red-900 rounded-lg p-3 mb-4">
              <p className="text-sm text-red-800 dark:text-red-400">{inviteError}</p>
            </div>
          )}

          <div className="space-y-4">
            {/* Email */}
            <div>
              <label className="block text-sm font-medium text-text-primary mb-1">
                Email Address
              </label>
              <input
                type="email"
                value={inviteEmail}
                onChange={(e) => setInviteEmail(e.target.value)}
                placeholder="user@example.com"
                className="w-full px-4 py-2 border border-border rounded-lg bg-background text-text-primary placeholder:text-text-tertiary focus:outline-none focus:ring-2 focus:ring-primary"
              />
            </div>

            {/* Program Access */}
            <div>
              <label className="block text-sm font-medium text-text-primary mb-2">
                Program Access
              </label>
              <div className="grid grid-cols-2 md:grid-cols-3 gap-2">
                {proprietaryPrograms.map((program) => {
                  const selected = inviteProgramSlugs.includes(program.program_slug);
                  return (
                    <button
                      key={program.program_slug}
                      onClick={() => toggleInviteProgram(program.program_slug)}
                      className={`
                        flex items-center gap-2 px-3 py-2 rounded-lg text-sm text-left
                        transition-colors
                        ${selected
                          ? 'bg-green-100 dark:bg-green-900 text-green-800 dark:text-green-300 hover:bg-green-200 dark:hover:bg-green-800'
                          : 'bg-card-hover text-text-secondary hover:bg-card-hover'
                        }
                      `}
                    >
                      {selected && <Check className="w-4 h-4 flex-shrink-0" />}
                      <span className="truncate">
                        {program.program_name || program.program_slug}
                      </span>
                    </button>
                  );
                })}
              </div>
              <div className="flex gap-2 mt-2">
                <button
                  onClick={() => setInviteProgramSlugs(proprietaryPrograms.map(p => p.program_slug))}
                  className="text-xs text-primary hover:underline"
                >
                  Select All
                </button>
                <button
                  onClick={() => setInviteProgramSlugs([])}
                  className="text-xs text-primary hover:underline"
                >
                  Clear All
                </button>
              </div>
            </div>

            {/* Permissions */}
            <div className="flex flex-wrap gap-6">
              <label className="flex items-center gap-2 cursor-pointer">
                <input
                  type="checkbox"
                  checked={inviteCanComment}
                  onChange={(e) => setInviteCanComment(e.target.checked)}
                  className="w-4 h-4 rounded border-border text-primary focus:ring-primary"
                />
                <span className="text-sm text-text-primary">Can comment &amp; tag</span>
              </label>
              <label className="flex items-center gap-2 cursor-pointer">
                <input
                  type="checkbox"
                  checked={inviteCanInspect}
                  onChange={(e) => setInviteCanInspect(e.target.checked)}
                  className="w-4 h-4 rounded border-border text-primary focus:ring-primary"
                />
                <span className="text-sm text-text-primary">Can submit inspections</span>
              </label>
              <label className="flex items-center gap-2 cursor-pointer">
                <input
                  type="checkbox"
                  checked={inviteIsInternal || inviteMustBeInternal}
                  disabled={inviteMustBeInternal}
                  onChange={(e) => setInviteIsInternal(e.target.checked)}
                  className="w-4 h-4 rounded border-border text-primary focus:ring-primary"
                />
                <span className="text-sm text-text-primary">Internal</span>
              </label>
              <label className="flex items-center gap-2 cursor-pointer">
                <input
                  type="checkbox"
                  checked={inviteIsAdmin}
                  onChange={(e) => setInviteIsAdmin(e.target.checked)}
                  className="w-4 h-4 rounded border-border text-primary focus:ring-primary"
                />
                <span className="text-sm text-text-primary">Admin privileges</span>
              </label>
            </div>

            {/* Submit */}
            <div className="flex justify-end gap-2 pt-2">
              <Button
                variant="secondary"
                size="sm"
                onClick={() => {
                  setShowInviteForm(false);
                  setInviteError(null);
                }}
              >
                Cancel
              </Button>
              <Button
                variant="primary"
                size="sm"
                onClick={sendInvite}
                disabled={sendingInvite || !inviteEmail.trim()}
              >
                {sendingInvite ? (
                  <>
                    <Loader2 className="w-4 h-4 mr-2 animate-spin" />
                    Sending...
                  </>
                ) : (
                  <>
                    <Mail className="w-4 h-4 mr-2" />
                    Send Invite
                  </>
                )}
              </Button>
            </div>
          </div>
        </Card>
      )}

      {/* Group account created confirmation — the one place the password is shown */}
      {groupSuccess && (
        <div className="bg-green-50 dark:bg-green-950 border border-green-200 dark:border-green-900 rounded-lg p-4 mb-6 flex items-start justify-between gap-4">
          <div className="min-w-0">
            <p className="text-sm font-medium text-green-800 dark:text-green-400">
              Group account &quot;{groupSuccess.name}&quot; created (username: {groupSuccess.username})
            </p>
            <p className="text-sm text-green-800 dark:text-green-400 mt-1">
              Share these credentials with the team — the password will not be shown again:
            </p>
            <div className="mt-2 flex items-center gap-2 flex-wrap">
              <code className="text-sm px-2 py-1 rounded bg-green-100 dark:bg-green-900 text-green-900 dark:text-green-300 break-all">
                {groupSuccess.email} / {groupSuccess.password}
              </code>
              <button
                onClick={() => {
                  navigator.clipboard.writeText(`${groupSuccess.email}\n${groupSuccess.password}`);
                  setCredsCopied(true);
                }}
                className="text-green-800 dark:text-green-400 hover:opacity-70 flex-shrink-0"
                title="Copy email and password"
              >
                {credsCopied ? <Check className="w-4 h-4" /> : <Copy className="w-4 h-4" />}
              </button>
            </div>
          </div>
          <button
            onClick={() => setGroupSuccess(null)}
            className="text-green-800 dark:text-green-400 hover:opacity-70 flex-shrink-0"
          >
            <X className="w-4 h-4" />
          </button>
        </div>
      )}

      {/* Group Account Form */}
      {showGroupForm && (
        <Card className="mb-6 p-6">
          <div className="flex items-center justify-between mb-1">
            <h2 className="text-lg font-semibold text-text-primary flex items-center gap-2">
              <Users className="w-5 h-5" />
              Create Group Account
            </h2>
            <button
              onClick={() => {
                setShowGroupForm(false);
                setGroupError(null);
              }}
              className="text-text-secondary hover:text-text-primary"
            >
              <X className="w-5 h-5" />
            </button>
          </div>
          <p className="text-sm text-text-secondary mb-4">
            A shared login for a whole team. The account is created immediately with the
            password you set here — no invite email is sent. Group accounts cannot be
            admins, pin objects, create lists, or redeem access codes.
          </p>

          {groupError && (
            <div className="bg-red-50 dark:bg-red-950 border border-red-200 dark:border-red-900 rounded-lg p-3 mb-4">
              <p className="text-sm text-red-800 dark:text-red-400">{groupError}</p>
            </div>
          )}

          <div className="space-y-4">
            {/* Name + username */}
            <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
              <div>
                <label className="block text-sm font-medium text-text-primary mb-1">
                  Display Name
                </label>
                <input
                  type="text"
                  value={groupName}
                  onChange={(e) => setGroupName(e.target.value)}
                  placeholder="e.g. CEERS Collaboration"
                  className="w-full px-4 py-2 border border-border rounded-lg bg-background text-text-primary placeholder:text-text-tertiary focus:outline-none focus:ring-2 focus:ring-primary"
                />
              </div>
              <div>
                <label className="block text-sm font-medium text-text-primary mb-1">
                  Username <span className="text-text-tertiary font-normal">(optional — derived from name)</span>
                </label>
                <input
                  type="text"
                  value={groupUsername}
                  onChange={(e) => setGroupUsername(e.target.value)}
                  placeholder="e.g. ceers-team"
                  className="w-full px-4 py-2 border border-border rounded-lg bg-background text-text-primary placeholder:text-text-tertiary focus:outline-none focus:ring-2 focus:ring-primary"
                />
              </div>
            </div>

            {/* Email + password */}
            <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
              <div>
                <label className="block text-sm font-medium text-text-primary mb-1">
                  Login Email
                </label>
                <input
                  type="email"
                  value={groupEmail}
                  onChange={(e) => setGroupEmail(e.target.value)}
                  placeholder="team@example.com"
                  className="w-full px-4 py-2 border border-border rounded-lg bg-background text-text-primary placeholder:text-text-tertiary focus:outline-none focus:ring-2 focus:ring-primary"
                />
              </div>
              <div>
                <label className="block text-sm font-medium text-text-primary mb-1">
                  Password <span className="text-text-tertiary font-normal">(min 8 characters)</span>
                </label>
                <div className="flex gap-2">
                  <div className="relative flex-1">
                    <input
                      type={showGroupPassword ? 'text' : 'password'}
                      value={groupPassword}
                      onChange={(e) => setGroupPassword(e.target.value)}
                      autoComplete="new-password"
                      className="w-full px-4 py-2 pr-10 border border-border rounded-lg bg-background text-text-primary placeholder:text-text-tertiary focus:outline-none focus:ring-2 focus:ring-primary"
                    />
                    <button
                      type="button"
                      onClick={() => setShowGroupPassword(v => !v)}
                      className="absolute right-3 top-1/2 -translate-y-1/2 text-text-secondary hover:text-text-primary"
                      title={showGroupPassword ? 'Hide password' : 'Show password'}
                    >
                      {showGroupPassword ? <EyeOff className="w-4 h-4" /> : <Eye className="w-4 h-4" />}
                    </button>
                  </div>
                  <Button variant="secondary" size="sm" onClick={generateGroupPassword} title="Generate a random password">
                    <Dices className="w-4 h-4" />
                  </Button>
                </div>
              </div>
            </div>

            {/* Program Access */}
            <div>
              <label className="block text-sm font-medium text-text-primary mb-2">
                Program Access
              </label>
              <div className="grid grid-cols-2 md:grid-cols-3 gap-2">
                {proprietaryPrograms.map((program) => {
                  const selected = groupProgramSlugs.includes(program.program_slug);
                  return (
                    <button
                      key={program.program_slug}
                      onClick={() => toggleGroupProgram(program.program_slug)}
                      className={`
                        flex items-center gap-2 px-3 py-2 rounded-lg text-sm text-left
                        transition-colors
                        ${selected
                          ? 'bg-green-100 dark:bg-green-900 text-green-800 dark:text-green-300 hover:bg-green-200 dark:hover:bg-green-800'
                          : 'bg-card-hover text-text-secondary hover:bg-card-hover'
                        }
                      `}
                    >
                      {selected && <Check className="w-4 h-4 flex-shrink-0" />}
                      <span className="truncate">
                        {program.program_name || program.program_slug}
                      </span>
                    </button>
                  );
                })}
              </div>
              <div className="flex gap-2 mt-2">
                <button
                  onClick={() => setGroupProgramSlugs(proprietaryPrograms.map(p => p.program_slug))}
                  className="text-xs text-primary hover:underline"
                >
                  Select All
                </button>
                <button
                  onClick={() => setGroupProgramSlugs([])}
                  className="text-xs text-primary hover:underline"
                >
                  Clear All
                </button>
              </div>
            </div>

            {/* Permissions */}
            <div className="flex flex-wrap gap-6">
              <label className="flex items-center gap-2 cursor-pointer">
                <input
                  type="checkbox"
                  checked={groupCanComment}
                  onChange={(e) => setGroupCanComment(e.target.checked)}
                  className="w-4 h-4 rounded border-border text-primary focus:ring-primary"
                />
                <span className="text-sm text-text-primary">Can comment &amp; tag</span>
              </label>
              <label className="flex items-center gap-2 cursor-pointer">
                <input
                  type="checkbox"
                  checked={groupCanInspect}
                  onChange={(e) => setGroupCanInspect(e.target.checked)}
                  className="w-4 h-4 rounded border-border text-primary focus:ring-primary"
                />
                <span className="text-sm text-text-primary">Can submit inspections</span>
              </label>
              <label className="flex items-center gap-2 cursor-pointer">
                <input
                  type="checkbox"
                  checked={groupIsInternal || groupMustBeInternal}
                  disabled={groupMustBeInternal}
                  onChange={(e) => setGroupIsInternal(e.target.checked)}
                  className="w-4 h-4 rounded border-border text-primary focus:ring-primary"
                />
                <span className="text-sm text-text-primary">Internal</span>
              </label>
            </div>

            {/* Submit */}
            <div className="flex justify-end gap-2 pt-2">
              <Button
                variant="secondary"
                size="sm"
                onClick={() => {
                  setShowGroupForm(false);
                  setGroupError(null);
                }}
              >
                Cancel
              </Button>
              <Button
                variant="primary"
                size="sm"
                onClick={createGroupAccount}
                disabled={
                  creatingGroup ||
                  !groupName.trim() ||
                  !groupEmail.trim() ||
                  groupPassword.length < 8
                }
              >
                {creatingGroup ? (
                  <>
                    <Loader2 className="w-4 h-4 mr-2 animate-spin" />
                    Creating...
                  </>
                ) : (
                  <>
                    <Users className="w-4 h-4 mr-2" />
                    Create Account
                  </>
                )}
              </Button>
            </div>
          </div>
        </Card>
      )}

      {/* Pending Invites */}
      {invites.length > 0 && (
        <Card className="mb-6 p-4">
          <h3 className="text-sm font-medium text-text-primary mb-3">
            Pending Invites ({invites.length})
          </h3>
          <div className="space-y-2">
            {invites.map((invite) => (
              <div
                key={invite.id}
                className="flex items-center justify-between py-2 px-3 bg-yellow-50 dark:bg-yellow-950 border border-yellow-200 dark:border-yellow-900 rounded-lg"
              >
                <div className="flex items-center gap-3">
                  <Mail className="w-4 h-4 text-yellow-600 dark:text-yellow-400" />
                  <div>
                    <span className="text-sm font-medium text-text-primary">
                      {invite.email}
                    </span>
                    <div className="text-xs text-text-secondary">
                      {invite.is_admin ? 'Admin · ' : invite.is_internal ? 'Internal · ' : ''}
                      {invite.program_slugs.length} programs ·
                      Invited {formatDate(invite.created_at)}
                      {invite.invited_by_name && ` by ${invite.invited_by_name}`}
                    </div>
                  </div>
                </div>
                <div className="flex items-center gap-2">
                  <button
                    onClick={() => resendInvite(invite.id, invite.email)}
                    disabled={resendingInvite === invite.id}
                    className="text-text-secondary hover:text-primary dark:hover:text-primary transition-colors disabled:opacity-50"
                    title="Resend invite email"
                  >
                    {resendingInvite === invite.id ? (
                      <Loader2 className="w-4 h-4 animate-spin" />
                    ) : (
                      <RefreshCw className="w-4 h-4" />
                    )}
                  </button>
                  <button
                    onClick={() => cancelInvite(invite.id)}
                    className="text-text-secondary hover:text-red-600 dark:hover:text-red-400 transition-colors"
                    title="Cancel invite"
                  >
                    <X className="w-4 h-4" />
                  </button>
                </div>
              </div>
            ))}
          </div>
        </Card>
      )}

      {authUnavailable && (
        <Card className="mb-6 p-4 text-sm text-red-700 dark:text-red-400">
          Auth users unavailable: emails and logins without a profile are not shown.
        </Card>
      )}

      {/* Auth logins with no profile row */}
      {orphans.length > 0 && (
        <Card className="mb-6 p-4">
          <button
            onClick={() => setShowOrphans(v => !v)}
            className="flex w-full items-center justify-between text-sm font-medium text-text-primary"
          >
            <span className="flex items-center gap-2">
              <UserX className="w-4 h-4 text-red-600 dark:text-red-400" />
              No profile ({orphans.length})
            </span>
            {showOrphans ? <ChevronUp className="w-4 h-4" /> : <ChevronDown className="w-4 h-4" />}
          </button>
          {showOrphans && (
            <table className="w-full mt-3">
              <thead>
                <tr className="text-left text-xs font-medium text-text-secondary uppercase tracking-wider">
                  <th className="py-2 pr-4">Email</th>
                  <th className="py-2 pr-4">Source</th>
                  <th className="py-2 pr-4">Created</th>
                  <th className="py-2">Last sign-in</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-border">
                {orphans.map((o) => (
                  <tr key={o.user_id} className="text-sm">
                    <td className="py-2 pr-4 text-text-primary">{o.email ?? o.user_id}</td>
                    <td className="py-2 pr-4 text-text-secondary">
                      {o.self_signup ? 'Signup' : o.invited_at ? 'Invite' : 'Other'}
                      {!o.email_confirmed_at && ' · unconfirmed'}
                    </td>
                    <td className="py-2 pr-4 text-text-secondary">{formatDate(o.created_at)}</td>
                    <td className="py-2 text-text-secondary">
                      {o.last_sign_in_at ? formatDate(o.last_sign_in_at) : '—'}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </Card>
      )}

      <div className="relative mb-3">
        <Search className="absolute left-3 top-1/2 -translate-y-1/2 w-4 h-4 text-text-secondary" />
        <input
          type="search"
          value={query}
          onChange={(e) => { setQuery(e.target.value); setPageIndex(0); }}
          placeholder="Search name, username or email"
          className="w-full pl-9 pr-3 py-2 text-sm border border-border-strong rounded-md bg-card text-text-primary focus:outline-none focus:ring-2 focus:ring-primary"
        />
      </div>

      <Card className="overflow-hidden">
        <table className="w-full">
          <thead className="bg-table-header border-b border-border">
            <tr>
              <th className="px-6 py-3 text-left text-xs font-medium text-text-secondary uppercase tracking-wider">
                User
              </th>
              <th className="px-6 py-3 text-left text-xs font-medium text-text-secondary uppercase tracking-wider">
                Joined
              </th>
              <th className="px-6 py-3 text-left text-xs font-medium text-text-secondary uppercase tracking-wider">
                Program Access
              </th>
              <th className="px-6 py-3 text-left text-xs font-medium text-text-secondary uppercase tracking-wider">
                Role
              </th>
              <th className="px-6 py-3 text-right text-xs font-medium text-text-secondary uppercase tracking-wider">
                Actions
              </th>
            </tr>
          </thead>
          <tbody className="bg-card divide-y divide-border">
            {pageUsers.length === 0 ? (
              <tr>
                <td colSpan={5} className="px-6 py-12 text-center text-text-secondary">
                  No users found.
                </td>
              </tr>
            ) : (
              pageUsers.map((user) => (
                <React.Fragment key={user.user_id}>
                  <tr className={expandedUser === user.user_id ? 'bg-surface-2' : ''}>
                    <td className="px-6 py-4">
                      <div className="flex items-center">
                        <div>
                          <div className="text-sm font-medium text-text-primary">
                            {user.full_name}
                          </div>
                          <div className="text-xs text-text-secondary">
                            {user.username}
                            {user.email && ` · ${user.email}`}
                          </div>
                          {user.is_group_account && (
                            <span className="text-xs text-text-secondary">(Group account)</span>
                          )}
                        </div>
                      </div>
                    </td>
                    <td className="px-6 py-4 text-sm text-text-secondary">
                      {formatDate(user.created_at)}
                    </td>
                    <td className="px-6 py-4">
                      <button
                        onClick={() => setExpandedUser(
                          expandedUser === user.user_id ? null : user.user_id
                        )}
                        className="flex items-center gap-2 text-sm text-primary hover:underline"
                      >
                        {user.program_access.filter(s => proprietaryPrograms.some(p => p.program_slug === s)).length} of {proprietaryPrograms.length} proprietary
                        {expandedUser === user.user_id ? (
                          <ChevronUp className="w-4 h-4" />
                        ) : (
                          <ChevronDown className="w-4 h-4" />
                        )}
                      </button>
                    </td>
                    <td className="px-6 py-4">
                      <span
                        className={`inline-flex px-2 py-1 text-xs font-medium rounded-full ${
                          user.is_admin
                            ? 'bg-purple-100 dark:bg-purple-900 text-purple-800 dark:text-purple-300'
                            : user.is_internal
                              ? 'bg-blue-100 dark:bg-blue-900 text-blue-800 dark:text-blue-300'
                              : 'bg-surface-2 text-text-primary dark:text-text-secondary'
                        }`}
                      >
                        {user.is_admin ? 'Admin' : user.is_internal ? 'Internal' : 'User'}
                      </span>
                    </td>
                    <td className="px-6 py-4 text-right">
                      <div className="flex items-center justify-end gap-2">
                        {/* Group accounts can never be admins (enforced by the API too) */}
                        {!user.is_group_account && (
                          <button
                            onClick={() => toggleAdmin(user)}
                            disabled={savingUser === user.user_id}
                            className="text-text-secondary hover:text-primary transition-colors disabled:opacity-50"
                            title={user.is_admin ? 'Remove admin' : 'Make admin'}
                          >
                            {user.is_admin ? (
                              <ShieldOff className="w-5 h-5" />
                            ) : (
                              <Shield className="w-5 h-5" />
                            )}
                          </button>
                        )}
                        <button
                          onClick={() => deleteUser(user)}
                          className="text-text-secondary hover:text-red-600 dark:hover:text-red-400 transition-colors"
                          title="Delete user"
                        >
                          <Trash2 className="w-5 h-5" />
                        </button>
                      </div>
                    </td>
                  </tr>

                  {/* Expanded row for program access */}
                  {expandedUser === user.user_id && (
                    <tr>
                      <td colSpan={5} className="px-6 py-4 bg-surface-2 border-t border-border">
                        <div className="space-y-3">
                          {/* Permissions */}
                          <div>
                            <span className="text-sm font-medium text-text-primary">
                              Permissions
                            </span>
                            <div className="flex flex-wrap gap-4 mt-2">
                              <label className="flex items-center gap-2 cursor-pointer">
                                <input
                                  type="checkbox"
                                  checked={!!user.can_comment}
                                  disabled={savingUser === user.user_id}
                                  onChange={(e) => togglePermission(user, 'can_comment', e.target.checked)}
                                  className="w-4 h-4 rounded border-border text-primary focus:ring-primary"
                                />
                                <span className="text-sm text-text-primary">Can comment &amp; tag</span>
                              </label>
                              <label className="flex items-center gap-2 cursor-pointer">
                                <input
                                  type="checkbox"
                                  checked={!!user.can_inspect}
                                  disabled={savingUser === user.user_id}
                                  onChange={(e) => togglePermission(user, 'can_inspect', e.target.checked)}
                                  className="w-4 h-4 rounded border-border text-primary focus:ring-primary"
                                />
                                <span className="text-sm text-text-primary">Can submit inspections</span>
                              </label>
                              {/* An admin, an inspector and a member of a proprietary program are internal by definition. */}
                              <label className="flex items-center gap-2 cursor-pointer">
                                <input
                                  type="checkbox"
                                  checked={user.is_internal || !!user.is_admin}
                                  disabled={savingUser === user.user_id || (user.is_internal && (user.program_access.length > 0 || !!user.can_inspect)) || !!user.is_admin}
                                  onChange={(e) => togglePermission(user, 'is_internal', e.target.checked)}
                                  className="w-4 h-4 rounded border-border text-primary focus:ring-primary"
                                />
                                <span className="text-sm text-text-primary">Internal</span>
                              </label>
                            </div>
                          </div>

                          <div className="flex items-center justify-between pt-3 border-t border-border">
                            <span className="text-sm font-medium text-text-primary">
                              Program Access
                            </span>
                            <div className="flex gap-2">
                              <Button
                                variant="secondary"
                                size="sm"
                                onClick={() => grantAllPrograms(user)}
                                disabled={savingUser === user.user_id}
                              >
                                Grant All
                              </Button>
                              <Button
                                variant="secondary"
                                size="sm"
                                onClick={() => revokeAllPrograms(user)}
                                disabled={savingUser === user.user_id}
                              >
                                Revoke All
                              </Button>
                            </div>
                          </div>

                          {proprietaryPrograms.length === 0 ? (
                            <p className="text-sm text-text-secondary">
                              No proprietary programs to manage access for.
                            </p>
                          ) : (
                            <div className="grid grid-cols-2 md:grid-cols-3 gap-2">
                              {proprietaryPrograms.map((program) => {
                                const hasAccess = user.program_access.includes(program.program_slug);
                                return (
                                  <button
                                    key={program.program_slug}
                                    onClick={() => updateProgramAccess(user, program.program_slug, !hasAccess)}
                                    disabled={savingUser === user.user_id}
                                    className={`
                                      flex items-center gap-2 px-3 py-2 rounded-lg text-sm text-left
                                      transition-colors disabled:opacity-50
                                      ${hasAccess
                                        ? 'bg-green-100 dark:bg-green-900 text-green-800 dark:text-green-300 hover:bg-green-200 dark:hover:bg-green-800'
                                        : 'bg-card-hover text-text-secondary hover:bg-card-hover'
                                      }
                                    `}
                                  >
                                    {hasAccess && <Check className="w-4 h-4 flex-shrink-0" />}
                                    <span className="truncate">
                                      {program.program_name || program.program_slug}
                                    </span>
                                  </button>
                                );
                              })}
                            </div>
                          )}

                          {savingUser === user.user_id && (
                            <div className="flex items-center gap-2 text-sm text-text-secondary">
                              <Loader2 className="w-4 h-4 animate-spin" />
                              Saving changes...
                            </div>
                          )}
                        </div>
                      </td>
                    </tr>
                  )}
                </React.Fragment>
              ))
            )}
          </tbody>
        </table>
        <TablePagination
          className="border-t border-border"
          pageIndex={currentPage}
          pageSize={pageSize}
          totalRows={filteredUsers.length}
          onPageChange={setPageIndex}
          onPageSizeChange={setPageSize}
        />
      </Card>
    </div>
  );
}
