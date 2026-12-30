import { ChangeDetectionStrategy, Component, computed, effect, inject, input, signal, untracked } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { RouterLink } from '@angular/router';

import { ApiError, ApiService, SamplePair } from '../core/api.service';
import { ModelStore } from '../core/model-store';
import { scrollToSection } from '../core/motion';
import { Correction, ExamplePair, InstructionsRead, Rule } from '../core/models';
import { ChangesViewComponent } from '../shared/changes-view.component';
import { ModelPickerComponent } from '../shared/model-picker.component';
import { PairUploadComponent } from '../shared/pair-upload.component';
import { TrainingRingComponent } from '../shared/training-ring.component';
import { EmptyStateComponent } from '../shared/ui';

/** Ready-made instructions the user can add with one click (they stay editable text). */
const INSTRUCTION_IDEAS = [
  { label: 'Only marked areas', text: 'Enlarge only the areas I marked with the pen.' },
  { label: 'Space around zoom areas', text: 'Leave 10 pt of space around each enlarged area.' },
  { label: '‹ › arrows on zoom pages', text: 'Add previous and next arrows between the enlarged pages.' },
  { label: 'Learn from one sample', text: 'Learn all patterns from this one sample.' },
  { label: 'No text boxes', text: 'Do not add text boxes.' },
];
const MAX_INSTRUCTIONS = 2000;
const READ_AFTER_MS = 500;
const GAUGE_LENGTH = 138.2;
const FAN_PAGES = 4;
const SURE_SAMPLES = 3;
const STRENGTHS = [
  { label: 'No samples', hint: 'add an original and its finished PDF' },
  { label: 'Good start', hint: 'a second sample clears up what one leaves open' },
  { label: 'Stronger', hint: 'patterns seen twice are more reliable' },
  { label: 'Strong', hint: 'a variety of PDFs improves it further' },
];

