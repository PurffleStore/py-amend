import { DOCUMENT } from '@angular/common';
import { Injectable, computed, effect, inject, signal } from '@angular/core';

import { readStored, store } from './storage';

const COMPANY_KEY = 'amend.company';
/** Shown until the server has said whose name it carries (APP_COMPANY_NAME). */
const DEFAULT_COMPANY = 'Pykara';
/** For another company, put its logo in `public` and add it here. */
const LOGOS: Record<string, string> = { pykara: 'pykara-logo.png', majema: 'majema-logo.png', majima: 'majema-logo.png' };

/** The company that offers the application: its name and logo. */
@Injectable({ providedIn: 'root' })
export class BrandStore {
  private readonly document = inject(DOCUMENT);
  /** Remembered, so that the next visit starts with the right name. */
  readonly company = signal(readStored(COMPANY_KEY, DEFAULT_COMPANY));
  /** Null for a company without a logo here: no logo is better than the one of another company. */
  readonly logo = computed(() => LOGOS[this.company().toLowerCase()] ?? null);

  constructor() {
    effect(() => {
      const logo = this.logo();
      const icon = this.document.querySelector<HTMLLinkElement>('link[rel="icon"]');
      if (logo && icon) icon.href = logo;
    });
  }

  show(company: string): void {
    this.company.set(company);
    store(COMPANY_KEY, company);
  }
}
