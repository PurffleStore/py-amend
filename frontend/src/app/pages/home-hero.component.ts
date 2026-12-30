import { ChangeDetectionStrategy, Component, inject, signal } from '@angular/core';
import { RouterLink } from '@angular/router';

import { PRODUCT_NAME } from '../core/brand';
import { prefersReducedMotion } from '../core/motion';
import { SessionStore } from '../core/session.store';
import { IconComponent } from '../shared/icon.component';

/** A new page of the scene: where it lies, its picture, and its subtitles as [height on the page, width]. */
interface NewPage { x: number; y: number; tint: string; rows: [number, number][] }

/** The front-page hero: the headline and the two doors beside an animated scene of what the application does. */
@Component({
  selector: 'app-home-hero',
  imports: [RouterLink, IconComponent],
  changeDetection: ChangeDetectionStrategy.OnPush,
  templateUrl: './home-hero.component.html',
  styleUrl: './home-hero.component.scss',
})
export class HomeHeroComponent {
  protected readonly session = inject(SessionStore);
  protected readonly product = PRODUCT_NAME;
  /** Starts paused for people who asked their system for less motion; they see the finished picture. */
  readonly isPaused = signal(prefersReducedMotion());
  readonly hasPlayed = signal(!prefersReducedMotion());
  protected readonly rows = [104, 150, 196];
  /** Their subtitles lie at other places than in the example: the relation is learned, not the position. */
  protected readonly pages: NewPage[] = [
    { x: 462, y: 28, tint: 'hero-strong', rows: [[86, 44], [116, 34], [146, 50]] },
    { x: 544, y: 206, tint: 'hero-grey', rows: [[92, 36], [136, 50]] },
    { x: 454, y: 376, tint: 'hero-light', rows: [[82, 50], [110, 40], [140, 32]] },
  ];

  toggle(): void {
    this.isPaused.update((paused) => !paused);
    this.hasPlayed.set(true);
  }
}
