import { ChangeDetectionStrategy, Component, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { Router, RouterLink } from '@angular/router';

import { ApiError, ApiService } from '../core/api.service';
import { ModelOption } from '../core/models';
import { SessionStore } from '../core/session.store';
import { BrandComponent } from '../shared/brand.component';
import { IconComponent } from '../shared/icon.component';

/** The step between signing in and working: the model stays fixed until signing out. */
@Component({
  selector: 'app-choose-model-page',
  imports: [FormsModule, RouterLink, BrandComponent, IconComponent],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <div class="choose">
      <header><a class="brand" routerLink="/" aria-label="Home page"><app-brand /></a><button class="bar-btn named" (click)="signOut()"><app-icon name="exit" /> Sign out</button></header>
      <section class="choose-card" [class.opening]="opening()">
        <h1>Welcome, {{ store.user()?.full_name }}</h1>
        @if (loading()) {
          <div class="skeleton tall"></div>
        } @else if (models().length) {
          <p class="muted">Choose the model you will work with.</p>
          <label class="field">Model
            <select name="model" [ngModel]="modelId()" (ngModelChange)="modelId.set($event)">
              <option value="" disabled>Select a model</option>
              @for (m of models(); track m.id) { <option [value]="m.id">{{ m.name }}</option> }
            </select></label>
          <button class="btn primary lg block" (click)="enter()" [class.is-busy]="opening()" [disabled]="!modelId() || opening()">{{ opening() ? 'Opening the model' : 'Open model' }}</button>
          <p class="muted small">To work with another model later, sign out and sign in again.</p>
        } @else if (!error()) {
          <p class="muted">No model is assigned to you yet. Ask your administrator for access, then sign in again.</p>
        }
        @if (error()) { <div class="alert danger" role="alert">{{ error() }}</div> }
      </section>
    </div>`,
})
export class ChooseModelPage {
  readonly store = inject(SessionStore);
  private readonly api = inject(ApiService);
  private readonly router = inject(Router);
  readonly models = signal<ModelOption[]>([]);
  readonly modelId = signal('');
  readonly loading = signal(true);
  readonly opening = signal(false);
  readonly error = signal<string | null>(null);

  constructor() {
    this.api.myModels().subscribe({
      next: (models) => { this.models.set(models); this.loading.set(false); },
      error: (e: ApiError) => { this.error.set(e.message); this.loading.set(false); },
    });
  }

  enter(): void {
    this.opening.set(true);
    this.error.set(null);
    this.api.chooseModel(this.modelId()).subscribe({
      next: (session) => { this.store.set(session); void this.router.navigateByUrl(this.store.home()); },
      error: (e: ApiError) => { this.opening.set(false); this.error.set(e.message); },
    });
  }

  signOut(): void {
    this.api.signOut().subscribe({ next: () => this.store.leave(), error: (e: ApiError) => this.error.set(e.message) });
  }
}