@Component({
  selector: 'app-train-page',
  imports: [FormsModule, RouterLink, ChangesViewComponent, EmptyStateComponent, ModelPickerComponent, PairUploadComponent, TrainingRingComponent],
  changeDetection: ChangeDetectionStrategy.OnPush,
  styleUrl: './train.page.scss',
  template: `
    <header class="lab-hero">
      <div class="hero-copy"><h1>Training</h1><p>Add pages before and after your team finished them, then train your model.</p><app-model-picker /></div>
      <div class="hero-art" aria-hidden="true">
        <div class="sheet before"><i></i><i></i><i class="short"></i><b></b><i></i><i class="short"></i></div>
        <div class="beam"><span></span><span></span><span></span></div>
        <div class="sheet after"><i></i><i></i><i class="short"></i><b class="zoom"></b><i></i><em></em></div>
      </div>
    </header>
    @if (acceptedError()) { <div class="alert danger" role="alert">{{ acceptedError() }}</div> }
    @if (elsewhere().length) { <div class="alert warn">Also sent for training: @for (c of elsewhere(); track c.id; let last = $last) { <a [routerLink]="['/corrections', c.id]">{{ c.name }}</a> for “{{ c.model_name }}”{{ last ? '.' : ', ' }} }</div> }
    @if (store.error()) { <div class="alert danger" role="alert">{{ store.error() }} <button class="btn ghost sm" (click)="store.load()">Try again</button></div> }

    @if (store.selected() || store.draftName() !== null) {
      <nav class="rail" aria-label="Training journey">
        @for (s of stations(); track s.key; let i = $index; let last = $last) {
          <a class="station" [class.done]="s.done" [class.current]="i === currentStation()" [href]="'#' + s.key" (click)="jump($event, s.key)" [attr.aria-current]="i === currentStation() ? 'step' : null">
            <span class="node">{{ s.done ? '✓' : i + 1 }}</span><span class="station-label">{{ s.label }}</span></a>
          @if (!last) { <span class="track" [class.lit]="s.done" aria-hidden="true"></span> }
        }
      </nav>

      <section id="samples" class="panel">
        <div class="panel-head">
          <div><h2>Samples <span class="count">{{ sampleCount() }}</span></h2><p class="muted small">An original PDF and the same PDF finished by your team.</p></div>
          <div class="strength" [attr.data-level]="level()"><span class="bars" aria-hidden="true"><i></i><i></i><i></i></span>
            <span><strong>{{ strengths[level()].label }}</strong><span class="muted small"> · {{ strengths[level()].hint }}</span></span></div>
        </div>
        <div class="sample-grid">
          @if (store.detail(); as model) {
            @for (p of model.pairs; track $index; let i = $index) {
              <article class="sample">
                <div class="sample-visual">
                  <img class="thumb original" [src]="api.pairPageUrl(model.info.id, i, 'original', 0)" alt="" loading="lazy" />
                  <span class="morph" aria-hidden="true">➜</span>
                  <div class="fan">@for (n of fan(p); track n) { <img class="thumb" [style.--n]="n" [src]="api.pairPageUrl(model.info.id, i, 'processed', n)" alt="" loading="lazy" /> }</div>
                </div>
                <div class="sample-meta"><strong class="ellipsis" [title]="p.names[0]">{{ p.names[0] }}</strong><span class="muted small ellipsis" [title]="p.names[1]">{{ p.names[1] }}</span>
                  <span class="muted small">{{ p.pages[0] }} page(s) → {{ p.pages[1] }} page(s)</span></div>
                <div class="sample-actions"><button class="btn ghost sm" (click)="see(i)">See changes</button></div>
              </article>
            }
          } @else if (store.selected()) { <div class="skeleton tall"></div> }
          @for (p of pending(); track $index; let i = $index) {
            <article class="sample">
              <div class="sample-meta"><span class="badge warn start">Not trained yet</span><strong class="ellipsis" [title]="p.original.name">{{ p.original.name }}</strong><span class="muted small ellipsis" [title]="p.processed.name">{{ p.processed.name }}</span></div>
              <div class="sample-actions"><button class="btn ghost sm danger-text" (click)="drop(i)" [disabled]="isTraining()">Remove</button></div>
            </article>
          }
          @for (c of waiting(); track c.id) {
            <article class="sample">
              <div class="sample-meta"><span class="badge info start">Sent for training</span><strong class="ellipsis" [title]="c.name">{{ c.name }}</strong><span class="muted small">{{ c.edits ? 'Corrected by' : 'Sent without corrections by' }} {{ c.author }}</span>@if (c.note) { <span class="small">“{{ c.note }}”</span> }</div>
              <div class="sample-actions"><a class="btn ghost sm" [routerLink]="['/corrections', c.id]">See PDF</a><button class="btn sm" (click)="accept(c)" [disabled]="isTraining()">Accept</button><button class="btn ghost sm danger-text" (click)="turnDown(c)" [disabled]="isTraining()">Do not accept</button></div>
            </article>
          }
          @for (c of accepted(); track c.id) {
            <article class="sample">
              <div class="sample-meta"><span class="badge warn start">Not trained yet</span><strong class="ellipsis" [title]="c.name">{{ c.name }}</strong><span class="muted small">{{ c.edits ? 'Corrected by' : 'Sent without corrections by' }} {{ c.author }}</span></div>
              <div class="sample-actions"><a class="btn ghost sm" [routerLink]="['/corrections', c.id]">See PDF</a><button class="btn ghost sm danger-text" (click)="turnDown(c)" [disabled]="isTraining()">Remove</button></div>
            </article>
          }
          @if (!isUploadOpen()) {
            <button class="sample add" (click)="showUpload.set(true)" [disabled]="isTraining()"><span class="plus" aria-hidden="true">＋</span><strong>Add a sample</strong><span class="muted small">original + finished PDF</span></button>
          }
        </div>
        @if (isUploadOpen()) { <div class="upload-tray"><app-pair-upload (chosen)="add($event)" /></div> }
      </section>

      <section id="brief" class="panel brief">
        <div class="panel-head"><div><h2>Give instructions</h2><p class="muted small">Tell the model what to focus on. Optional, and used every time you train it.</p></div>
          @if (isBriefChanged()) { <span class="dirty-pill">Used at the next training</span> } @else if (instructions().trim()) { <span class="saved-pill">✓ In use</span> }</div>
        <div class="brief-body">
          <div class="notepad">
            <textarea rows="5" [maxlength]="maxInstructions" [ngModel]="instructions()" (ngModelChange)="instructions.set($event)" [disabled]="isTraining()" aria-label="Instructions for the model"
                      placeholder="e.g. Enlarge only the areas I marked with the pen. Leave some space around each area. Do not change colours."></textarea>
            <div class="idea-row" aria-label="Instruction ideas">
              @for (idea of ideas; track idea.label) { <button class="idea" (click)="addIdea(idea.text)" [disabled]="isTraining() || instructions().includes(idea.text)"><span aria-hidden="true">＋</span> {{ idea.label }}</button> }
            </div>
            <span class="muted small">{{ instructions().length }}/{{ maxInstructions }}</span>
          </div>
          <div class="understood" aria-live="polite">
            <h3>What the model will do</h3>
            @if (readError()) { <p class="small warning">{{ readError() }}</p> }
            @if (brief(); as b) {
              @if (b.understood.length) { <ul>@for (u of b.understood; track u) { <li>{{ u }}</li> }</ul> }
              @for (s of b.ignored; track $index) { <p class="small warning">Not understood, so it has no effect: “{{ s }}”</p> }
              @if (b.hint) { <p class="muted small">{{ b.hint }}</p> }
            } @else if (!readError()) { <p class="muted small">No instructions yet. The model applies what it learned from the samples.</p> }
          </div>
        </div>
      </section>

      <section id="train" class="panel train-panel">
        <div class="reactor-wrap">
          <button class="reactor" [class.running]="isTraining()" [class.finished]="store.trained()" (click)="train()" [disabled]="!canTrain()" [attr.aria-label]="isTraining() ? 'Training in progress' : isRepeat() ? 'Train again' : 'Train model'">
            @if (store.trainingSince(); as since) { <app-training-ring [since]="since" [done]="store.progress()?.done ?? 0" [total]="store.progress()?.total ?? 0" /> }
            @else { <span class="reactor-core"><strong aria-hidden="true">✦</strong><small>{{ isRepeat() ? 'Train again' : 'Train' }}</small></span> }
          </button>
        </div>
        <div class="train-status" aria-live="polite">
          @if (isTraining()) { <h2>{{ store.progress()?.step || 'Preparing the samples' }}</h2><p class="muted">Short PDFs take seconds; long ones can take several minutes. You can use the other pages in the meantime, but keep this browser tab open.</p> }
          @else if (pending().length || accepted().length) { <h2>Ready to train</h2><p class="muted">Training compares every sample, finds the changes and saves the patterns behind them as a model.</p> }
          @else if (store.detail() && isBriefChanged()) { <h2>Ready to train again</h2><p class="muted">The model learns again from the same samples, now with your instructions. Switches you changed below are reset.</p> }
          @else if (store.detail()) { <h2>Trained</h2><p class="muted">Press “Train again” to learn from the same samples once more; switches you changed below are reset. To teach the model more, add another sample.</p> }
          @else { <h2>Add a sample first</h2><p class="muted">The model learns from an original PDF and the same PDF finished by hand.</p> }
          @if (store.trainingError()) { <div class="alert danger" role="alert">{{ store.trainingError() }}</div> }
          @if (store.trained()) { <div class="alert ok">The model is saved. <a routerLink="/apply">Try it on a PDF</a>.</div> }
          @if (store.detail()?.outdated) { <div class="alert warn">This model was learned by an earlier version of the application. Press “Train again” to update it now. Otherwise it is updated the first time you process a PDF with it; switches you changed are reset then.</div> }
        </div>
      </section>

      @if (store.detail(); as model) {
        <section id="changes" class="panel">
          <div class="panel-head"><div><h2>Changes found</h2><p class="muted small">Everything that differs between the original and the finished PDF.</p></div>
            @if (model.pairs.length > 1) {
              <label class="field inline">Sample<select [ngModel]="shownPair()" (ngModelChange)="shownPair.set(+$event)">@for (p of model.pairs; track $index; let i = $index) { <option [value]="i">{{ p.names[0] }}</option> }</select></label>
            }</div>
          @if (model.pairs[shownPair()]) { <app-changes-view [model]="model" [pair]="shownPair()" /> }
        </section>

        <section id="learned" class="panel">
          <div class="panel-head"><div><h2>What it learned</h2><p class="muted small">Switch off what should not be applied to new PDFs.</p></div>
            <span class="muted small">{{ enabledCount() }} of {{ model.rules.length }} pattern(s) applied automatically</span></div>
          <div class="task-grid">
            @for (r of model.rules; track r.id) {
              <article class="task-tile" [class.off]="!r.enabled">
                <svg class="gauge" viewBox="0 0 52 52" aria-hidden="true"><circle cx="26" cy="26" r="22" class="gauge-bg" /><circle cx="26" cy="26" r="22" class="gauge-fill" [style.stroke-dashoffset]="gaugeLength * (1 - r.confidence)" /></svg>
                <div class="task-text">
                  <strong>{{ r.where }}</strong><span class="small what">{{ r.what }}</span>
                  <span class="muted small">Seen {{ r.seen }}× in {{ r.documents }} sample{{ r.documents === 1 ? '' : 's' }}</span>
                  @if (r.note) { <span class="muted small">{{ r.note }}</span> }
                  @if (r.warning) { <span class="small warning">{{ r.warning }}</span> }
                  @if (r.alternatives?.length) {
                    <details><summary class="small">Could also mean</summary>
                      @for (a of r.alternatives; track $index) { <button class="btn ghost sm alternative" (click)="store.changeRule(r.id, { alternative: $index })" [title]="'Use this reading instead'">{{ a.what }}</button> }</details>
                  }
                  <label class="check small"><input type="checkbox" [checked]="r.enabled" (change)="toggle(r)" /> Apply to new PDFs</label>
                </div>
                <span class="gauge-label" [attr.aria-label]="'Confidence ' + percent(r) + '%'">{{ percent(r) }}%</span>
              </article>
            } @empty { <app-empty title="No reusable pattern found" text="The changes found above could not be turned into a pattern." /> }
          </div>
        </section>
      }
    } @else if (!store.loading() && !store.error()) { <app-empty title="Create your first model" text="Click “+ New model” above and give it a name, for example “Workbook chapters”." /> }`,
  styles: `.what::first-letter { text-transform: uppercase; } .what { display: block; } .warning { color: var(--warn-text); } .alternative { white-space: normal; text-align: left; } .task-text .check { margin-top: 6px; }`,
})
export class TrainPage {
  readonly store = inject(ModelStore);
  readonly api = inject(ApiService);
  readonly strengths = STRENGTHS;
  readonly gaugeLength = GAUGE_LENGTH;
  /** From the address: the model to open, for example after accepting a correction. */
  readonly model = input<string>();
  readonly pending = signal<SamplePair[]>([]);
  private readonly sent = signal<Correction[]>([]);
  private readonly forThisModel = computed(() => this.sent().filter((c) => c.model_id === this.store.selectedId()));
  /** Corrected PDFs accepted for this model; the next training uses them. */
  readonly accepted = computed(() => this.forThisModel().filter((c) => c.status === 'approved'));
  /** Corrected PDFs of users that wait for a decision: for this model, and for others. */
  readonly waiting = computed(() => this.forThisModel().filter((c) => c.status === 'submitted'));
  readonly elsewhere = computed(() => this.sent().filter((c) => c.status === 'submitted' && c.model_id !== this.store.selectedId()));
  readonly acceptedError = signal<string | null>(null);
  readonly showUpload = signal(false);
  readonly shownPair = signal(0);
  readonly isTraining = computed(() => this.store.trainingSince() !== null);
  readonly sampleCount = computed(() => (this.store.detail()?.pairs.length ?? 0) + this.pending().length + this.accepted().length);
  readonly level = computed(() => Math.min(SURE_SAMPLES, this.sampleCount()));
  readonly isUploadOpen = computed(() => !this.isTraining() && (this.showUpload() || (this.store.draftName() !== null && !this.pending().length)));
  readonly enabledCount = computed(() => this.store.detail()?.rules.filter((r) => r.enabled).length ?? 0);
  readonly stations = computed(() => {
    const isTrained = !!this.store.detail() && !this.pending().length && !this.accepted().length;
    const steps = [{ key: 'samples', label: 'Samples', done: this.sampleCount() > 0 }, { key: 'brief', label: 'Instructions', done: !!this.instructions().trim() && !this.isBriefChanged() },
      { key: 'train', label: 'Train', done: isTrained }];
    return this.store.detail() ? [...steps, { key: 'changes', label: 'Changes found', done: isTrained }, { key: 'learned', label: 'What it learned', done: isTrained }] : steps;
  });
  readonly currentStation = computed(() => this.stations().findIndex((s) => !s.done && s.key !== 'brief'));  // instructions are optional

