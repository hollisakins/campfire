'use client';

import React, { Suspense, useState, useRef, useEffect } from 'react';
import Link from 'next/link';
import { SignInLink } from '@/components/auth/SignInLink';
import { usePathname, useSearchParams } from 'next/navigation';
import { LogOut, User, Shield, Sun, Moon, Monitor, ChevronDown, Menu, X } from 'lucide-react';
import { Logo } from '@/components/brand/Logo';
import { useAuth } from '@/lib/contexts/AuthContext';
import { useTheme } from '@/lib/contexts/ThemeContext';
import { drPagesInNav, drPagesMode } from '@/lib/dr-pages';
import { useReleases } from '@/lib/hooks/useReleases';
import { navSection, releaseTagOf, type NavSection } from '@/lib/nav-section';

type NavLink = { href: string; label: string; section: NavSection; live?: boolean; children?: { href: string; label: string }[] };

/** Tells the header which section the page is in. Apart, for the suspense that reading the query needs. */
function SectionProbe({ onSection }: { onSection: (section: NavSection | null) => void }) {
  const pathname = usePathname();
  const scopeParam = useSearchParams().get('scope');
  const { user } = useAuth();
  const tag = releaseTagOf(pathname);
  const { data } = useReleases(!!user && tag !== null);
  const section = navSection(pathname, scopeParam, data?.releases.find((r) => r.tag === tag)?.scope);
  useEffect(() => onSection(section), [section, onSection]);
  return null;
}

function NavDropdown({ link, isActive }: { link: NavLink; isActive: boolean }) {
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const handleClick = (e: MouseEvent) => {
      if (ref.current && !ref.current.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener('mousedown', handleClick);
    return () => document.removeEventListener('mousedown', handleClick);
  }, []);

  return (
    // The chevron sits in the gap to the next item (negative margin), so the
    // labels of all items, with a menu or without, are evenly spaced.
    <div ref={ref} data-live={link.live} className="relative -mr-4">
      <button
        onClick={() => setOpen(!open)}
        className={`
          flex items-center gap-1 text-sm font-medium transition-colors pb-1 border-b-2
          ${isActive
            ? 'text-header-foreground border-primary'
            : 'text-header-muted border-transparent hover:text-header-foreground hover:border-header-border'
          }
        `}
      >
        {link.label}
        <ChevronDown className={`w-3 h-3 transition-transform ${open ? 'rotate-180' : ''}`} />
      </button>
      {open && (
        <div className="absolute top-full left-0 mt-2 w-44 bg-header-elevated rounded-lg shadow-lg border border-header-border py-1 z-[1100]">
          {link.children!.map((child) => (
            <Link
              key={child.href}
              href={child.href}
              onClick={() => setOpen(false)}
              className="block px-4 py-2 text-sm text-header-muted hover:text-header-foreground hover:bg-header-hover transition-colors"
            >
              {child.label}
            </Link>
          ))}
        </div>
      )}
    </div>
  );
}

// The nav a share-link visitor sees.
//
// Everything that would dead-end is gone: no nav links (every destination
// renders empty for them), no profile, no admin, no sign-in. What remains is
// enough to know where you are and to read the page comfortably -- the
// wordmark, the scope name, and the theme toggle.
//
// The wordmark does what a wordmark always does -- goes home -- but it exits
// the shared view on the way, via the /s/exit route handler (sign out of the
// link account, then land on the public home page). Without that escape hatch
// there is no way out of a shared view at all, because share-link sessions
// ride the same cookies as a normal login: anyone with a real account who
// opens a share link (an admin testing their own link, say) is silently
// signed OUT of that account, and this nav strips every other route to a
// sign-in. Navigating home while still signed in as the link account would be
// worse than useless -- home renders empty for link accounts -- so the
// sign-out is what makes the logo do the expected thing.
//
// A plain <a>, not next/link: /s/exit is a route handler, and the full
// document navigation also drops every scrap of client state (query caches,
// contexts) left over from the shared session.
const SharedViewNav: React.FC<{
  scopeLabel: string | null;
  theme: string;
  ThemeIcon: React.ElementType;
  onCycleTheme: () => void;
}> = ({ scopeLabel, theme, ThemeIcon, onCycleTheme }) => (
  <nav data-slot="app-header" className="bg-header text-header-foreground shadow-md">
    <div className="container mx-auto px-4 py-4">
      <div className="flex items-center justify-between gap-4">
        <div className="flex items-center space-x-2 min-w-0">
          {/* eslint-disable-next-line @next/next/no-html-link-for-pages -- /s/exit is a route handler; the exit must be a full document navigation */}
          <a
            href="/s/exit"
            className="flex items-center space-x-2 hover:opacity-80 transition-opacity"
            title="Leave this shared view"
          >
            <Logo size={32} title="" aria-hidden />
            <span className="text-xl font-bold">CAMPFIRE</span>
          </a>
          {scopeLabel && (
            <span className="hidden sm:inline text-sm text-header-muted truncate border-l border-header-border pl-2 ml-2">
              Shared view · <span className="font-medium">{scopeLabel}</span>
            </span>
          )}
        </div>

        <button
          onClick={onCycleTheme}
          className="flex items-center text-header-muted hover:text-header-foreground transition-colors"
          aria-label={`Current theme: ${theme}. Click to change.`}
          title={`Theme: ${theme}`}
        >
          <ThemeIcon className="w-4 h-4" />
        </button>
      </div>

      {scopeLabel && (
        <div className="sm:hidden mt-2 text-sm text-header-muted truncate">
          Shared view · <span className="font-medium">{scopeLabel}</span>
        </div>
      )}
    </div>
  </nav>
);

