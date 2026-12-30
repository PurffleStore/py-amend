import { ChangeDetectionStrategy, Component, inject } from '@angular/core';

import { PRODUCT_NAME } from '../core/brand';
import { BrandStore } from '../core/brand.store';

/** The mark of the company with the product name. The mark always stands on white, in its own proportions. */
@Component({
  selector: 'app-brand',
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    @if (brand.logo(); as logo) { <img class="mark" [src]="logo" [alt]="brand.company()" /> }
    <span class="names"><span class="product">{{ product }}</span><span class="company">By {{ brand.company() }}</span></span>`,
  styles: `
    :host { --mark: 44px; display: inline-flex; align-items: center; gap: var(--space-3); }
    :host(.large) { --mark: 84px; gap: 20px; }
    .mark { width: var(--mark); height: var(--mark); object-fit: contain; border-radius: 50%; background: var(--white);
            box-shadow: 0 0 0 3px var(--white); flex: none; }
    .names { display: flex; flex-direction: column; line-height: 1.05; }
    .product { font-family: var(--font-display); font-weight: 700; font-size: calc(var(--mark) * 0.54); letter-spacing: -0.03em; }
    .company { font-size: max(12px, calc(var(--mark) * 0.2)); font-weight: 500; opacity: 0.8; margin-top: 3px; }`,
})
export class BrandComponent {
  readonly product = PRODUCT_NAME;
  readonly brand = inject(BrandStore);
}
