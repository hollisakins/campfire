'use client';

import Link from 'next/link';
import { Button } from '@/components/ui/Button';
import { Card } from '@/components/ui/Card';
import { Camera, Sparkles, LogIn, BookOpen, Settings, Loader2 } from 'lucide-react';
import { Logo } from '@/components/brand/Logo';
import { useAuth } from '@/lib/contexts/AuthContext';

/** Hero + data-access cards for the landing page. Auth-dependent, so this stays
 *  a client component; the surrounding layout and the Updates feed are rendered
 *  by the server `app/page.tsx`. */
export function HomeContent() {
  const { user, userProfile, loading, liveAccess } = useAuth();

  const isLoggedIn = !!user && !!userProfile;
  const isGroupAccount = userProfile?.is_group_account ?? false;
  // The live catalog, or the releases for whoever does not read it.
  const imaging = liveAccess ? isLoggedIn && '/imaging' : '/releases?scope=imaging';
  const spectra = liveAccess ? isLoggedIn && '/nirspec' : '/releases?scope=nirspec';

  return (
    <>
      {/* Hero Section */}
      <div className="text-center mb-12">
        <div className="flex items-center justify-center mb-4">
          <Logo size={64} title="" aria-hidden />
        </div>
        <h1 className="text-5xl font-bold text-text-primary mb-4">
          CAMPFIRE
        </h1>
        <p className="text-xl text-text-secondary mb-2">
          COSMOS Archive of Multi-Program, multi-Field, multi-Instrument Reductions & Extractions
        </p>
        <p className="text-lg text-text-secondary">
          Reduced JWST imaging and spectroscopy of extragalactic deep fields
        </p>
      </div>

      {/* Loading state */}
      {loading ? (
        <div className="flex items-center justify-center py-12">
          <Loader2 className="w-8 h-8 animate-spin text-primary" />
        </div>
      ) : (
        <>
          {/* Data Access Cards */}
          <div className="grid md:grid-cols-2 gap-6 mb-8">
            {/* Imaging Card */}
            <Card className="p-8">
              <div className="flex items-center mb-4">
                <Camera className="w-8 h-8 text-primary mr-3" />
                <h2 className="text-2xl font-bold text-text-primary">Imaging</h2>
              </div>
              <p className="text-text-secondary mb-6">
                Browse and download reduced imaging mosaics from multiple survey fields.
              </p>
              {imaging ? (
                <Link href={imaging}>
                  <Button variant="secondary" className="w-full">
                    Browse Imaging Data
                  </Button>
                </Link>
              ) : (
                <Button variant="secondary" className="w-full" disabled>
                  Browse Imaging Data
                </Button>
              )}
            </Card>

            {/* NIRSpec Card */}
            <Card className="p-8">
              <div className="flex items-center mb-4">
                <Sparkles className="w-8 h-8 text-primary mr-3" />
                <h2 className="text-2xl font-bold text-text-primary">NIRSpec</h2>
              </div>
              <p className="text-text-secondary mb-6">
                Explore reduced spectroscopy data with interactive tools and quality assessments.
              </p>
              {spectra ? (
                <Link href={spectra}>
                  <Button variant="primary" className="w-full">
                    Browse NIRSpec Spectra
                  </Button>
                </Link>
              ) : (
                <Button variant="primary" className="w-full" disabled>
                  Browse NIRSpec Spectra
                </Button>
              )}
            </Card>
          </div>

          {/* Secondary Cards - depends on auth state */}
          <div className={`grid gap-6 mb-8 ${isLoggedIn && !isGroupAccount ? 'md:grid-cols-2' : 'md:grid-cols-2'}`}>
            {isLoggedIn ? (
              <>
                {/* Profile Settings Card - only for individual accounts */}
                {!isGroupAccount && (
                  <Card className="p-6">
                    <div className="flex items-center mb-3">
                      <Settings className="w-6 h-6 text-primary mr-2" />
                      <h3 className="text-lg font-semibold text-text-primary">
                        Settings
                      </h3>
                    </div>
                    <p className="text-text-secondary text-sm mb-4">
                      Configure your display preferences, spectrum settings, and manage API keys.
                    </p>
                    <Link href="/profile">
                      <Button variant="ghost" size="sm">
                        Go to Profile
                      </Button>
                    </Link>
                  </Card>
                )}

                {/* Docs Card */}
                <Card className="p-6">
                  <div className="flex items-center mb-3">
                    <BookOpen className="w-6 h-6 text-primary mr-2" />
                    <h3 className="text-lg font-semibold text-text-primary">
                      Documentation
                    </h3>
                  </div>
                  <p className="text-text-secondary text-sm mb-4">
                    Learn about the data products, inspection workflow, and how to use the archive.
                  </p>
                  <Link href="/docs">
                    <Button variant="ghost" size="sm">
                      View Docs
                    </Button>
                  </Link>
                </Card>
              </>
            ) : (
              <>
                {/* Login/Signup Card */}
                <Card className="p-6">
                  <div className="flex items-center mb-3">
                    <LogIn className="w-6 h-6 text-primary mr-2" />
                    <h3 className="text-lg font-semibold text-text-primary">
                      {liveAccess ? 'Access Required' : 'Your Account'}
                    </h3>
                  </div>
                  <p className="text-text-secondary text-sm mb-4">
                    {liveAccess
                      ? 'CAMPFIRE hosts JWST spectra and imaging. Log in or create an account to browse public programs; access codes unlock proprietary data.'
                      : 'Log in or create an account to browse and download the data releases.'}
                  </p>
                  <div className="flex gap-2">
                    <Link href="/login">
                      <Button variant="primary" size="sm">
                        Log In
                      </Button>
                    </Link>
                    <Link href="/signup">
                      <Button variant="ghost" size="sm">
                        Sign Up
                      </Button>
                    </Link>
                  </div>
                </Card>

                {/* Getting Started Card */}
                <Card className="p-6">
                  <div className="flex items-center mb-3">
                    <BookOpen className="w-6 h-6 text-primary mr-2" />
                    <h3 className="text-lg font-semibold text-text-primary">
                      Getting Started
                    </h3>
                  </div>
                  <p className="text-text-secondary text-sm mb-4">
                    New to CAMPFIRE? Learn about the archive, data products, and how to get started.
                  </p>
                  <Link href="/docs/getting-started">
                    <Button variant="ghost" size="sm">
                      Read Guide
                    </Button>
                  </Link>
                </Card>
              </>
            )}
          </div>
        </>
      )}
    </>
  );
}
