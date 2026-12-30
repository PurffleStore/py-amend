import { ChangeDetectionStrategy, Component, DestroyRef, inject, signal } from '@angular/core';
import { DatePipe } from '@angular/common';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { Router } from '@angular/router';
import { EMPTY, catchError, switchMap, timer } from 'rxjs';

import { ApiService } from '../core/api.service';
import { Notice, NoticeList } from '../core/models';
import { IconComponent } from '../shared/icon.component';

const POLL_MS = 20_000;
const TOAST_MS = 7_000;

/** The caller's notifications: a bell with a count, a list, and a short message when something new arrives. */
@Component({
  selector: 'app-notification-bell',
  imports: [DatePipe, IconComponent],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { '(document:keydown.escape)': 'isOpen.set(false)' },
  template: `
    <button class="bar-btn" (click)="toggle()" [attr.aria-expanded]="isOpen()"
            [attr.aria-label]="'Notifications, ' + unread() + ' unread'">
      <app-icon name="bell" />
      @if (unread()) { <span class="count-dot">{{ unread() }}</span> }
    </button>
    @if (isOpen()) {
      <button class="menu-screen" aria-label="Close notifications" tabindex="-1" (click)="isOpen.set(false)"></button>
      <div class="menu notices" animate.leave="is-leaving">
        <strong class="menu-title">Notifications</strong>
        @for (n of items(); track n.id) {
          <button class="notice" [class.fresh]="!n.is_read" (click)="open(n)">
            <strong>{{ n.title }}</strong><span>{{ n.body }}</span>
            <time class="muted small">{{ n.created | date: 'd MMM, HH:mm' }}</time>
          </button>
        } @empty { <p class="muted menu-note">Nothing yet. PDFs sent for training and their reviews appear here.</p> }
      </div>
    }
    @if (toast(); as t) {
      <button class="toast" role="status" animate.leave="is-leaving" (click)="open(t)"><app-icon name="bell" /><span><strong>{{ t.title }}</strong>{{ t.body }}</span></button>
    }`,
})
export class NotificationBellComponent {
  private readonly api = inject(ApiService);
  private readonly router = inject(Router);
  readonly items = signal<Notice[]>([]);
  readonly unread = signal(0);
  readonly isOpen = signal(false);
  readonly toast = signal<Notice | null>(null);
  private newestSeen = 0;
  private toastTimer?: ReturnType<typeof setTimeout>;

  constructor() {
    timer(0, POLL_MS).pipe(
      // A failed poll is simply tried again; the pages themselves report connection problems.
      switchMap(() => this.api.notices().pipe(catchError(() => EMPTY))),
      takeUntilDestroyed(),
    ).subscribe((list) => this.receive(list));
    inject(DestroyRef).onDestroy(() => clearTimeout(this.toastTimer));
  }

  toggle(): void {
    this.isOpen.update((open) => !open);
    if (this.isOpen() && this.unread()) {
      // When this fails the count simply stays until the next time the list is opened.
      this.api.markNoticesRead().subscribe({ next: () => this.unread.set(0), error: () => undefined });
    }
  }

  open(notice: Notice): void {
    this.isOpen.set(false);
    this.toast.set(null);
    void this.router.navigate(notice.kind === 'model_assigned' ? ['/apply'] : ['/corrections', notice.entity_id]);
  }

  private receive(list: NoticeList): void {
    this.items.set(list.items);
    this.unread.set(list.unread);
    const newest = list.items[0];
    if (newest && newest.id > this.newestSeen && !newest.is_read) {  // also right after signing in
      this.toast.set(newest);
      clearTimeout(this.toastTimer);
      this.toastTimer = setTimeout(() => this.toast.set(null), TOAST_MS);
    }
    this.newestSeen = newest?.id ?? 0;
  }
}
