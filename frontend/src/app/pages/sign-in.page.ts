import { ChangeDetectionStrategy, Component, inject, input, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { Router, RouterLink } from '@angular/router';

import { ApiError, ApiService } from '../core/api.service';
import { PRODUCT_NAME } from '../core/brand';
import { SessionStore } from '../core/session.store';
import { BrandComponent } from '../shared/brand.component';
import { PageArtComponent } from '../shared/page-art.component';

/** One sign-in for administrators and users. Users go on to choose their model. */
@Component({
  selector: 'app-sign-in-page',
  imports: [FormsModule, RouterLink, BrandComponent, PageArtComponent],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <div class="gate">
      <section class="gate-show">
        <a class="brand" routerLink="/" [attr.aria-label]="homeLabel"><app-brand class="large" /></a>
        <app-page-art class="gate-art" />
        <p class="gate-line">Finish one PDF by hand.<br />Every one after it follows.</p>
      </section>
      <section class="gate-form">
        <form class="stack" (ngSubmit)="submit()">
          <h1>Sign in</h1>
          <p class="muted">Administrators and users sign in here. Users get their account from their administrator.</p>
          @if (ended() && !error()) { <div class="alert warn">Your session has ended. Please sign in again.</div> }
          <label class="field">Email<input type="email" name="email" [(ngModel)]="email" autocomplete="username" required maxlength="254" /></label>
          <label class="field">Password<input type="password" name="password" [(ngModel)]="password" required maxlength="200"
                 autocomplete="current-password" /></label>
          @if (error()) { <div class="alert danger" role="alert">{{ error() }}</div> }
          <button class="btn primary lg block" [class.is-busy]="busy()" [disabled]="busy()">Sign in</button>
          <a class="door" routerLink="/signup">New company? Sign up</a>
        </form>
      </section>
    </div>`,
})
export class SignInPage {
  private readonly api = inject(ApiService);
  private readonly store = inject(SessionStore);
  private readonly router = inject(Router);
  /** From the address: set when an expired session led here. */
  readonly ended = input<string>();
  readonly homeLabel = `${PRODUCT_NAME}, home page`;
  readonly busy = signal(false);
  readonly error = signal<string | null>(null);
  email = '';
  password = '';

  submit(): void {
    if (!this.email.trim() || !this.password) {
      this.error.set('Please fill in every field.');
      return;
    }
    this.busy.set(true);
    this.error.set(null);
    this.api.signIn(this.email, this.password).subscribe({
      next: (session) => {
        this.store.set(session);
        void this.router.navigateByUrl(this.store.home());
      },
      error: (e: ApiError) => { this.busy.set(false); this.error.set(e.message); },
    });
  }
}