  readonly ideas = INSTRUCTION_IDEAS;
  readonly maxInstructions = MAX_INSTRUCTIONS;
  readonly instructions = signal('');
  readonly savedInstructions = computed(() => this.store.detail()?.info.instructions ?? '');
  readonly brief = signal<InstructionsRead | null>(null);
  readonly readError = signal<string | null>(null);
  readonly isBriefChanged = computed(() => this.instructions().trim() !== this.savedInstructions().trim());
  readonly canTrain = computed(() => !this.isTraining() && (this.pending().length > 0 || this.accepted().length > 0 || !!this.store.detail()));
  /** Nothing new to learn from: the same samples and instructions once more. */
  readonly isRepeat = computed(() => !!this.store.detail() && !this.pending().length && !this.accepted().length && !this.isBriefChanged());

  constructor() {
    effect(() => {
      const wanted = this.model();
      if (wanted && this.store.models().some((m) => m.id === wanted)) untracked(() => this.store.select(wanted));
    });
    effect(() => { this.store.selectedId(); untracked(() => this.loadSent()); });
    effect(() => { const saved = this.savedInstructions(); untracked(() => this.instructions.set(saved)); });
    effect((onCleanup) => {
      const text = this.instructions().trim();
      this.readError.set(null);
      if (!text) { this.brief.set(null); return; }
      let reading: { unsubscribe(): void } | undefined;
      const timer = setTimeout(() => {
        reading = this.api.readInstructions(text).subscribe({ next: (b) => this.brief.set(b), error: (e: ApiError) => { this.brief.set(null); this.readError.set(e.message); } });
      }, READ_AFTER_MS);
      onCleanup(() => { clearTimeout(timer); reading?.unsubscribe(); });
    });
    // Files picked for one model must never be used for another one chosen afterwards.
    let last: string | null | undefined;
    effect(() => {
      const chosen = this.store.selectedId() ?? this.store.draftName();
      untracked(() => {
        if (last !== undefined && last !== chosen) { this.pending.set([]); this.showUpload.set(false); this.shownPair.set(0); this.instructions.set(this.savedInstructions()); }
        last = chosen;
      });
    });
  }

