import { defineConfig } from 'vite';
import { fileURLToPath } from 'url';

const here = (p: string) => fileURLToPath(new URL(p, import.meta.url));

export default defineConfig({
  root: here('.'),
  oxc: { jsx: { runtime: 'automatic' } },
  // plotly.js's dependencies (has-hover, …) expect Node's `global`.
  define: { global: 'globalThis' },
  optimizeDeps: { rolldownOptions: { transform: { define: { global: 'globalThis' } } } },
  server: { port: 5199, strictPort: true, fs: { allow: [here('../..')] } },
  resolve: {
    alias: [
      { find: '@/lib/hooks/useSpectrumJson', replacement: here('./mocks/useSpectrumJson.ts') },
      {
        find: /^@\/lib\/(contexts\/PreferencesContext|contexts\/ThemeContext|hooks\/useObjectLinesQuery)$/,
        replacement: here('./mocks/misc.tsx'),
      },
      { find: 'next/dynamic', replacement: here('./mocks/misc.tsx') },
      { find: '@/lib/sources/client', replacement: here('./mocks/sources.tsx') },
      { find: /^@\//, replacement: here('../..') + '/' },
    ],
  },
});
