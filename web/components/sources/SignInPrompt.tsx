import { LogIn } from 'lucide-react';
import { SignInLink } from '@/components/auth/SignInLink';

/** The prompt a page that needs an account shows a signed-out visitor. */
export function SignInPrompt({ title }: { title: string }) {
  return (
    <div className="container mx-auto px-4 py-8">
      <div className="flex flex-col items-center justify-center py-16 text-center">
        <div className="mb-6 flex h-16 w-16 items-center justify-center rounded-full bg-card">
          <LogIn className="h-8 w-8 text-text-secondary" />
        </div>
        <h2 className="mb-6 text-2xl font-semibold text-text-primary">{title}</h2>
        <SignInLink className="inline-flex items-center gap-2 rounded-lg bg-primary px-6 py-3 text-on-primary transition-colors hover:bg-primary-hover">
          <LogIn className="h-5 w-5" />
          Sign In
        </SignInLink>
      </div>
    </div>
  );
}
