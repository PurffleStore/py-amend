import { HttpErrorResponse, HttpInterceptorFn } from '@angular/common/http';
import { inject, Injector } from '@angular/core';
import { tap } from 'rxjs';

import { SessionStore } from './session.store';

const UNAUTHORIZED = 401;

/** An expired or ended session leads back to the sign-in page. */
export const sessionInterceptor: HttpInterceptorFn = (request, next) => {
  const injector = inject(Injector);  // the store itself uses HTTP, so it is looked up only when needed
  return next(request).pipe(tap({
    error: (error: unknown) => {
      if (!(error instanceof HttpErrorResponse) || error.status !== UNAUTHORIZED) {
        return;
      }
      const store = injector.get(SessionStore);
      if (store.user()) {
        store.leave('/login?ended=1');
      }
    },
  }));
};
