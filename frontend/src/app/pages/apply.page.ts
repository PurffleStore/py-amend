import { DatePipe, PercentPipe } from '@angular/common';
import { ChangeDetectionStrategy, Component, computed, inject, input, signal, viewChild } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { Router, RouterLink } from '@angular/router';
import { Observable, concatMap, map, of } from 'rxjs';

import { ApiError, ApiService } from '../core/api.service';
import { ModelStore } from '../core/model-store';
import { ModelInfo, Question, Size, Unsure, Wishes } from '../core/models';
import { ResultsStore } from '../core/results-store';
import { ElapsedComponent } from '../shared/elapsed.component';
import { FileDropComponent } from '../shared/file-drop.component';
import { IconComponent } from '../shared/icon.component';
import { EmptyStateComponent } from '../shared/ui';
import { WorkspaceComponent } from '../shared/workspace.component';

const MAX_INSTRUCTIONS = 2000;
const INSTRUCTIONS_HINT = 'For example:\nEnlarge all the marked areas.\nEnlarge the images on pages 2 and 5.\nAdd text boxes next to the marked answer lines.';

/** An uploaded PDF; it is not uploaded again when only the instructions change. */
interface Uploaded { file: File; id: string; name: string; sizes: Size[] }
/** An uploaded PDF the model has been matched with, before anything is changed in it. */
interface Prepared { documentId: string; name: string; model: ModelInfo; originalSizes: Size[]; questions: Question[]; unsure: Unsure[] }

/** Without this the PDF would get only what the model learned, although something else was asked for. */
function nothingUsed(wishes: Wishes): { message: string } {
  return { message: ['The PDF was not processed, because none of your instructions or markings could be used.', ...wishes.ignored.map((i) => `“${i.text}” – ${i.why}`)].join(' ') };
}