  fan(p: ExamplePair): number[] { return Array.from({ length: Math.min(FAN_PAGES, p.pages[1]) }, (_, i) => i); }
  percent(r: Rule): number { return Math.round(r.confidence * 100); }
  add(pairs: SamplePair[]): void { this.pending.update((list) => [...list, ...pairs]); this.showUpload.set(false); }
  drop(index: number): void { this.pending.update((list) => list.filter((_, i) => i !== index)); }
  addIdea(text: string): void { this.instructions.update((now) => (now.trim() ? `${now.trim()} ${text}` : text)); }
  train(): void { this.store.train(this.pending(), this.instructions().trim(), () => { this.pending.set([]); this.loadSent(); }); }
  accept(c: Correction): void {
    this.api.reviewCorrection(c.id, 'approve', '').subscribe({ next: () => this.loadSent(), error: (e: ApiError) => this.acceptedError.set(e.message) });
  }
  turnDown(c: Correction): void {
    if (!window.confirm(`Do not train with “${c.name}”? ${c.author} is told that it was not accepted.`)) return;
    this.api.reviewCorrection(c.id, 'reject', '').subscribe({ next: () => this.loadSent(), error: (e: ApiError) => this.acceptedError.set(e.message) });
  }
  toggle(r: Rule): void { this.store.changeRule(r.id, { enabled: !r.enabled }); }
  see(pair: number): void { this.shownPair.set(pair); this.scroll('changes'); }
  jump(event: Event, key: string): void { event.preventDefault(); this.scroll(key); }
  private loadSent(): void {
    this.acceptedError.set(null);
    this.api.corrections().subscribe({
      next: (all) => this.sent.set(all),
      error: (e: ApiError) => this.acceptedError.set(e.message),
    });
  }
  private scroll(key: string): void { scrollToSection(key); }
}
