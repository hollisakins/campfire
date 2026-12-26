'use client';

import Link from 'next/link';
import { useAuth } from '@/lib/contexts/AuthContext';
import { drPagesInNav, drPagesMode } from '@/lib/dr-pages';

const GITHUB_REPO = 'https://github.com/hollisakins/campfire';
const STATUS_PAGE = 'https://stats.uptimerobot.com/ajNDnzKMeM';

type FooterLink = { href: string; label: string; external?: boolean; live?: boolean };

/**
 * The site map. The header carries only the primary destinations (the two
 * instruments, the map, the docs); everything else a visitor may look for is
 * listed here, grouped: the page of every release, the updates feed, the
 * project links.
 */
export function Footer() {
  const { user, userProfile, isLinkAccount, liveAccess } = useAuth();
  const releases = drPagesInNav(drPagesMode(), {
    signedIn: !!user && !isLinkAccount,
    isAdmin: !!userProfile?.is_admin,
  });

  const groups: { title: string; links: FooterLink[] }[] = [
    {
      title: 'Data',
      links: [
        // A share link's catalog is the one view it was given, as in the header.
        ...(liveAccess && !isLinkAccount ? [
          { href: '/imaging', label: 'Imaging fields', live: true },
          { href: '/nirspec', label: 'NIRSpec catalog', live: true },
          { href: '/nirspec/metadata', label: 'NIRSpec metadata', live: true },
        ] : []),
        { href: '/map', label: 'Map' },
      ],
    },
    ...(releases
      ? [{
          title: 'Releases',
          links: [
            { href: '/releases', label: 'All releases' },
            { href: '/releases?scope=imaging', label: 'Imaging releases' },
            { href: '/releases?scope=nirspec', label: 'NIRSpec releases' },
          ],
        }]
      : []),
    {
      title: 'Help',
      links: [
        { href: '/docs', label: 'Docs' },
        { href: '/updates', label: 'Updates' },
        { href: STATUS_PAGE, label: 'Status', external: true },
      ],
    },
    {
      title: 'Project',
      links: [
        { href: GITHUB_REPO, label: 'GitHub', external: true },
        { href: `${GITHUB_REPO}/issues/new?template=bug_report.yml`, label: 'Report a bug', external: true },
        { href: `${GITHUB_REPO}/issues/new?template=feature_request.yml`, label: 'Request a feature', external: true },
      ],
    },
  ];

  const linkClass = 'text-text-secondary hover:text-primary transition-colors';
  return (
    <footer className="border-t border-border">
      <div className="container mx-auto px-4 py-8 text-sm">
        <div className="grid grid-cols-2 gap-8 sm:grid-cols-4">
          {groups.map((g) => (
            <div key={g.title}>
              <h2 className="mb-2 text-xs font-semibold uppercase tracking-wide text-text-tertiary">{g.title}</h2>
              <ul className="space-y-1.5">
                {g.links.map((l) => (
                  <li key={l.href} data-live={l.live}>
                    {l.external ? (
                      <a href={l.href} target="_blank" rel="noopener noreferrer" className={linkClass}>{l.label}</a>
                    ) : (
                      <Link href={l.href} className={linkClass}>{l.label}</Link>
                    )}
                  </li>
                ))}
              </ul>
            </div>
          ))}
        </div>
        <p className="mt-8 text-text-tertiary">&copy; {new Date().getFullYear()} Hollis Akins &middot; MIT License</p>
      </div>
    </footer>
  );
}
