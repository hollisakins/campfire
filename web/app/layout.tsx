import type { Metadata } from 'next';
import { Inter, JetBrains_Mono } from 'next/font/google';
import './globals.css';
import { AuthProvider } from '@/lib/contexts/AuthContext';
import { ThemeProvider } from '@/lib/contexts/ThemeContext';
import { PreferencesProvider } from '@/lib/contexts/PreferencesContext';
import { QueryProvider } from '@/lib/providers/QueryProvider';
import { ConditionalFooter } from '@/components/layout/ConditionalFooter';

// Direction 2 (Ember & Dusk): Inter for UI, JetBrains Mono for data/code.
const inter = Inter({
  subsets: ['latin'],
  variable: '--font-sans',
  display: 'swap',
});

const jetbrainsMono = JetBrains_Mono({
  subsets: ['latin'],
  variable: '--font-mono',
  display: 'swap',
});

// Inline script to prevent flash of wrong theme, and of parts that are hidden until it is known who reads
const themeScript = `
  (function() {
    try {
      const theme = localStorage.getItem('campfire-theme');
      const prefersDark = window.matchMedia('(prefers-color-scheme: dark)').matches;
      if (theme === 'dark' || (theme === 'system' && prefersDark) || (!theme && prefersDark)) {
        document.documentElement.classList.add('dark');
      }
      // The last answer (AuthContext.tsx): a reader of the live catalog does not wait for this page's.
      if (localStorage.getItem('campfire-live') === '1') document.documentElement.dataset.liveKnown = '';
    } catch (e) {}
  })();
`;

export const metadata: Metadata = {
  // Absolute urls for og:image & co. On Vercel, Next derived this from the
  // platform's VERCEL_URL variables; the self-hosted container has none and
  // Next then falls back to http://localhost:<port>, which is what the object
  // pages emitted after the web cutover (ops/README.md, step 6).
  metadataBase: new URL(process.env.NEXT_PUBLIC_APP_URL || 'http://localhost:3000'),
  title: 'CAMPFIRE - JWST Spectroscopy Archive',
  description: 'COSMOS Archive of Multi-Program, multi-Field, multi-Instrument Reductions & Extractions',
  // Nothing in CAMPFIRE is indexed. The
  // X-Robots-Tag header in next.config.ts covers responses this cannot reach
  // (redirects, API routes); this covers crawlers that only parse HTML.
  robots: { index: false, follow: false },
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="en" suppressHydrationWarning>
      <head>
        <script dangerouslySetInnerHTML={{ __html: themeScript }} />
      </head>
      <body className={`${inter.variable} ${jetbrainsMono.variable} font-sans antialiased min-h-screen flex flex-col bg-background text-text-primary`}>
        <QueryProvider>
          <AuthProvider>
            <ThemeProvider>
              <PreferencesProvider>
                {children}
                <ConditionalFooter />
              </PreferencesProvider>
            </ThemeProvider>
          </AuthProvider>
        </QueryProvider>
      </body>
    </html>
  );
}
