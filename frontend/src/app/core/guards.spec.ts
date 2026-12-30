import { TestBed } from '@angular/core/testing';
import { CanActivateFn, UrlTree, provideRouter } from '@angular/router';
import { Observable, firstValueFrom, of, throwError } from 'rxjs';

import { routes } from '../app.routes';
import { ApiService } from './api.service';
import { adminOnly, anyone, choosingModel, guestOnly, insideOnly } from './guards';
import { Session } from './models';

const ADMIN: Session = { user: { id: 'u1', email: 'someone@acme.test', full_name: 'Someone', role: 'admin' }, organisation: { id: 'o1', name: 'Acme' }, model: null };
const DEVELOPER: Session = { ...ADMIN, user: { ...ADMIN.user, role: 'developer' } };
const NEW_USER: Session = { ...ADMIN, user: { ...ADMIN.user, role: 'user' } };
const USER: Session = { ...NEW_USER, model: { id: 'm1', name: 'Savings' } };

/** true when the page may open, otherwise the address the visitor is sent to. */
async function visit(guard: CanActivateFn, session: Session | null): Promise<true | string> {
  TestBed.resetTestingModule();
  TestBed.configureTestingModule({
    providers: [provideRouter([]), { provide: ApiService, useValue: { me: () => (session ? of(session) : throwError(() => new Error('not signed in'))) } }],
  });
  const result = TestBed.runInInjectionContext(() => guard({} as never, {} as never)) as Observable<boolean | UrlTree>;
  const answer = await firstValueFrom(result);
  return answer === true ? true : String(answer);
}

describe('page guards', () => {
  it('send visitors to the sign-in page and let signed-in people work', async () => {
    expect(await visit(insideOnly, null)).toBe('/login');
    expect(await visit(insideOnly, ADMIN)).toBe(true);
    expect(await visit(adminOnly, ADMIN)).toBe(true);
    expect(await visit(guestOnly, null)).toBe(true);
    expect(await visit(guestOnly, ADMIN)).toBe('/train');
    expect(await visit(anyone, null)).toBe(true);
    expect(await visit(anyone, ADMIN)).toBe(true);
  });

  it('let users choose a model once and keep them out of the administration', async () => {
    expect(await visit(insideOnly, NEW_USER)).toBe('/choose-model');
    expect(await visit(choosingModel, NEW_USER)).toBe(true);
    expect(await visit(insideOnly, USER)).toBe(true);
    expect(await visit(choosingModel, USER)).toBe('/apply');
    expect(await visit(adminOnly, USER)).toBe('/apply');
    expect(await visit(choosingModel, ADMIN)).toBe('/train');
  });

  it('let the developer open everything an administrator can', async () => {
    expect(await visit(insideOnly, DEVELOPER)).toBe(true);
    expect(await visit(adminOnly, DEVELOPER)).toBe(true);
    expect(await visit(guestOnly, DEVELOPER)).toBe('/train');
  });

  it('protect every page except the front page, sign-in and sign-up', () => {
    const guarded = (guard: CanActivateFn) => routes.filter((r) => r.canActivate?.includes(guard)).map((r) => r.path);
    expect(guarded(adminOnly)).toEqual(['people', 'plan', 'train']);
    const open = routes.filter((r) => r.loadComponent && ![adminOnly, insideOnly, choosingModel].some((g) => r.canActivate?.includes(g))).map((r) => r.path);
    expect(open).toEqual(['', 'login', 'signup']);
  });
});
