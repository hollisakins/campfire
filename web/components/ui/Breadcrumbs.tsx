'use client';

import React from 'react';
import Link from 'next/link';
import { ChevronRight } from 'lucide-react';
import { useAuth } from '@/lib/contexts/AuthContext';
import { PageVersionSelector } from '@/components/dr/PageVersionSelector';

interface BreadcrumbItem {
  label: string;
  href?: string;
}

interface BreadcrumbsProps {
  items: BreadcrumbItem[];
  className?: string;
}

export const Breadcrumbs: React.FC<BreadcrumbsProps> = ({ items, className = '' }) => {
  // Share-link visitors get no breadcrumbs:
  // every ancestor crumb points outside the shared scope, so the trail reads as
  // an invitation to explore a site that renders empty for them.
  const { isLinkAccount } = useAuth();
  if (isLinkAccount) return null;

  // The row also carries the version control (live or a release) on the pages
  // that can be browsed under a release: one place for it across the site.
  return (
    <div className={`flex min-h-[34px] flex-wrap items-center justify-between gap-x-4 gap-y-2 ${className}`}>
    <nav className="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1 text-sm">
      {items.map((item, index) => {
        const isLast = index === items.length - 1;

        return (
          <React.Fragment key={index}>
            {item.href && !isLast ? (
              <Link
                href={item.href}
                className="text-text-secondary hover:text-primary transition-colors"
              >
                {item.label}
              </Link>
            ) : (
              <span className={`min-w-0 [overflow-wrap:anywhere] ${isLast ? 'text-text-primary font-medium' : 'text-text-secondary'}`}>
                {item.label}
              </span>
            )}
            {!isLast && (
              <ChevronRight className="w-4 h-4 flex-shrink-0 text-text-secondary dark:text-text-tertiary" />
            )}
          </React.Fragment>
        );
      })}
    </nav>
    <PageVersionSelector />
    </div>
  );
};
