import { ChangeDetectionStrategy, Component, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';

import { ApiError, ApiService } from '../core/api.service';
import { MIN_PASSWORD_LENGTH } from '../core/passwords';
import { SessionStore } from '../core/session.store';
import { IconComponent } from '../shared/icon.component';
import { ModalComponent } from '../shared/modal.component';

@Component({
  selector: 'app-account-menu',
  imports: [FormsModule, IconComponent, ModalComponent],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { '(document:keydown.escape)': 'isOpen.set(false)' },
  template: `
    <button class="bar-btn named" (click)="isOpen.set(!isOpen())" [attr.aria-expanded]="isOpen()" aria-label="Account">
      <app-icon name="user" /><span class="hide-narrow">{{ store.user()?.full_name }}</span></button>
    @if (isOpen()) {
      <button class="menu-screen" aria-label="Close menu" tabindex="-1" (click)="isOpen.set(false)"></button>
      <div class="menu" animate.leave="is-leaving">
        <div class="menu-title"><strong>{{ store.user()?.full_name }}</strong><span class="muted small">{{ store.organisation()?.name }}</span><span class="muted small">{{ store.user()?.email }}</span></div>
        <button class="menu-item" (click)="isChanging.set(true); isOpen.set(false)"><app-icon name="key" /> Change password</button>
        <button class="menu-item" (click)="signOut()"><app-icon name="exit" /> Sign out</button>
        @if (!store.isAdmin()) { <p class="muted small menu-note">To work with another model, sign out and sign in again.</p> }
        @if (error()) { <div class="alert danger">{{ error() }}</div> }
      </div>
    }
    @if (isChanging()) {
      <app-modal heading="Change password" (closed)="isChanging.set(false)">
        <form class="stack" (ngSubmit)="changePassword()">
          <label class="field">Current password
            <input type="password" name="current" [(ngModel)]="current" autocomplete="current-password" required /></label>
          <label class="field">New password
            <input type="password" name="next" [(ngModel)]="next" autocomplete="new-password" required /></label>
          <p class="muted small">At least {{ minLength }} characters. You sign in again afterwards.</p>
          @if (error()) { <div class="alert danger">{{ error() }}</div> }
          <button class="btn primary" [disabled]="!current || next.length < minLength">Change password</button>
        </form>
      </app-modal>
    }`,
})
export class AccountMenuComponent {
  readonly store = inject(SessionStore);
  private readonly api = inject(ApiService);
  readonly minLength = MIN_PASSWORD_LENGTH;
  readonly isOpen = signal(false);
  readonly isChanging = signal(false);
  readonly error = signal<string | null>(null);
  current = '';
  next = '';

  signOut(): void {
    this.api.signOut().subscribe({ next: () => this.leave(), error: (e: ApiError) => this.error.set(e.message) });
  }

  changePassword(): void {
    this.error.set(null);
    this.api.changePassword(this.current, this.next).subscribe({
      next: () => this.leave(),
      error: (e: ApiError) => this.error.set(e.message),
    });
  }

  private leave(): void {
    this.store.leave('/login');
  }
}
