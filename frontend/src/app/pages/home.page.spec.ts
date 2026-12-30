import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { of } from 'rxjs';

import { ApiService } from '../core/api.service';
import { PricePlan, Session } from '../core/models';
import { SessionStore } from '../core/session.store';
import { routes } from '../app.routes';
import { HomePage } from './home.page';

const SESSION: Session = { user: { id: 'u1', email: 'someone@acme.test', full_name: 'Someone', role: 'admin' }, organisation: { id: 'o1', name: 'Acme' }, model: null };

const PRO: PricePlan = { id: 'pro', name: 'Pro', price: 19, for: '', models: 1, samples: 1, pdfs: 1, pages: 1, people: 1, ai_chat: true };

/** The addresses of the page's links, by their text. */
function open(signedIn: Session | null, plans: PricePlan[] = []): Map<string, string> {
  TestBed.configureTestingModule({ imports: [HomePage], providers: [provideRouter([]), { provide: ApiService, useValue: { plans: () => of(plans) } }] });
  TestBed.inject(SessionStore).set(signedIn);
  const fixture = TestBed.createComponent(HomePage);
  fixture.detectChanges();
  const links = [...(fixture.nativeElement as HTMLElement).querySelectorAll('a')];
  return new Map(links.map((a) => [a.textContent!.trim(), a.getAttribute('href') ?? '']));
}

describe('Home page', () => {
  it('is the page at the root address, open to everyone', () => {
    const home = routes.find((r) => r.path === '');
    expect(home?.loadComponent).toBeDefined();
    expect(home?.redirectTo).toBeUndefined();
  });

  it('leads visitors to the separate log-in and sign-up pages', () => {
    const links = open(null);
    expect(links.get('Log in')).toBe('/login');
    expect(links.get('Sign up')).toBe('/signup');
    expect(links.get('Sign up your company')).toBe('/signup');
    expect([...links.values()]).toContain('/');  // the logo leads back here
  });

  it('offers the developer the plan details, not a plan to buy', () => {
    const links = open({ ...SESSION, user: { ...SESSION.user, role: 'developer' } }, [PRO]);
    expect(links.get('See plan details')).toBe('/plan');
    expect([...links.values()]).not.toContain('/signup');
    TestBed.resetTestingModule();
    expect(open(SESSION, [PRO]).get('See your plan')).toBe('/plan');
  });

  it('leads signed-in people back to their own start page instead', () => {
    const links = open(SESSION);
    expect(links.get('Go to your work')).toBe('/train');
    expect(links.has('Log in')).toBe(false);
    expect(links.has('Sign up')).toBe(false);
  });
});
