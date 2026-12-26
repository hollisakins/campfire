'use client';

import React, { createContext, useContext, useEffect, useLayoutEffect, useRef, useState } from 'react';
import { User, Session } from '@supabase/supabase-js';
import { useQueryClient } from '@tanstack/react-query';
import { createClient } from '@/lib/supabase/client';
import { lastLiveAccess, readLiveAccess, rememberLiveAccess } from '@/lib/auth/live-access';
import { mayComment } from '@/lib/auth/may-comment';
import { createOncePerUser, type OncePerUser } from '@/lib/auth/once-per-user';
import { installAuthChannelBfcacheGuard } from '@/lib/supabase/bfcache-auth-channel';
import { UserProfile } from '@/lib/types';
import { generateUniqueUsername } from '@/lib/utils/username';

interface AuthContextType {
  user: User | null;
  userProfile: UserProfile | null;
  session: Session | null;
  loading: boolean;
  needsProfileSetup: boolean; // True if user is authenticated but has no profile
  // True when this session came from a share link. Drives the stripped nav and
  // suppresses account-oriented UI the visitor has no account for.
  isLinkAccount: boolean;
  // Whether this session may read the live catalog, by the database's own
  // answer (can_read_live()); signed out, whether an account would. What the
  // menus and the home page offer follows it, and nothing says so when it is
  // false. True until answered; if the answer is late, this browser's last one
  // meanwhile. The database and the API refuse on their own.
  liveAccess: boolean;
  canComment: boolean; // and edit tags: an internal account, not a shared login
  signIn: (email: string, password: string) => Promise<{ error: Error | null }>;
  signUp: (
    email: string,
    password: string,
    fullName: string,
    returnPath: string // where the confirmation email's link lands
  ) => Promise<{ error: Error | null; existingAccount?: boolean }>;
  signOut: (to?: string) => Promise<void>; // and opens `to`, by default /login
  refreshProfile: () => Promise<void>; // Manually refresh profile after setup
}

/**
 * A page belongs to the account it was loaded for. What the server rendered
 * (kept by Next's router), the cached reads and this context all follow the
 * viewer, and only a full load renews the three together. So every change of
 * account ends in one: signing in and out leave with `window.location`, never
 * the router, and a page that sees the account change under it, from another
 * tab or in the back/forward cache, reloads.
 *
 * These pages change the account themselves and stay up, or leave on their
 * own, when it does.
 */
const CHANGES_ACCOUNT = ['/login', '/signup', '/reset-password', '/profile/email-changed'];

/** How often, at most, a page left open asks again whether it may read live. */
const RECHECK_MS = 5 * 60_000;

