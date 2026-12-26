import { HomeContent } from '@/components/home/HomeContent';
import { UpdatesSection } from '@/components/updates/UpdatesSection';
import { getVisibleUpdates } from '@/lib/updates/visibility';

// Rendering mode is decided by getVisibleUpdates: static when no updates are
// program-gated, dynamic (per-viewer) once a gated update is published.

export default async function Home() {
  // the landing feed shows no bodies: keep them out of the page
  const entries = (await getVisibleUpdates()).map((entry) => ({ ...entry, body: '' }));

  return (
    <div className="container mx-auto px-4 py-12">
      <div className="max-w-4xl mx-auto">
        <HomeContent />
        <UpdatesSection entries={entries} />
      </div>
    </div>
  );
}