export const Navigation: React.FC = () => {
  const pathname = usePathname();
  const { user, userProfile, signOut, isLinkAccount, liveAccess } = useAuth();
  const { theme, setTheme } = useTheme();
  const [mobileOpen, setMobileOpen] = useState(false);
  // a release's section is known in the browser only
  const [releaseSection, setReleaseSection] = useState<NavSection | null>(null);
  const section = navSection(pathname, null) ?? releaseSection;

  // Close the mobile menu on navigation.
  useEffect(() => {
    setMobileOpen(false);
  }, [pathname]);

  const cycleTheme = () => {
    const themes: Array<'light' | 'dark' | 'system'> = ['light', 'system', 'dark'];
    const currentIndex = themes.indexOf(theme);
    const nextIndex = (currentIndex + 1) % themes.length;
    setTheme(themes[nextIndex]);
  };

  const ThemeIcon = theme === 'dark' ? Moon : theme === 'light' ? Sun : Monitor;

  // Data releases (P6): behind NEXT_PUBLIC_DR_PAGES until the first real DR
  const releases = drPagesInNav(drPagesMode(), {
    signedIn: !!user && !isLinkAccount,
    isAdmin: !!userProfile?.is_admin,
  });

  // Imaging, spectroscopy, the map, the docs. A release has one scope, so each
  // menu holds its own releases; the page of every release, like
  // everything else that is not a primary destination, is in the footer. The
  // wordmark is the home link. Without live access the same words lead to the
  // releases.
  const navLinks: NavLink[] = !liveAccess ? [
    ...(releases ? [
      { href: '/releases?scope=imaging', label: 'Imaging', section: 'imaging' as const },
      { href: '/releases?scope=nirspec', label: 'Spectroscopy', section: 'nirspec' as const },
    ] : []),
    { href: '/map', label: 'Map', section: 'map' },
    { href: '/docs', label: 'Docs', section: 'docs' },
  ] : [
    releases
      ? {
          href: '/imaging', label: 'Imaging', section: 'imaging', live: true, children: [
            { href: '/imaging', label: 'Fields' },
            { href: '/releases?scope=imaging', label: 'Releases' },
          ],
        }
      : { href: '/imaging', label: 'Imaging', section: 'imaging', live: true },
    {
      href: '/nirspec', label: 'Spectroscopy', section: 'nirspec', live: true, children: [
        { href: '/nirspec', label: 'Catalog' },
        { href: '/nirspec/tags', label: 'Tags' },
        { href: '/nirspec/metadata', label: 'Metadata' },
        ...(releases ? [{ href: '/releases?scope=nirspec', label: 'Releases' }] : []),
      ],
    },
    { href: '/map', label: 'Map', section: 'map' },
    { href: '/docs', label: 'Docs', section: 'docs' },
  ];

  // The dead-link page (/s/inactive) stands alone. By the time someone lands
  // there they have no access to anything, so a full nav would offer a menu of
  // pages that all render empty -- the exact confusion the stripped nav exists
  // to avoid. It carries its own wordmark.
  if (pathname === '/s/inactive') return null;

  // The link account's profile carries the share label as its full_name, so the
  // scope is named without a second fetch.
  if (isLinkAccount) {
    return (
      <SharedViewNav
        scopeLabel={userProfile?.full_name ?? null}
        theme={theme}
        ThemeIcon={ThemeIcon}
        onCycleTheme={cycleTheme}
      />
    );
  }

  const onRelease = pathname.startsWith('/releases');
  const mobileLinkClass = (active: boolean) => `
    block px-3 py-2 rounded-lg text-sm font-medium transition-colors
    ${active
      ? 'text-header-foreground bg-header-hover'
      : 'text-header-muted hover:text-header-foreground hover:bg-header-hover'
    }
  `;

  return (
    <nav data-slot="app-header" className="bg-header text-header-foreground shadow-md">
      <Suspense fallback={null}><SectionProbe onSection={setReleaseSection} /></Suspense>
      <div className="container mx-auto px-4 py-4">
        <div className="flex items-center justify-between">
          {/* Logo — mark is decorative; the CAMPFIRE wordmark names the link */}
          <Link href="/" className="flex items-center space-x-2 hover:opacity-80 transition-opacity">
            <Logo size={32} title="" aria-hidden />
            <span className="text-xl font-bold">CAMPFIRE</span>
          </Link>

          {/* Navigation Links (desktop) */}
          <div className="hidden md:flex items-center space-x-8">
            {navLinks.map((link) =>
              link.children ? (
                <NavDropdown key={link.label} link={link} isActive={section === link.section} />
              ) : (
                <Link
                  key={link.href}
                  href={link.href}
                  data-live={link.live}
                  className={`
                    text-sm font-medium transition-colors pb-1 border-b-2
                    ${section === link.section
                      ? 'text-header-foreground border-primary'
                      : 'text-header-muted border-transparent hover:text-header-foreground hover:border-header-border'
                    }
                  `}
                >
                  {link.label}
                </Link>
              )
            )}

            {/* Theme Toggle */}
            <button
              onClick={cycleTheme}
              className="flex items-center space-x-1 text-sm text-header-muted hover:text-header-foreground transition-colors"
              aria-label={`Current theme: ${theme}. Click to change.`}
              title={`Theme: ${theme}`}
            >
              <ThemeIcon className="w-4 h-4" />
            </button>

            {/* User Menu */}
            {user ? (
              <div className="flex items-center space-x-4 ml-4 pl-4 border-l border-header-border">
                {userProfile?.is_admin && (
                  <Link
                    href="/admin"
                    className="flex items-center space-x-1 text-sm text-header-muted hover:text-header-foreground transition-colors"
                  >
                    <Shield className="w-4 h-4" />
                    <span>Admin</span>
                  </Link>
                )}
                <Link
                  href="/profile"
                  className="flex items-center space-x-2 text-sm text-header-muted hover:text-header-foreground transition-colors"
                >
                  <User className="w-4 h-4" />
                  <span>{userProfile?.full_name || user.email}</span>
                </Link>
                <button
                  onClick={() => signOut()}
                  className="flex items-center space-x-1 text-sm text-header-muted hover:text-header-foreground transition-colors"
                  aria-label="Sign out"
                >
                  <LogOut className="w-4 h-4" />
                </button>
              </div>
            ) : (
              <SignInLink
                className="text-sm font-medium text-header-muted hover:text-header-foreground transition-colors ml-4 pl-4 border-l border-header-border"
              >
                Sign In
              </SignInLink>
            )}
          </div>

          {/* Mobile controls */}
          <div className="flex md:hidden items-center space-x-3">
            <button
              onClick={cycleTheme}
              className="flex items-center text-header-muted hover:text-header-foreground transition-colors"
              aria-label={`Current theme: ${theme}. Click to change.`}
              title={`Theme: ${theme}`}
            >
              <ThemeIcon className="w-5 h-5" />
            </button>
            <button
              onClick={() => setMobileOpen(!mobileOpen)}
              className="flex items-center text-header-muted hover:text-header-foreground transition-colors"
              aria-label={mobileOpen ? 'Close menu' : 'Open menu'}
              aria-expanded={mobileOpen}
            >
              {mobileOpen ? <X className="w-6 h-6" /> : <Menu className="w-6 h-6" />}
            </button>
          </div>
        </div>

        {/* Mobile menu */}
        {mobileOpen && (
          <div className="md:hidden mt-4 pt-4 border-t border-header-border space-y-1">
            {navLinks.map((link) =>
              link.children ? (
                <div key={link.label} data-live={link.live}>
                  {link.children.map((child, i) => (
                    <Link
                      key={child.href}
                      href={child.href}
                      className={mobileLinkClass(section === link.section && (onRelease ? child.href.startsWith('/releases') : i === 0))}
                    >
                      {i === 0 ? link.label : `${link.label} · ${child.label}`}
                    </Link>
                  ))}
                </div>
              ) : (
                <Link key={link.href} href={link.href} data-live={link.live} className={mobileLinkClass(section === link.section)}>
                  {link.label}
                </Link>
              )
            )}

            <div className="pt-2 mt-2 border-t border-header-border space-y-1">
              {user ? (
                <>
                  {userProfile?.is_admin && (
                    <Link href="/admin" className={mobileLinkClass(pathname.startsWith('/admin'))}>
                      <span className="flex items-center gap-2"><Shield className="w-4 h-4" /> Admin</span>
                    </Link>
                  )}
                  <Link href="/profile" className={mobileLinkClass(pathname.startsWith('/profile'))}>
                    <span className="flex items-center gap-2">
                      <User className="w-4 h-4" /> {userProfile?.full_name || user.email}
                    </span>
                  </Link>
                  <button onClick={() => signOut()} className={`w-full text-left ${mobileLinkClass(false)}`}>
                    <span className="flex items-center gap-2"><LogOut className="w-4 h-4" /> Sign out</span>
                  </button>
                </>
              ) : (
                <SignInLink className={mobileLinkClass(false)}>Sign In</SignInLink>
              )}
            </div>
          </div>
        )}
      </div>
    </nav>
  );
};
