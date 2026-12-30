import { HttpInterceptorFn } from '@angular/common/http';
import { from, switchMap } from 'rxjs';

/** Tells hostinger/api.php the real type of an upload. */
const BODY_TYPE = 'X-Body-Type';

/** PHP takes files out of a form before api.php can pass them on. As plain bytes they arrive untouched; api.php restores the type. */
export const relayInterceptor: HttpInterceptorFn = (request, next) => {
  if (!window.APP_CONFIG?.isRelayed || !(request.body instanceof FormData)) {
    return next(request);
  }
  const form = new Response(request.body);
  const type = form.headers.get('Content-Type') ?? '';          // names the boundary between the files
  return from(form.arrayBuffer()).pipe(switchMap((bytes) => next(request.clone({
    body: new Blob([bytes]), setHeaders: { [BODY_TYPE]: type, 'Content-Type': 'application/octet-stream' },
  }))));
};