@Component({
  selector: 'app-apply-page',
  imports: [DatePipe, PercentPipe, FormsModule, RouterLink, ElapsedComponent, EmptyStateComponent, FileDropComponent, IconComponent, WorkspaceComponent],
  changeDetection: ChangeDetectionStrategy.OnPush,
  styleUrl: './apply.page.scss',
  template: `
    @if (doc(); as id) {
      @if (result(); as r) { <app-workspace [documentId]="id" [originalSizes]="r.originalSizes" [steps]="r.steps" [remarks]="r.notes" (closed)="startOver()" /> }
      @else { <app-empty title="This result is not listed in this browser" text="Process the PDF again to see it here."><button class="btn primary" (click)="startOver()">Process a PDF</button></app-empty> }
    } @else {
      <header class="page-head"><div><h1>Process a PDF</h1><p class="muted">The model completes a new PDF the same way your samples were completed.</p></div></header>
      @if (error()) { <div class="alert danger" role="alert">{{ error() }}</div> }
      @if (store.error()) { <div class="alert danger" role="alert">{{ store.error() }} <button class="btn ghost sm" (click)="store.load()">Try again</button></div> }

      @if (!store.models().length && !store.loading() && !store.error()) {
        <app-empty title="No trained model yet" text="Train a model first, then come back here."><a class="btn primary" routerLink="/train">Go to Training</a></app-empty>
      } @else {
        <section class="launch with-models">
          <div class="launch-step">
            <h2>Model</h2>
            <div class="model-cards" role="radiogroup" aria-label="Model">
              @for (m of store.models(); track m.id) {
                <button class="model-card" role="radio" [attr.aria-checked]="store.selectedId() === m.id" [class.picked]="store.selectedId() === m.id" [disabled]="isBusy()" (click)="choose(m)">
                  <app-icon name="layers" />
                  <span class="min0"><strong class="ellipsis">{{ m.name }}</strong><small class="ellipsis" [title]="samplesOf(m)">{{ samplesOf(m) }}{{ m.pairs.length ? ' · ' : '' }}{{ m.created | date: 'd MMM y' }}</small></span>
                  @if (store.selectedId() === m.id) { <app-icon class="tick" name="check" [size]="18" /> }
                </button>
              }
            </div>
          </div>
          <div class="launch-step">
            <h2>PDF</h2>
            <app-file-drop class="big-drop" label="PDF to process" [file]="file()" (fileChange)="chooseFile($event)" [disabled]="isBusy()" />
            @if (wasProcessed()) { <p class="muted small known">You processed a PDF with this name before. The same PDF, model and instructions give the same result.</p> }
            <h2 class="wishes-title">What should be done? <span class="muted small">optional</span></h2>
            <label class="field">Instructions for this PDF<textarea rows="5" name="wishes" [maxLength]="maxInstructions" [placeholder]="instructionsHint" [disabled]="isBusy()" [ngModel]="instructions()" (ngModelChange)="writeInstructions($event)"></textarea></label>
            <app-file-drop class="reference" label="Reference PDF" hint="A copy with your client’s markings: drop it here or" [compact]="true" [file]="reference()" (fileChange)="chooseReference($event)" [disabled]="isBusy()" />
            <label class="check"><input type="checkbox" name="only" [disabled]="isBusy() || !hasWishes()" [ngModel]="isOnly() && hasWishes()" (ngModelChange)="chooseOnly($event)" /> Do only this, and leave out what the model learned</label>
            <button class="btn primary lg generate" [class.is-busy]="isBusy()" (click)="process()" [disabled]="!file() || !store.selected() || isBusy() || !!prepared()">{{ isBusy() ? 'Processing' : 'Process PDF' }}</button>
          </div>
        </section>
      }

      @if (startedAt(); as since) {
        <section class="forge" aria-live="polite">
          <div class="forge-sheet running" aria-hidden="true"><i></i><i></i><i></i><i></i><span></span></div>
          <div class="forge-text"><strong>{{ stage() }}</strong>
            <span class="muted small"><app-elapsed [since]="since" />. @if (store.detail()?.outdated) { This model is being updated first. It happens only once and can take a few minutes. } @else { Long PDFs can take a few minutes. }</span></div>
        </section>
      }

      @if (prepared(); as p) {
        <form class="card questions" (ngSubmit)="apply(p)">
          @if (p.questions.length) {
          <h2>Wording for this PDF</h2>
          <p class="muted">Your samples contain text that was written for one document. Type what this PDF should say. Anything left empty is not added.</p>
          @for (q of p.questions; track q.key; let i = $index) {
            <label class="field">{{ q.caption }}<textarea rows="2" [name]="'q' + i" [ngModel]="texts()[q.key] ?? ''" (ngModelChange)="write(q, $event)" [placeholder]="'In the sample: ' + q.example"></textarea></label>
          }
          }
          @if (p.unsure.length) {
            <h2>Should these be edited too?</h2>
            <p class="muted">The model is not sure about these places. Tick the ones it should edit; the others stay as they are.</p>
            <ul class="unsure">
              @for (u of p.unsure; track u.key; let i = $index) {
                <li><label><input type="checkbox" [name]="'u' + i" [ngModel]="accepted().has(u.key)" (ngModelChange)="accept(u, $event)" />
                  <span><strong>{{ u.element }}</strong><small class="muted">{{ u.what }} · page {{ u.page + 1 }} · {{ u.probability | percent }} sure</small></span></label></li>
              }
            </ul>
          }
          <button class="btn primary start" [class.is-busy]="isBusy()" [disabled]="isBusy()">Continue</button>
        </form>
      }
    }`,
  styles: `.known { margin: 6px 0 0; } .wishes-title { margin: 18px 0 8px; } .reference { display: block; margin: 10px 0; } .big-drop { flex: none; }
    .big-drop ::ng-deep .drop { min-height: 200px; }
    .questions { display: flex; flex-direction: column; gap: 14px; margin-top: 14px; } .questions h2, .questions p { margin: 0; }
    .unsure { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 10px; max-height: 360px; overflow: auto; }
    .unsure label { display: flex; gap: 10px; align-items: flex-start; cursor: pointer; } .unsure input { margin-top: 3px; } .unsure span { display: flex; flex-direction: column; min-width: 0; overflow-wrap: anywhere; }`,
})
export class ApplyPage {
  readonly store = inject(ModelStore);
  private readonly api = inject(ApiService);
  private readonly results = inject(ResultsStore);
  private readonly router = inject(Router);

  /** From the address: the processed PDF to show. */
  readonly doc = input<string>();
  readonly result = computed(() => { const id = this.doc(); return id ? this.results.find(id) : null; });
  readonly file = signal<File | null>(null);
  readonly error = signal<string | null>(null);
  readonly stage = signal('');
  readonly startedAt = signal<number | null>(null);
  readonly isBusy = computed(() => this.startedAt() !== null);
  readonly prepared = signal<Prepared | null>(null);
  /** What is wanted for this PDF: in words, as markings in a second PDF, or both. */
  readonly instructions = signal('');
  readonly reference = signal<File | null>(null);
  readonly isOnly = signal(false);
  readonly hasWishes = computed(() => !!this.instructions().trim() || !!this.reference());
  readonly wasProcessed = computed(() => { const file = this.file(); return !!file && this.results.results().some((r) => r.name === file.name && r.modelName !== null); });
  readonly maxInstructions = MAX_INSTRUCTIONS;
  readonly instructionsHint = INSTRUCTIONS_HINT;
  private uploaded: Uploaded | null = null;
  readonly texts = signal<Partial<Record<string, string>>>({});
  /** Uncertain places the user wants edited. */
  readonly accepted = signal<ReadonlySet<string>>(new Set());

