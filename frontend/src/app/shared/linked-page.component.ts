import { ChangeDetectionStrategy, Component, input, output } from '@angular/core';

import { LinkedPage } from '../core/linked-page';
import { IconComponent } from './icon.component';

/** Tells which page belongs to the selection, and opens it. */
@Component({
  selector: 'app-linked-page',
  imports: [IconComponent],
  changeDetection: ChangeDetectionStrategy.OnPush,
  styles: `
    section { display: grid; gap: 8px; padding: 10px 12px; border: 1px solid var(--border); border-radius: var(--radius-sm); background: var(--surface-2); }
    section.unclear { border-color: var(--warn); background: var(--warn-soft); color: var(--warn-text); }
    p { margin: 0; font-size: var(--text-sm); }
    img { display: block; width: 100%; height: auto; border: 1px solid var(--border); background: var(--white); }
    .btn { justify-self: start; }`,
  template: `
    <section [class.unclear]="link().isUnclear" aria-label="Linked page">
      <strong>{{ link().title }}</strong>
      <p>{{ link().text }}</p>
      @if (picture(); as address) { <img [src]="address" [alt]="'Page ' + (link().page + 1)" /> }
      <button type="button" class="btn sm" (click)="opened.emit(link().page)"><app-icon name="open" [size]="16" /> Open page {{ link().page + 1 }}</button>
    </section>`,
})
export class LinkedPageComponent {
  readonly link = input.required<LinkedPage>();
  /** Address of a picture of the page; null when the page is shown elsewhere. */
  readonly picture = input<string | null>(null);
  readonly opened = output<number>();
}
