import { Injectable, computed, inject, signal } from '@angular/core';

import { EMPTY, catchError, exhaustMap, timer } from 'rxjs';

import { ApiError, ApiService, SamplePair } from './api.service';
import { ModelDetail, ModelInfo, TrainingProgress } from './models';
import { SessionStore } from './session.store';
import { readStored, store } from './storage';

const SELECTED_KEY = 'formera.model';
const PROGRESS_MS = 1000;

/** The models, the chosen one with everything it learned, and the training that is running. */
@Injectable({ providedIn: 'root' })
export class ModelStore {
  private readonly api = inject(ApiService);
  private readonly session = inject(SessionStore);

  readonly models = signal<ModelInfo[]>([]);
  readonly selectedId = signal<string | null>(readStored<string | null>(SELECTED_KEY, null));
  readonly selected = computed(() => this.models().find((m) => m.id === this.selectedId()) ?? null);
  readonly detail = signal<ModelDetail | null>(null);
  readonly loading = signal(false);
  readonly error = signal<string | null>(null);

  /** Name of a model that exists only here until its first training. */
  readonly draftName = signal<string | null>(null);
  /** When the running training started; null when none runs. Kept here, so it survives a change of page. */
  readonly trainingSince = signal<number | null>(null);
  /** How far it is; null until the server has started with it. */
  readonly progress = signal<TrainingProgress | null>(null);
  readonly trainingError = signal<string | null>(null);
  readonly trained = signal(false);

  load(): void {
    this.loading.set(true);
    this.error.set(null);
    this.api.models().subscribe({
      next: (models) => {
        this.models.set(models);
        this.loading.set(false);
        if (this.draftName() === null) {
          this.select(models.some((m) => m.id === this.selectedId()) ? this.selectedId() : (models[0]?.id ?? null));
        }
      },
      error: (e: ApiError) => { this.error.set(e.message); this.loading.set(false); },
    });
  }

  select(id: string | null): void {
    this.draftName.set(null);
    this.selectedId.set(id);
    store(SELECTED_KEY, id);
    if (this.detail()?.info.id === id) {
      return;
    }
    this.detail.set(null);
    this.trained.set(false);
    this.trainingError.set(null);
    if (id && this.session.isAdmin()) {  // what a model learned is not shown to users
      this.api.model(id).subscribe({
        next: (detail) => { if (this.selectedId() === id) this.detail.set(detail); },
        error: (e: ApiError) => { if (this.selectedId() === id) this.error.set(e.message); },
      });
    }
  }

  /** Reads the chosen model again, after the backend changed it. */
  reload(): void {
    this.detail.set(null);
    this.select(this.selectedId());
  }

  startDraft(name: string): void {
    this.select(null);
    this.draftName.set(name);
  }

  /** Uploads new samples, if any, and learns from them together with those the model already has. */
  train(pairs: SamplePair[], instructions: string, done: () => void): void {
    const id = this.selectedId();
    const name = this.draftName();
    if (this.trainingSince() !== null || (!id && !name) || (!id && !pairs.length)) {
      return;
    }
    this.trainingSince.set(Date.now());
    this.trainingError.set(null);
    this.trained.set(false);
    const request = !id ? this.api.createModel(name!, pairs, instructions) : pairs.length ? this.api.addPairs(id, pairs, instructions) : this.api.trainAgain(id, instructions);
    this.progress.set(null);
    // Only for display: when it cannot be read, the training goes on all the same.
    const watching = timer(PROGRESS_MS / 2, PROGRESS_MS).pipe(exhaustMap(() => this.api.trainingProgress().pipe(catchError(() => EMPTY))))
      .subscribe((now) => { if (now.total && (!id || now.model === id)) this.progress.set(now); });
    request.subscribe({
      next: (detail) => {
        watching.unsubscribe();
        this.trainingSince.set(null);
        this.models.update((list) => [detail.info, ...list.filter((m) => m.id !== detail.info.id)]);
        // Another model may have been opened meanwhile; then the finished one is only listed.
        if (this.selectedId() === id && this.draftName() === name) {
          this.draftName.set(null);
          this.selectedId.set(detail.info.id);
          store(SELECTED_KEY, detail.info.id);
          this.detail.set(detail);
          this.trained.set(true);
        }
        done();
      },
      error: (e: ApiError) => { watching.unsubscribe(); this.trainingSince.set(null); this.trainingError.set(e.message); },
    });
  }

  changeRule(ruleId: string, change: { enabled?: boolean; alternative?: number }): void {
    const id = this.selectedId();
    if (!id) {
      return;
    }
    this.error.set(null);
    this.api.changeRule(id, ruleId, change).subscribe({
      next: (detail) => { if (this.selectedId() === id) this.detail.set(detail); },
      error: (e: ApiError) => this.error.set(e.message),
    });
  }

  remove(id: string): void {
    this.error.set(null);
    this.api.deleteModel(id).subscribe({
      next: () => { this.select(null); this.load(); },
      error: (e: ApiError) => this.error.set(e.message),
    });
  }
}
