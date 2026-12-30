import { ChangeDetectionStrategy, Component, OnDestroy, computed, effect, input, signal, untracked } from '@angular/core';

import { ElapsedComponent } from './elapsed.component';

const TICK_MS = 250;
/** Within one step the ring keeps moving, ever slower, and never reaches the next step before the server does. */
const EASE_MS = 15_000;
const MOST_OF_A_STEP = 0.9;
export const RING_LENGTH = 339.3;        // 2 π × 54

/** Share of the training that is done, between 0 and 1. */
export function shareDone(done: number, total: number, inStepMs: number): number {
  const steps = Math.max(1, total);
  return Math.min(0.99, (done + MOST_OF_A_STEP * (1 - Math.exp(-inStepMs / EASE_MS))) / steps);
}

/** The progress drawn around the Train button, with the percentage and the time inside it. */
@Component({
  selector: 'app-training-ring',
  imports: [ElapsedComponent],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <span class="halo" aria-hidden="true"></span>
    <svg viewBox="0 0 120 120" aria-hidden="true"><circle cx="60" cy="60" r="54" class="track" /><circle cx="60" cy="60" r="54" class="bar" [style.stroke-dashoffset]="offset()" /></svg>
    <span class="orbit" aria-hidden="true"><i></i></span>
    <span class="core"><span class="star" aria-hidden="true">✦</span><strong>{{ percent() }}%</strong><small><app-elapsed [since]="since()" /></small></span>`,
  styles: `
    :host { position: absolute; inset: 0; display: grid; place-items: center; }
    svg { position: absolute; inset: -14px; width: calc(100% + 28px); height: calc(100% + 28px); transform: rotate(-90deg); }
    circle { fill: none; stroke-width: 7; }
    .track { stroke: var(--teal-200); }
    .bar { stroke: var(--primary); stroke-linecap: round; stroke-dasharray: 339.3; transition: stroke-dashoffset 500ms linear; }
    .halo { position: absolute; inset: -14px; border-radius: 50%; background: var(--teal-200); animation: breathe 1.8s ease-in-out infinite; }
    .orbit { position: absolute; inset: -24px; animation: turn 2.4s linear infinite; }
    .orbit i { position: absolute; left: 50%; top: 0; width: 9px; height: 9px; margin-left: -4.5px; border-radius: 50%; background: var(--accent); box-shadow: 0 0 10px 3px color-mix(in srgb, var(--accent) 60%, transparent); }
    .core { position: relative; display: flex; flex-direction: column; align-items: center; line-height: 1.1; color: var(--primary-contrast); }
    .star { font-size: var(--text-lg); animation: twinkle 1.8s ease-in-out infinite; }
    strong { font-family: var(--font-display); font-size: var(--text-3xl); font-variant-numeric: tabular-nums; }
    small { font-size: var(--text-xs); font-weight: 700; }
    @keyframes turn { to { transform: rotate(360deg); } }
    @keyframes breathe { 0%, 100% { opacity: 0.5; transform: scale(1); } 50% { opacity: 0; transform: scale(1.14); } }
    @keyframes twinkle { 0%, 100% { transform: scale(0.85) rotate(0deg); } 50% { transform: scale(1.25) rotate(90deg); } }
    @media (prefers-reduced-motion: reduce) { .halo, .orbit, .star { animation: none; } .orbit { display: none; } .bar { transition: none; } }`,
})
export class TrainingRingComponent implements OnDestroy {
  readonly since = input.required<number>();
  readonly done = input(0);
  readonly total = input(0);
  private readonly now = signal(Date.now());
  private readonly stepStart = signal(Date.now());
  private readonly timer = setInterval(() => this.now.set(Date.now()), TICK_MS);
  private readonly share = computed(() => (this.total() ? shareDone(this.done(), this.total(), Math.max(0, this.now() - this.stepStart())) : 0));
  readonly percent = computed(() => Math.floor(this.share() * 100));
  readonly offset = computed(() => RING_LENGTH * (1 - this.share()));

  constructor() {
    effect(() => { this.done(); this.total(); untracked(() => { this.now.set(Date.now()); this.stepStart.set(Date.now()); }); });
  }

  ngOnDestroy(): void { clearInterval(this.timer); }
}