  private readonly workspace = viewChild(WorkspaceComponent);

  /** Asked before another page opens. */
  hasOpenChanges(): boolean { return !!this.workspace()?.pendingCount(); }
  samplesOf(m: ModelInfo): string { return m.pairs.map((p) => p[0]).join(', '); }
  chooseFile(file: File | null): void { this.file.set(file); this.reset(); }
  chooseReference(file: File | null): void { this.reference.set(file); this.reset(); }
  writeInstructions(text: string): void { this.instructions.set(text); this.reset(); }
  chooseOnly(isOnly: boolean): void { this.isOnly.set(isOnly); this.reset(); }
  choose(m: ModelInfo): void { this.store.select(m.id); this.reset(); }
  write(q: Question, text: string): void { this.texts.update((t) => ({ ...t, [q.key]: text })); }
  accept(u: Unsure, wanted: boolean): void {
    this.accepted.update((keys) => { const next = new Set(keys); if (wanted) { next.add(u.key); } else { next.delete(u.key); } return next; });
  }
  startOver(): void { this.clear(); void this.router.navigate(['/apply']); }

  private clear(): void { this.file.set(null); this.reference.set(null); this.instructions.set(''); this.isOnly.set(false); this.uploaded = null; this.reset(); }
  private reset(): void { this.prepared.set(null); this.texts.set({}); this.accepted.set(new Set()); this.error.set(null); }

  process(): void {
    const file = this.file();
    const model = this.store.selected();
    if (!file || !model || this.isBusy()) {
      return;
    }
    this.reset();
    this.start(this.hasWishes() ? 'Reading your instructions and markings' : 'Reading the PDF');
    this.upload(file).pipe(concatMap((upload) => this.api.readWishes(upload.id, this.instructions().trim(), this.isOnly() && this.hasWishes(), this.reference())
      .pipe(map((wishes) => ({ upload, wishes }))))).subscribe({
      next: ({ upload, wishes }) => { if (wishes && !wishes.has_effect) { this.fail(nothingUsed(wishes)); } else { this.plan(upload, model); } },
      error: (e: ApiError) => this.fail(e),
    });
  }

  private upload(file: File): Observable<Uploaded> {
    if (this.uploaded?.file === file) return of(this.uploaded);
    return this.api.upload(file).pipe(concatMap((info) => this.api.document(info.id).pipe(map((document) => (this.uploaded = { file, id: info.id, name: info.name, sizes: document.sizes })))));
  }

  private plan(upload: Uploaded, model: ModelInfo): void {
    this.start('Looking at every page and planning the changes');
    this.api.plan(upload.id, model.id).subscribe({
      next: (plan) => {
        const p: Prepared = { documentId: upload.id, name: upload.name, model, originalSizes: upload.sizes, questions: plan.questions, unsure: plan.unsure ?? [] };
        this.startedAt.set(null);
        if (p.questions.length || p.unsure.length) { this.prepared.set(p); } else { this.apply(p); }
      },
      error: (e: ApiError) => this.fail(e),
    });
  }

  apply(p: Prepared): void {
    this.start('Making the changes and drawing the new pages');
    this.api.apply(p.documentId, p.model.id, this.texts(), [...this.accepted()]).subscribe({
      next: (done) => {
        this.startedAt.set(null);
        this.results.add({ id: p.documentId, name: p.name, modelName: p.model.name, originalSizes: p.originalSizes, steps: done.steps, notes: done.notes });
        if (this.store.detail()?.outdated) this.store.reload();
        this.clear();
        void this.router.navigate(['/apply'], { queryParams: { doc: p.documentId } });
      },
      error: (e: ApiError) => this.fail(e),
    });
  }

  private start(stage: string): void { this.stage.set(stage); this.startedAt.set(Date.now()); this.error.set(null); }
  private fail(e: { message: string }): void { this.startedAt.set(null); this.error.set(e.message); }
}
