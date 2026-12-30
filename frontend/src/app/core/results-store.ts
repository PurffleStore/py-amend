import { Injectable, computed, inject, linkedSignal } from '@angular/core';

import { Size, Step } from './models';
import { SessionStore } from './session.store';
import { readStored, removeStored, store } from './storage';

const RESULTS_KEY = 'formera.results';
const MAX_RESULTS = 40;
const MAX_STEPS = 400;

/** A PDF processed in this browser, with what was changed in it. The PDF itself stays with the application. */
export interface StoredResult {
  id: string; name: string; created: string; notes: string[];
  /** Null, like the steps, for a PDF that was only edited by hand. */
  modelName: string | null;
  originalSizes: Size[];
  stepCount: number;
  steps: Step[] | null;
}

@Injectable({ providedIn: 'root' })
export class ResultsStore {
  private readonly session = inject(SessionStore);
  /** Each company has its own list, also when several use this browser; users have one for each model they work with. */
  private readonly key = computed(() => {
    const session = this.session.session();
    if (!session) return null;
    const company = `${RESULTS_KEY}.${session.organisation.id}`;
    return session.user.role !== 'user' ? company : `${company}.${session.user.id}.${session.model?.id}`;
  });
  readonly results = linkedSignal<StoredResult[]>(() => { const key = this.key(); return key ? this.read(key) : []; });

  find(id: string): StoredResult | null {
    return this.results().find((r) => r.id === id) ?? null;
  }

  add(result: Omit<StoredResult, 'stepCount' | 'created'>): void {
    const entry = { ...result, stepCount: result.steps?.length ?? 0, steps: result.steps?.slice(0, MAX_STEPS) ?? null, created: new Date().toISOString() };
    this.save([entry, ...this.results().filter((r) => r.id !== entry.id)].slice(0, MAX_RESULTS));
  }

  /** Takes the entry off the list; the PDF is not deleted. */
  forget(id: string): void {
    this.save(this.results().filter((r) => r.id !== id));
  }

  /** The list kept before there were accounts goes to the first company that signs in here. */
  private read(key: string): StoredResult[] {
    const earlier = readStored<StoredResult[] | null>(RESULTS_KEY, null);
    if (earlier && this.session.isAdmin() && !this.session.isDeveloper() && store(key, earlier)) {
      removeStored(RESULTS_KEY);
    }
    return readStored<StoredResult[]>(key, []);
  }

  private save(results: StoredResult[]): void {
    const key = this.key();
    this.results.set(results);
    if (key && !store(key, results)) {
      // Too much for the browser's storage: keep the list, and the details of the newest result only.
      store(key, results.map((r, i) => (i === 0 ? r : { ...r, steps: r.steps && [] })));
    }
  }
}
