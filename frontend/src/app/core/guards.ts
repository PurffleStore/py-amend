import { inject } from '@angular/core';
import { CanActivateFn, CanDeactivateFn, Router } from '@angular/router';
import { map } from 'rxjs';

import { SessionStore } from './session.store';

/** Lets a page open when `allowed`; everyone else goes to the page that is right for them. */
function guard(allowed: (store: SessionStore) => boolean): CanActivateFn {
  return () => {
    const store = inject(SessionStore);
    const router = inject(Router);
    return store.load().pipe(map(() => allowed(store) || router.parseUrl(store.home())));
  };
}

/** Opens for everyone; still loads the session first, so the page knows who is signed in. */
export const anyone = guard(() => true);
export const guestOnly = guard((s) => !s.user());
export const adminOnly = guard((s) => s.isAdmin());
/** Administrators, and users who chose their model. */
export const insideOnly = guard((s) => s.isInside());
export const choosingModel = guard((s) => !!s.user() && !s.isInside());

/** Asks before changes that were not applied are lost. */
export const keepOpenChanges: CanDeactivateFn<{ hasOpenChanges(): boolean }> = (page) =>
  !page.hasOpenChanges() || confirm('Your changes are not applied yet. Leave this page and lose them?');
