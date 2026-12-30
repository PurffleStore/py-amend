import { Location } from '@angular/common';
import { Injectable, computed, inject, signal } from '@angular/core';
import { Observable, catchError, map, of, tap } from 'rxjs';

import { ApiService } from './api.service';
import { Session } from './models';

/** Who is signed in and, for users, the model of this session. The server enforces both; this only drives the view. */
@Injectable({ providedIn: 'root' })
export class SessionStore {
  private readonly api = inject(ApiService);
  private readonly addresses = inject(Location);
  private loaded = false;

  readonly session = signal<Session | null>(null);
  readonly user = computed(() => this.session()?.user ?? null);
  readonly organisation = computed(() => this.session()?.organisation ?? null);
  readonly model = computed(() => this.session()?.model ?? null);
  /** The developer's account: an administrator without a plan. */
  readonly isDeveloper = computed(() => this.user()?.role === 'developer');
  readonly isAdmin = computed(() => this.user()?.role === 'admin' || this.isDeveloper());
  /** Whether the working pages may be shown: users first choose a model. */
  readonly isInside = computed(() => this.isAdmin() || !!this.model());
  readonly home = computed(() => {
    if (!this.user()) return '/login';
    if (this.isAdmin()) return '/train';
    return this.model() ? '/apply' : '/choose-model';
  });

  /** The session behind the browser's cookie; asked once per page load. */
  load(): Observable<Session | null> {
    if (this.loaded) {
      return of(this.session());
    }
    return this.api.me().pipe(
      map((session): Session | null => session),
      catchError(() => of(null)),  // not signed in: the guards send the visitor to the sign-in page
      tap((session) => this.set(session)),
    );
  }

  set(session: Session | null): void {
    this.loaded = true;
    this.session.set(session);
  }

  /** Leaves with a full page load, so nothing of this account stays in memory. */
  leave(path = '/login'): void {
    window.location.assign(this.addresses.prepareExternalUrl(path));
  }
}
