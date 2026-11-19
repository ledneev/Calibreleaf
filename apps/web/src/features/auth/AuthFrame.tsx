import type { ReactNode } from "react";

/**
 * The frame of the pages a guest sees (sign-in, invitation; mobile design 3b, 3c). Phones: the
 * form full width on the page background, starting 40 px from the top so the button stays
 * above the keyboard. From md: a 400 px card with a hairline border, centered on the muted
 * surface.
 */
export function AuthFrame({ title, children }: { title: string; children: ReactNode }) {
  return (
    <main className="min-h-dvh bg-background px-6 pt-10 pb-[max(2rem,env(safe-area-inset-bottom))] md:flex md:items-center md:justify-center md:bg-muted md:p-6">
      <div className="mx-auto flex max-w-sm min-w-0 flex-col gap-4 md:w-100 md:max-w-none md:rounded-md md:border md:border-border md:bg-card md:p-8">
        <h1 className="font-heading text-headline">{title}</h1>
        {children}
      </div>
    </main>
  );
}
