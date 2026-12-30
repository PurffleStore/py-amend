import { DatePipe } from '@angular/common';
import { ChangeDetectionStrategy, Component, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { Observable } from 'rxjs';

import { ApiError, ApiService } from '../core/api.service';
import { Billing, PlanId, SubscriptionStatus } from '../core/models';
import { SessionStore } from '../core/session.store';
import { IconComponent } from '../shared/icon.component';
import { PlanCardsComponent } from '../shared/plan-cards.component';

const STATUS_TEXT: Record<SubscriptionStatus, string> = {
  active: 'Active', cancelled: 'Cancelled, paid until the period ends', past_due: 'Payment failed', ended: 'Subscription ended', revoked: 'Refunded or charged back', invalid: 'License no longer valid',
};

/** The company's plan: paid on Gumroad, activated with the license key of the purchase. */
@Component({
  selector: 'app-plan-page',
  imports: [DatePipe, FormsModule, IconComponent, PlanCardsComponent],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <header class="page-head"><div><h1>Plan</h1><p class="muted">@if (session.isDeveloper()) { The plans that companies can buy. } @else { Your company's plan, paid securely through Gumroad. }</p></div></header>
    @if (error()) { <div class="alert danger" role="alert">{{ error() }}</div> }
    @if (notice()) { <div class="alert ok" role="status">{{ notice() }}</div> }
    @if (billing(); as b) {
      @if (!b.is_set_up && !b.is_unlimited) { <div class="alert warn">Payment is not set up on this server yet, so larger plans cannot be bought. PAYMENT.md in the project folder explains how to connect the Gumroad product.</div> }
      @if (!b.is_enforced) { <div class="alert warn">Limits are switched off on this server.</div> }

      <section class="panel" aria-label="Used so far">
        <div class="panel-head"><div><h2>{{ b.is_unlimited ? 'Unlimited admin access' : current(b)?.name + ' plan' }}</h2><p class="muted small">@if (b.is_unlimited) { Your account has no limits and needs no plan or payment. } @else { Your company's current usage. The PDF count resets every month. }</p></div></div>
        <div class="usage">
          @for (u of usage(b); track u.label) {
            <div><span>{{ u.label }}</span><strong>{{ u.used }}<small class="muted"> of {{ u.most ?? 'unlimited' }}</small></strong>
              <span class="meter" [class.full]="u.most !== null && u.used >= u.most" aria-hidden="true"><i [style.width.%]="u.most ? (100 * u.used) / u.most : 0"></i></span></div>
          }
        </div>
      </section>

      <app-plan-cards [plans]="b.plans" [currentId]="b.plan">
        <ng-template let-plan>
          @if (b.is_unlimited) { <span class="muted small">Not needed for your account</span> }
          @else if (plan.id === b.plan) { <span class="badge ok">Your plan</span> }
          @else if (plan.id === 'free') { <span class="muted small">Applies when no subscription is active</span> }
          @else if (b.subscription?.is_paying) { <a class="btn block" [href]="b.manage_url" target="_blank" rel="noopener noreferrer">Change plan on Gumroad <app-icon name="open" [size]="16" /></a> }
          @else if (checkoutOf(b, plan.id); as address) { <a class="btn primary block" [href]="address" target="_blank" rel="noopener noreferrer" (click)="picked.set(plan.name)">Choose {{ plan.name }} <app-icon name="open" [size]="16" /></a> }
          @else { <button class="btn block" disabled>Not available yet</button> }
        </ng-template>
      </app-plan-cards>

      @if (b.is_set_up && !b.is_unlimited) {
        <section class="panel license">
          <div class="panel-head"><div><h2><app-icon name="key" /> License key</h2></div>
            <span [class]="'badge ' + (b.subscription ? (b.subscription.is_paying ? 'ok' : 'danger') : '')">{{ b.subscription ? text[b.subscription.status] : 'Not activated' }}</span></div>
          @if (picked()) { <div class="alert ok" role="status">Gumroad opened in a new tab. After paying for {{ picked() }}, copy the license key from the receipt and paste it here.</div> }
          @if (b.subscription; as s) {
            <dl><dt>Key</dt><dd><code>{{ s.key }}</code>{{ s.is_test ? ' (test purchase)' : '' }}</dd><dt>Bought by</dt><dd>{{ s.email || '–' }}</dd>
              <dt>Bought on</dt><dd>{{ s.purchased ? (s.purchased | date: 'd MMM y') : '–' }}{{ s.recurrence ? ', billed ' + s.recurrence : '' }}</dd>
              <dt>Last checked</dt><dd>{{ s.checked | date: 'd MMM y, HH:mm' }}{{ s.problem ? '. ' + s.problem : '' }}</dd></dl>
          } @else {
            <ol class="muted small"><li>Choose a plan above and pay on Gumroad.</li><li>Gumroad sends a receipt with your license key.</li><li>Paste the key here. The plan is active at once.</li></ol>
          }
          <form (ngSubmit)="activate()">
            <label class="field">{{ b.subscription ? 'Replace the license key' : 'Paste your license key' }}
              <input name="key" [ngModel]="key()" (ngModelChange)="key.set($event)" autocomplete="off" spellcheck="false" maxlength="200" placeholder="XXXXXXXX-XXXXXXXX-XXXXXXXX-XXXXXXXX" /></label>
            <button class="btn primary" [class.is-busy]="busy()" [disabled]="busy() || !key().trim()">{{ busy() ? 'Checking' : 'Activate' }}</button>
          </form>
          @if (b.subscription) {
            <div class="row gap wrap">
              <a class="btn ghost sm" [href]="b.manage_url" target="_blank" rel="noopener noreferrer">Manage subscription <app-icon name="open" [size]="16" /></a>
              <button class="btn ghost sm" [disabled]="busy()" (click)="checkNow()">Check now</button>
              <button class="btn ghost sm danger-text" [disabled]="busy()" (click)="remove()">Remove license</button>
            </div>
          }
        </section>
      }
    } @else if (!error()) { <div class="skeleton tall"></div> }`,
  styles: `
    .usage { display: grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr)); gap: 28px; }
    .usage > div { display: flex; flex-direction: column; gap: 5px; } .usage strong { font-size: var(--text-2xl); } .usage small { font-size: var(--text-md); font-weight: 400; }
    .meter { width: 100%; height: 7px; margin-top: var(--space-1); border-radius: 4px; background: var(--surface-3); overflow: hidden; } .meter i { display: block; height: 100%; max-width: 100%; border-radius: inherit; background: var(--primary); transform-origin: left; animation: grow-x 700ms var(--ease) 200ms backwards; } .meter.full i { background: var(--danger); }
    .license { margin-top: 18px; } .license h2 { display: flex; align-items: center; gap: var(--space-2); } .license ol { margin: 0 0 14px; padding-left: 20px; }
    dl { display: grid; grid-template-columns: max-content minmax(0, 1fr); gap: 6px 18px; margin: 0 0 16px; font-size: var(--text-md); } dt { color: var(--muted); } dd { margin: 0; overflow-wrap: anywhere; }
    form { display: flex; align-items: flex-end; gap: 10px; flex-wrap: wrap; margin-bottom: 10px; } form .field { flex: 1 1 320px; }`,
})
export class PlanPage {
  private readonly api = inject(ApiService);
  readonly session = inject(SessionStore);
  readonly text = STATUS_TEXT;
  readonly billing = signal<Billing | null>(null);
  readonly key = signal('');
  readonly busy = signal(false);
  readonly error = signal<string | null>(null);
  readonly notice = signal<string | null>(null);
  /** The plan whose checkout was opened. */
  readonly picked = signal<string | null>(null);

  constructor() { this.run(this.api.billing()); }

  current(b: Billing) { return this.plan(b, b.plan); }
  private plan(b: Billing, id: PlanId | null) { return b.plans.find((p) => p.id === id); }
  checkoutOf(b: Billing, id: PlanId): string | undefined { return b.checkout[id]; }
  usage(b: Billing) {
    const plan = this.current(b);
    return [{ label: 'PDFs processed this month', used: b.used.pdfs, most: plan?.pdfs ?? null }, { label: 'Models', used: b.used.models, most: plan?.models ?? null },
      { label: 'Accounts', used: b.used.people, most: plan?.people ?? null }];
  }

  private run(request: Observable<Billing>, done?: (b: Billing) => string): void {
    this.busy.set(true);
    this.error.set(null);
    this.notice.set(null);
    request.subscribe({
      next: (b) => { this.busy.set(false); this.billing.set(b); if (done) this.notice.set(done(b)); },
      error: (e: ApiError) => { this.busy.set(false); this.error.set(e.message); },
    });
  }

  activate(): void {
    this.run(this.api.activateLicense(this.key().trim()), (b) => { this.key.set(''); this.picked.set(null); return `The ${this.current(b)?.name} plan is active for your company.`; });
  }
  checkNow(): void { this.run(this.api.checkLicense(), (b) => b.subscription?.problem || `Checked with Gumroad. Your plan is ${this.current(b)?.name}.`); }
  remove(): void {
    if (!window.confirm('Remove the license from this company? The subscription on Gumroad is not cancelled by this.')) return;
    this.run(this.api.removeLicense(), () => 'The license was removed.');
  }
}
