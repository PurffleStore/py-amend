import { TestBed } from '@angular/core/testing';
import { of, throwError } from 'rxjs';

import { ApiError, ApiService } from '../core/api.service';
import { Billing, PricePlan, UserRole } from '../core/models';
import { SessionStore } from '../core/session.store';
import { includes } from '../shared/plan-cards.component';
import { PlanPage } from './plan.page';

const plan = (id: PricePlan['id'], name: string, price: number, n: number | null): PricePlan => ({ id, name, price, for: '', models: n, samples: n, pdfs: n, pages: n, people: n, ai_chat: n !== 1 });
const FREE: Billing = {
  is_unlimited: false,
  is_set_up: true, is_enforced: true, plan: 'free', plans: [plan('free', 'Free', 0, 1), plan('pro', 'Pro', 19, 10), plan('premium', 'Premium', 49, null)], used: { models: 1, pdfs: 0, people: 1 },
  manage_url: 'https://library.test', checkout: { pro: 'https://shop.test/?variant=Pro', premium: 'https://shop.test/?variant=Premium' }, subscription: null,
};
const PAID: Billing = { ...FREE, plan: 'pro', subscription: { plan: 'pro', status: 'active', email: 'b@b.test', recurrence: 'monthly', purchased: '2026-12-27T10:00:00Z', checked: '2026-12-27T10:00:00Z', problem: '', is_paying: true, is_test: false, key: '••••••••CCCCCCCC' } };

const UNLIMITED: Billing = { ...FREE, is_unlimited: true, plan: null, manage_url: '', checkout: {} };

function open(billing: Billing, role: UserRole = 'admin') {
  const api = { billing: () => of(billing), activateLicense: vi.fn(() => of(PAID)), checkLicense: vi.fn(() => of(FREE)), removeLicense: vi.fn(() => of(FREE)) };
  TestBed.configureTestingModule({ providers: [{ provide: ApiService, useValue: api }] });
  TestBed.inject(SessionStore).set({ user: { id: 'u1', email: 'a@acme.test', full_name: 'A', role }, organisation: { id: 'o1', name: 'Acme' }, model: null });
  const fixture = TestBed.createComponent(PlanPage);
  fixture.detectChanges();
  const page = fixture.nativeElement as HTMLElement;
  return { fixture, api, page, component: fixture.componentInstance, links: () => [...page.querySelectorAll<HTMLAnchorElement>('app-plan-cards a')].map((a) => a.href) };
}

describe('PlanPage', () => {
  it('offers the paid plans and activates one with the license key', () => {
    const { fixture, api, page, component, links } = open(FREE);
    expect(links()).toEqual(['https://shop.test/?variant=Pro', 'https://shop.test/?variant=Premium']);
    component.key.set(' KEY-12345 ');
    component.activate();
    fixture.detectChanges();
    expect(api.activateLicense).toHaveBeenCalledWith('KEY-12345');
    expect(page.textContent).toContain('The Pro plan is active');
    expect(component.key()).toBe('');
    expect(links().every((l) => l.startsWith('https://library.test'))).toBe(true);   // no second subscription by accident
  });

  it('keeps the key and says why when it was refused', () => {
    const { fixture, api, page, component } = open(FREE);
    api.activateLicense.mockReturnValue(throwError(() => new ApiError('Gumroad does not know this key.', 422)));
    component.key.set('KEY-12345');
    component.activate();
    fixture.detectChanges();
    expect(page.textContent).toContain('Gumroad does not know this key.');
    expect(component.key()).toBe('KEY-12345');
  });

  it('sells nothing before payment is set up', () => {
    const { page, links } = open({ ...FREE, is_set_up: false, checkout: {} });
    expect(page.textContent).toContain('Payment is not set up');
    expect(page.textContent).not.toContain('Limits are switched off');
    expect(links()).toEqual([]);
    expect(page.querySelector('input')).toBeNull();
  });

  it('says when the limits are switched off', () => {
    const { page } = open({ ...FREE, is_set_up: false, is_enforced: false, checkout: {} });
    expect(page.textContent).toContain('Limits are switched off');
  });

  it('shows the developer every plan, with nothing to buy or activate', () => {
    for (const billing of [UNLIMITED, { ...UNLIMITED, is_set_up: false }]) {
      TestBed.resetTestingModule();
      const { page } = open(billing, 'developer');
      expect([...page.querySelectorAll('app-plan-cards h3')].map((h) => h.textContent)).toEqual(['Free', 'Pro', 'Premium']);
      expect(page.textContent).toContain('Unlimited admin access');
      expect(page.textContent).toContain('$49');
      expect(page.querySelectorAll('a, button, input, form')).toHaveLength(0);
      expect(page.textContent).not.toMatch(/gumroad|license|payment is not set up|your plan/i);
    }
  });

  it('puts the limits in words', () => {
    expect(includes(FREE.plans[0])).toContain('1 PDF processed a month');
    expect(includes(FREE.plans[2])).toContain('Unlimited PDFs processed');
  });
});
