import { ChangeDetectionStrategy, Component, computed, effect, inject, untracked } from '@angular/core';
import { Router, RouterLink, RouterLinkActive, RouterOutlet } from '@angular/router';

import { PRODUCT_NAME } from './core/brand';
import { ApiService } from './core/api.service';
import { BrandStore } from './core/brand.store';
import { ModelStore } from './core/model-store';
import { SessionStore } from './core/session.store';
import { AccountMenuComponent } from './shell/account-menu.component';
import { NotificationBellComponent } from './shell/notification-bell.component';
import { BrandComponent } from './shared/brand.component';
import { ElapsedComponent } from './shared/elapsed.component';
import { IconComponent, IconName } from './shared/icon.component';
import { ModalComponent } from './shared/modal.component';

interface MenuItem { path: string; label: string; icon: IconName }

const ADMIN_MENU: MenuItem[] = [
  { path: '/train', label: 'Training', icon: 'train' },
  { path: '/apply', label: 'Process PDF', icon: 'process' },
  { path: '/results', label: 'Results', icon: 'results' },
  { path: '/people', label: 'People', icon: 'people' },
  { path: '/plan', label: 'Plan', icon: 'bookmark' },
];
const USER_MENU: MenuItem[] = [
  { path: '/apply', label: 'Process PDF', icon: 'process' },
  { path: '/results', label: 'Results', icon: 'results' },
];

/** App shell. The bar appears only inside: after signing in and, for users, after choosing a model. */
@Component({
  selector: 'app-root',
  imports: [RouterOutlet, RouterLink, RouterLinkActive, AccountMenuComponent, BrandComponent, ElapsedComponent, IconComponent, ModalComponent, NotificationBellComponent],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    @if (isLoadingPage()) { <div class="page-loading" aria-hidden="true"></div> }
    @if (session.isInside()) {
      <header class="topbar">
        <a class="brand" routerLink="/" [attr.aria-label]="homeLabel"><app-brand /></a>
        <nav class="nav-main" aria-label="Main menu">
          @for (item of menu(); track item.path) {
            <a [routerLink]="item.path" routerLinkActive="active" ariaCurrentWhenActive="page" class="nav-link" [title]="item.label">
              <app-icon [name]="item.icon" /><span class="nav-text">{{ item.label }}</span></a>
          }
        </nav>
        <div class="bar-end">
          @if (session.model(); as m) {
            <span class="project-tag" [title]="m.name"><app-icon name="layers" [size]="18" /><span><strong>{{ m.name }}</strong><small>Your model</small></span></span>
          } @else if (store.trainingSince(); as since) {
            <a class="project-tag" routerLink="/train"><app-icon name="train" [size]="18" /><span><strong>Training</strong><small><app-elapsed [since]="since" /></small></span></a>
          } @else if (store.selected(); as m) {
            <a class="project-tag" routerLink="/train" [title]="m.name"><app-icon name="layers" [size]="18" />
              <span><strong>{{ m.name }}</strong><small>{{ m.pairs.length }} sample{{ m.pairs.length === 1 ? '' : 's' }}</small></span></a>
          }
          <app-notification-bell />
          <app-account-menu />
        </div>
      </header>
    }
    <main [class.content]="session.isInside()"><router-outlet /></main>
    @if (api.planLimit(); as limit) {
      <app-modal heading="Your plan does not include this" (closed)="api.planLimit.set(null)">
        <p>{{ limit }}</p>
        @if (session.isAdmin()) { <a class="btn primary" routerLink="/plan" (click)="api.planLimit.set(null)">See the plans</a> }
        @else { <p class="muted">Ask your administrator to change the plan.</p> }
      </app-modal>
    }`,
  styles: `.project-tag { color: inherit; } .project-tag:hover { text-decoration: none; }`,
})
export class App {
  protected readonly api = inject(ApiService);
  protected readonly store = inject(ModelStore);
  protected readonly session = inject(SessionStore);
  private readonly router = inject(Router);
  /** A page is being fetched or checked; the line for it appears only when that takes a moment. */
  protected readonly isLoadingPage = computed(() => this.router.currentNavigation() !== null);
  protected readonly homeLabel = `${PRODUCT_NAME}, home page`;
  protected readonly menu = computed(() => (this.session.isAdmin() ? ADMIN_MENU : USER_MENU));

  constructor() {
    const brand = inject(BrandStore);
    // Only a name: when it cannot be read, the last known one stays.
    this.api.config().subscribe({ next: (config) => brand.show(config.company_name), error: () => undefined });
    effect(() => {
      if (this.session.isInside()) {
        untracked(() => this.store.load());
      }
    });
  }
}