const AuthContext = createContext<AuthContextType | undefined>(undefined);

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const [user, setUser] = useState<User | null>(null);
  const [userProfile, setUserProfile] = useState<UserProfile | null>(null);
  const [session, setSession] = useState<Session | null>(null);
  const [loading, setLoading] = useState(true);
  const [needsProfileSetup, setNeedsProfileSetup] = useState(false);
  const [liveAccess, setLiveAccess] = useState(true);
  // `liveAccess` is an answer once loading ends; until then what is marked
  // `data-live` keeps its place and is not seen (globals.css), unless this
  // browser's last answer was yes (app/layout.tsx).
  useLayoutEffect(() => {
    if (!loading) document.documentElement.dataset.liveKnown = '';
  }, [loading]);

  // Module singleton (lib/supabase/client.ts) — stable across renders.
  const supabase = createClient();
  const queryClient = useQueryClient();

  // `again`: this viewer has an answer already, which a failed read leaves.
  const liveReadAt = useRef(0);
  const updateLiveAccess = async (again = false) => {
    const viewer = userIdRef.current;
    liveReadAt.current = Date.now();
    const answer = (live: boolean | null) => {
      if (viewer !== userIdRef.current || live === null) return;
      setLiveAccess(live);
      rememberLiveAccess(live);
    };
    const live = await readLiveAccess(supabase);
    answer(live);
    if (live !== null || again || viewer !== userIdRef.current) return;
    setLiveAccess(lastLiveAccess());
    void readLiveAccess(supabase, 30_000).then(answer); // the page goes on without it
  };

  // The account this page was loaded for, and the one the auth client holds
  // now (moved before the React state is). A user id, `null` for signed out,
  // `undefined` until the initial session load completes.
  const pageUserIdRef = useRef<string | null | undefined>(undefined);
  const userIdRef = useRef<string | null | undefined>(undefined);
  const signingOutRef = useRef(false);
  // The profile load (user_profiles) has two triggers at boot:
  // `getSession().then`, and the `SIGNED_IN` event auth-js emits from its
  // session-recovery step *before* `getSession()` resolves (`INITIAL_SESSION`
  // is a third, ignored below). #499 deduped the
  // subscriber by user id but left the `getSession()` path unguarded, so
  // every signed-in page load still ran the chain twice, 1 ms apart (#539).
  // Both triggers now go through one per-user gate: the second call for the
  // same id shares the first's promise, and TOKEN_REFRESHED stays a no-op.
  const profileGateRef = useRef<OncePerUser<void> | null>(null);
  const profileGate = () => (profileGateRef.current ??= createOncePerUser(loadUserProfile));

  useEffect(() => {
    // Get initial session
    supabase.auth.getSession().then(({ data: { session } }) => {
      pageUserIdRef.current = userIdRef.current = session?.user?.id ?? null;
      setSession(session);
      setUser(session?.user ?? null);
      if (session?.user) {
        void profileGate().run(session.user.id);
      } else {
        void updateLiveAccess().finally(() => setLoading(false));
      }
    });

    // Listen for auth changes
    const {
      data: { subscription },
    } = supabase.auth.onAuthStateChange((event, session) => {
      if (event === 'INITIAL_SESSION') return; // handled by getSession() above
      const before = userIdRef.current;
      const now = session?.user?.id ?? null;
      const changed = before !== undefined && before !== now;
      if (changed) {
        // The state below is moved too, so that the tab claims nothing it no
        // longer has if the load is refused (a dirty editor's `beforeunload`)
        // or, on a page that stays, does not happen.
        queryClient.clear();
        rememberLiveAccess(null);
        if (CHANGES_ACCOUNT.includes(window.location.pathname)) {
          if (now) setLoading(true); // until the profile is read
        } else if (!signingOutRef.current) {
          window.location.reload();
        }
      }
      userIdRef.current = now;
      setSession(session);
      setUser(session?.user ?? null);
      if (session?.user) {
        // USER_UPDATED re-reads even for the same user; anything else for the
        // user already loaded (SIGNED_IN at boot, TOKEN_REFRESHED) is a no-op.
        void profileGate().run(session.user.id, { force: event === 'USER_UPDATED' });
        // SIGNED_IN comes each time a tab is returned to: the account, or the
        // switch, may have changed in one left open.
        if (before === now && Date.now() - liveReadAt.current > RECHECK_MS) void updateLiveAccess(true);
      } else {
        profileGate().reset();
        setUserProfile(null);
        setNeedsProfileSetup(false);
        void updateLiveAccess().finally(() => setLoading(false));
      }
    });

    // Keep this page restorable from bfcache (#540): the auth client's
    // cross-tab channel is closed while the page is parked and reopened on
    // return, and the stored session is re-checked against the user this
    // page was loaded for (it may have parked signed out: signOut() leaves
    // it so). `undefined` before the boot above has settled tells the guard
    // to leave that pending load to finish instead.
    const uninstallBfcacheGuard = installAuthChannelBfcacheGuard(supabase, {
      getUserId: () => pageUserIdRef.current,
      onIdentityChanged: (current) => {
        // Cached reads and the profile gate are dropped first, and a sign-out
        // clears the auth state too, for the case that the reload is refused.
        // A switch to another user leaves the state auth-js already moved.
        queryClient.clear();
        profileGate().reset();
        if (!current) {
          userIdRef.current = null;
          setSession(null);
          setUser(null);
          setUserProfile(null);
          setNeedsProfileSetup(false);
          setLoading(false);
        }
        window.location.reload();
      },
    });

    return () => {
      subscription.unsubscribe();
      uninstallBfcacheGuard();
    };
  }, []);

  // Only ever called through `profileGate()`.
  const loadUserProfile = async (userId: string) => {
    try {
      const [{ data, error }] = await Promise.all([
        supabase.from('user_profiles').select('*').eq('user_id', userId).single(),
        updateLiveAccess(),
      ]);

      if (error && error.code === 'PGRST116') {
        // Profile doesn't exist - user needs to complete setup via /welcome.
        // Not a fetched profile: forget the id so the next auth event after
        // /welcome creates the row refetches instead of being deduped.
        profileGate().reset(userId);
        setUserProfile(null);
        setNeedsProfileSetup(true);
        return;
      }

      if (error) throw error;
      setUserProfile(data as unknown as UserProfile);
      setNeedsProfileSetup(false);
    } catch (error) {
      console.error('Error fetching user profile:', error);
      setUserProfile(null);
      // Not fetched after all: let the next auth event for this user (e.g.
      // TOKEN_REFRESHED on tab refocus) retry instead of being deduped away.
      profileGate().reset(userId);
    } finally {
      setLoading(false);
    }
  };

  const refreshProfile = async () => {
    if (user) {
      setLoading(true);
      await profileGate().run(user.id, { force: true });
    }
  };

  const signIn = async (email: string, password: string) => {
    try {
      const { error } = await supabase.auth.signInWithPassword({
        email,
        password,
      });

      if (error) throw error;
      return { error: null };
    } catch (error) {
      return { error: error as Error };
    }
  };

  const signUp = async (email: string, password: string, fullName: string, returnPath: string) => {
    try {
      // Suggest a username from the email; the handle_new_user DB trigger uses
      // this (de-duplicating if needed) when it provisions the profile. Email
      // confirmation is required, so there is no session yet — the profile is
      // created server-side by the trigger, not here.
      const username = await generateUniqueUsername(email, async (u) => {
        const { data: existing } = await supabase
          .from('user_profiles')
          .select('user_id')
          .eq('username', u)
          .maybeSingle();
        return !!existing;
      });

      const { data, error } = await supabase.auth.signUp({
        email,
        password,
        options: {
          // self_signup gates the handle_new_user trigger so it only fires for
          // open registrations (not admin invites). full_name/username seed the
          // auto-provisioned profile.
          data: {
            self_signup: 'true',
            full_name: fullName,
            username,
          },
          emailRedirectTo:
            typeof window !== 'undefined'
              ? `${window.location.origin}${returnPath}`
              : undefined,
        },
      });

      if (error) throw error;

      // With email confirmation enabled, Supabase obfuscates duplicate-email
      // signups: it returns a fake user with no identities instead of an error.
      // No confirmation email will arrive, so surface it rather than showing a
      // false "check your inbox" success.
      const existingAccount = !!data.user && (data.user.identities?.length ?? 0) === 0;

      return { error: null, existingAccount };
    } catch (error) {
      return { error: error as Error };
    }
  };

  const signOut = async (to = '/login') => {
    signingOutRef.current = true;
    try {
      await supabase.auth.signOut();
    } finally {
      signingOutRef.current = false;
    }
    window.location.assign(to);
  };

  const value = {
    user,
    userProfile,
    session,
    loading,
    needsProfileSetup,
    isLinkAccount: userProfile?.is_link_account === true,
    liveAccess,
    canComment: mayComment(userProfile),
    signIn,
    signUp,
    signOut,
    refreshProfile,
  };

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth() {
  const context = useContext(AuthContext);
  if (context === undefined) {
    throw new Error('useAuth must be used within an AuthProvider');
  }
  return context;
}
