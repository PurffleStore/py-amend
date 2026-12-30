import { ChangeDetectionStrategy, Component, computed, effect, inject, input, linkedSignal, signal, untracked } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { RouterLink } from '@angular/router';

import { ApiError, ApiService } from '../core/api.service';
import { Change, Correction, CorrectionDetail, CorrectionStatus } from '../core/models';
import { SessionStore } from '../core/session.store';
import { IconComponent } from '../shared/icon.component';
import { Highlight, PageViewerComponent } from '../shared/page-viewer.component';
import { ValueComponent } from '../shared/ui';

const STATUS_TEXT: Record<CorrectionStatus, string> = { submitted: 'Waiting for review', approved: 'Accepted, not trained yet', trained: 'Used in training', rejected: 'Not accepted' };
const STATUS_TONE: Record<CorrectionStatus, string> = { submitted: 'info', approved: 'warn', trained: 'ok', rejected: 'danger' };

/** One corrected PDF that was sent for training, and for administrators the decision about it. The Training page lists them. */
@Component({
  selector: 'app-corrections-page',
  imports: [FormsModule, RouterLink, IconComponent, PageViewerComponent, ValueComponent],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    @if (error()) { <div class="alert danger" role="alert">{{ error() }}</div> }
    @if (item(); as c) {
      <header class="page-head review-head">
        <div class="min0">@if (session.isAdmin()) { <a class="back" routerLink="/train" [queryParams]="{ model: c.model_id }">Training</a> } @else { <a class="back" routerLink="/apply">Process PDF</a> }<h1 class="ellipsis" [title]="c.name">{{ c.name }}</h1><p class="muted">{{ c.author }}, model {{ c.model_name }}</p></div>
        <span [class]="'badge ' + tone[c.status]">{{ text[c.status] }}</span>
      </header>
      <div class="review-layout">
        <div class="min0">
          <div class="segmented" role="group" aria-label="Compare the corrected PDF with">
            <button [class.active]="compareWith() === 'generated'" (click)="compareWith.set('generated')">Result before correction</button>
            <button [class.active]="compareWith() === 'original'" (click)="compareWith.set('original')">Original</button>
          </div>
          <div class="grid two">
            <app-page-viewer [title]="compareWith() === 'original' ? 'Original' : 'Before correction'" [sizes]="c.sizes[compareWith()]" [picture]="before()" [page]="beforePage()" (pageChange)="page.set($event)" [highlights]="beforeBoxes()" />
            <app-page-viewer title="Corrected" [sizes]="c.sizes.corrected" [picture]="corrected()" [(page)]="page" [highlights]="afterBoxes()" />
          </div>
        </div>
        <aside class="side">
          @if (c.note) { <blockquote>{{ c.note }}</blockquote> }
          @if (session.isAdmin() && c.status === 'submitted') {
            <div class="decision">
              <label class="field">Note to {{ c.author }} (optional)<textarea rows="2" [ngModel]="note()" (ngModelChange)="note.set($event)" maxlength="1000"></textarea></label>
              <button class="btn primary block" [disabled]="busy()" (click)="review(c, 'approve')"><app-icon name="check" [size]="18" /> Accept for training</button>
              <button class="btn block" [disabled]="busy()" (click)="review(c, 'reject')">Do not accept</button>
              <p class="muted small">Accepting adds this PDF to the samples of “{{ c.model_name }}”. The model changes only when you train it.</p>
            </div>
          }
          @if (session.isAdmin() && c.status === 'approved') { <div class="alert ok">Ready for training. <a routerLink="/train" [queryParams]="{ model: c.model_id }">Open Training</a> and train the model.</div> }
          @if (c.review_note) { <p><strong>{{ c.reviewer }}:</strong> {{ c.review_note }}</p> }
          <h2>What was corrected</h2>
          @if (changes(); as list) {
            <ul class="change-list">
              @for (change of list; track change.id) {
                <li><button [class.current]="change === shown()" (click)="show(change)"><span class="min0"><strong>{{ change.title }}</strong><br /><span class="small">{{ change.what }}</span>
                  @if (change.before || change.after) { <br /><span class="muted small"><app-value [value]="change.before" [isColor]="change.is_color" /> → <app-value [value]="change.after" [isColor]="change.is_color" /></span> }</span>
                  <small class="muted">page {{ (change.processed_page ?? change.page ?? 0) + 1 }}</small></button></li>
              } @empty { <li class="muted">{{ c.edits ? 'No difference was found. Compare the pages.' : 'Nothing: sent as the model made it. Compare it with the original.' }}</li> }
            </ul>
          } @else if (changesError()) { <p class="muted small">The list could not be made: {{ changesError() }} Compare the pages instead.</p> }
          @else { <p class="muted small" role="status">Comparing the two PDFs. Long PDFs can take a minute the first time.</p> }
        </aside>
      </div>
    } @else if (!error()) { <div class="skeleton tall"></div> }`,
  styles: `
    .two { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: var(--space-2); margin-top: 10px; }
    .change-list { max-height: 420px; overflow: auto; }
    .change-list .current { background: var(--primary-soft); box-shadow: inset 3px 0 0 var(--primary); padding-left: 12px; }
    @media (max-width: 720px) { .two { grid-template-columns: minmax(0, 1fr); } }`,
})
export class CorrectionsPage {
  readonly session = inject(SessionStore);
  private readonly api = inject(ApiService);
  /** From the address. */
  readonly id = input.required<string>();
  readonly text = STATUS_TEXT;
  readonly tone = STATUS_TONE;
  readonly item = signal<CorrectionDetail | null>(null);
  readonly changes = signal<Change[] | null>(null);
  readonly changesError = signal<string | null>(null);
  readonly shown = signal<Change | null>(null);
  readonly busy = signal(false);
  readonly error = signal<string | null>(null);
  readonly note = signal('');
  readonly compareWith = signal<'original' | 'generated'>('generated');
  readonly page = signal(0);
  /** A corrected PDF can have more pages than the one beside it. */
  readonly beforePage = linkedSignal(() => Math.min(this.page(), (this.item()?.sizes[this.compareWith()].length ?? 1) - 1));
  readonly before = computed(() => this.pictures(this.compareWith()));
  readonly corrected = computed(() => this.pictures('corrected'));
  readonly beforeBoxes = computed(() => (this.compareWith() === 'generated' ? this.boxes((c) => [c.page, c.before_box]) : []));
  readonly afterBoxes = computed(() => this.boxes((c) => [c.processed_page, c.after_box]));

  constructor() {
    effect(() => {
      const id = this.id();
      untracked(() => this.loadOne(id));
    });
  }

  private pictures(side: 'original' | 'generated' | 'corrected'): (page: number) => string {
    const id = this.item()?.id ?? '';
    return (page) => this.api.correctionPageUrl(id, side, page);
  }

  private boxes(place: (c: Change) => [number | null, Change['before_box']]): Highlight[] {
    const change = this.shown();
    const [page, box] = change ? place(change) : [null, null];
    return change && page !== null && box ? [{ page, box, tone: 'change', label: change.title }] : [];
  }

  private loadOne(id: string): void {
    this.item.set(null);
    this.changes.set(null);
    this.changesError.set(null);
    this.shown.set(null);
    this.error.set(null);
    this.note.set('');
    this.page.set(0);
    this.api.correction(id).subscribe({
      next: (c) => {
        if (this.id() !== id) return;
        this.item.set(c);
        this.compareWith.set(c.edits ? 'generated' : 'original');
        this.api.correctionChanges(id).subscribe({
          next: (changes) => { if (this.id() === id) { this.changes.set(changes); if (changes[0]) this.show(changes[0]); } },
          error: (e: ApiError) => { if (this.id() === id) this.changesError.set(e.message); },
        });
      },
      error: (e: ApiError) => { if (this.id() === id) this.error.set(e.message); },
    });
  }

  show(change: Change): void {
    this.shown.set(change);
    this.page.set(change.processed_page ?? change.page ?? 0);
  }

  review(c: Correction, decision: 'approve' | 'reject'): void {
    this.busy.set(true);
    this.error.set(null);
    this.api.reviewCorrection(c.id, decision, this.note()).subscribe({
      next: (reviewed) => { this.busy.set(false); this.item.set(reviewed); },
      error: (e: ApiError) => { this.busy.set(false); this.error.set(e.message); },
    });
  }
}
