import { ChangeDetectionStrategy, Component, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { Router, RouterLink } from '@angular/router';

import { ApiError, ApiService } from '../core/api.service';
import { MIN_PASSWORD_LENGTH } from '../core/passwords';
import { PRODUCT_NAME } from '../core/brand';
import { SessionStore } from '../core/session.store';
import { BrandComponent } from '../shared/brand.component';
import { PageArtComponent } from '../shared/page-art.component';

const MAX_NAME_LENGTH = 120;

/** Registers a new company with one account. */
@Component({
  selector: 'app-sign-up-page',
  imports: [FormsModule, RouterLink, BrandComponent, PageArtComponent],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <div class="gate">
      <section class="gate-show">
        <a class="brand" routerLink="/" [attr.aria-label]="homeLabel"><app-brand class="large" /></a>
        <app-page-art class="gate-art" scene="sign-up" />
        <p class="gate-line">Finish one PDF by hand.<br />Every one after it follows.</p>
      </section>
      <section class="gate-form">
        <form class="stack" (ngSubmit)="submit()">
          <h1>Sign up your company</h1>
          <p class="muted">Train models and process PDFs. Only accounts in your company can open them.</p>
          <label class="field">Company name<input name="company" [(ngModel)]="companyName" autocomplete="organization" required
                 [maxlength]="maxName" /></label>
          <label class="field">Your name<input name="name" [(ngModel)]="fullName" autocomplete="name" required [maxlength]="maxName" /></label>
          <label class="field">Email<input type="email" name="email" [(ngModel)]="email" autocomplete="username" required maxlength="254" /></label>
          <label class="field">Password<input type="password" name="password" [(ngModel)]="password" required maxlength="200"
                 autocomplete="new-password" /></label>
          <p class="muted small">At least {{ minLength }} characters.</p>
          @if (error()) { <div class="alert danger" role="alert">{{ error() }}</div> }
          <button class="btn primary lg block" [class.is-busy]="busy()" [disabled]="busy()">Create company and continue</button>
          <a class="door" routerLink="/login">Already have an account? Sign in</a>
        </form>
      </section>
    </div>`,
})
export class SignUpPage {
  private readonly api = inject(ApiService);
  private readonly store = inject(SessionStore);
  private readonly router = inject(Router);
  readonly minLength = MIN_PASSWORD_LENGTH;
  readonly maxName = MAX_NAME_LENGTH;
  readonly homeLabel = `${PRODUCT_NAME}, home page`;
  readonly busy = signal(false);
  readonly error = signal<string | null>(null);
  companyName = '';
  fullName = '';
  email = '';
  password = '';

  /** The message for what is missing, or null when the form can be sent. The server checks everything again. */
  problem(): string | null {
    if (!this.companyName.trim() || !this.fullName.trim() || !this.email.trim() || !this.password) {
      return 'Please fill in every field.';
    }
    if (this.password.length < this.minLength) {
      return `The password needs at least ${this.minLength} characters.`;
    }
    return null;
  }

  submit(): void {
    const problem = this.problem();
    this.error.set(problem);
    if (problem) {
      return;
    }
    this.busy.set(true);
    this.api.signUp({ company_name: this.companyName, full_name: this.fullName, email: this.email, password: this.password })
      .subscribe({
        next: (session) => {
          this.password = '';
          this.store.set(session);
          void this.router.navigateByUrl(this.store.home());
        },
        error: (e: ApiError) => { this.busy.set(false); this.error.set(e.message); },
      });
  }
}
