import type { Metadata } from 'next';
import { releaseTitle } from '@/app/releases/gate';
import { SourceObjectPage } from '@/components/sources/SourceObjectPage';

export const dynamic = 'force-dynamic';

export async function generateMetadata({ params }: { params: Promise<{ tag: string; name: string }> }): Promise<Metadata> {
  const { tag, name } = await params;
  return { title: `${decodeURIComponent(name)} - ${await releaseTitle(decodeURIComponent(tag))} - CAMPFIRE` };
}

export default async function SnapshotObjectPage({
  params, searchParams,
}: {
  params: Promise<{ tag: string; name: string }>;
  searchParams: Promise<Record<string, string | string[] | undefined>>;
}) {
  const { tag, name } = await params;
  return (
    <SourceObjectPage
      kind="snapshot"
      tag={decodeURIComponent(tag)}
      name={decodeURIComponent(name)}
      searchParams={await searchParams}
    />
  );
}
