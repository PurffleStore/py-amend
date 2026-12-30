import { ChangeDetectionStrategy, Component, OnDestroy, computed, input, signal } from '@angular/core';

const SECOND_MS = 1000;

/** Time since a running task started, e.g. "2 min 05 s". */
@Component({ selector: 'app-elapsed', changeDetection: ChangeDetectionStrategy.OnPush, template: `{{ text() }}` })
export class ElapsedComponent implements OnDestroy {
  readonly since = input.required<number>();
  private readonly now = signal(Date.now());
  private readonly timer = setInterval(() => this.now.set(Date.now()), SECOND_MS);
  readonly text = computed(() => {
    const seconds = Math.max(0, Math.floor((this.now() - this.since()) / SECOND_MS));
    return seconds < 60 ? `${seconds} s` : `${Math.floor(seconds / 60)} min ${String(seconds % 60).padStart(2, '0')} s`;
  });

  ngOnDestroy(): void { clearInterval(this.timer); }
}
