import { ChangeDetectionStrategy, Component, computed, inject, input, linkedSignal, signal } from '@angular/core';

import { ApiService } from '../core/api.service';
import { ChangeFilter, ChangeGroup, FILTER_LABELS, OUTCOME_LABELS, Outcome, groupChanges, sortChanges } from '../core/changes';
import { ModelDetail } from '../core/models';
import { Highlight, PageViewerComponent } from './page-viewer.component';
import { ValueComponent } from './ui';

const TONES: Record<Outcome, string> = { learned: 'ok', off: 'info', not_learned: 'warn', consequence: '' };

/** Every difference found in one sample, with both pages beside it. */
@Component({
  selector: 'app-changes-view',
  imports: [PageViewerComponent, ValueComponent],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    @let p = example();
    <div class="stats small-stats">
      <div class="stat"><span class="value">{{ sorted().main.length }}</span><span>changes found</span></div>
      <div class="stat ok"><span class="value">{{ sorted().learned.length }}</span><span>learned</span></div>
      <div class="stat warn"><span class="value">{{ sorted().not_learned.length }}</span><span>not learned</span></div>
      <div class="stat"><span class="value">{{ p.proof.reproduced }} / {{ p.proof.total }}</span><span>reproduced on this sample</span></div>
    </div>
    @if (p.held_out; as h) { <p class="muted small">Tested without this sample: a model learned from the other samples reproduced {{ h.reproduced }} of {{ h.total }} of its changes.</p> }
    @for (n of p.notes; track $index) { <div class="alert warn">{{ n }}</div> }
    <div class="row gap wrap filters">
      @for (f of filters(); track f) { <button class="chip" [class.active]="filter() === f" [attr.aria-pressed]="filter() === f" (click)="filter.set(f)">{{ labels[f] }} ({{ sorted()[f].length }})</button> }
    </div>
    <div class="split">
      <ul class="change-list">
        @for (g of groups(); track g.first.id) {
          <li><button [class.current]="g.first.id === current()?.first?.id" (click)="show(g)">
            <span class="min0"><strong>{{ g.title }}</strong><br /><span class="small">{{ g.caption }}</span><br />
              @if (!g.isObject && (g.first.before || g.first.after)) { <span class="muted small"><app-value [value]="g.first.before" [isColor]="g.first.is_color" /> → <app-value [value]="g.first.after" [isColor]="g.first.is_color" /></span> }
              @if (g.first.reason) { <span class="muted small reason">{{ g.first.reason }}</span> }</span>
            <small><span [class]="'badge ' + tones[g.outcome]">{{ outcomes[g.outcome] }}</span><br />page {{ (g.first.page ?? g.first.processed_page ?? 0) + 1 }}</small></button></li>
        } @empty { <li class="muted">No changes of this kind.</li> }
      </ul>
      <div class="pages">
        <app-page-viewer title="Original" [sizes]="p.sizes[0]" [picture]="original()" [(page)]="before" [highlights]="beforeBoxes()" />
        <app-page-viewer title="Finished by your team" [sizes]="p.sizes[1]" [picture]="processed()" [(page)]="after" [highlights]="afterBoxes()" />
      </div>
    </div>`,
  styles: `
    .split { display: grid; grid-template-columns: minmax(260px, 340px) minmax(0, 1fr); gap: 14px; align-items: start; }
    .change-list { max-height: 760px; overflow: auto; }
    .change-list small { text-align: right; }
    .change-list .current { background: var(--primary-soft); box-shadow: inset 3px 0 0 var(--primary); padding-left: 12px; }
    .reason { display: block; }
    .filters { margin-bottom: var(--space-3); }
    .filters .chip { text-transform: none; }
    .pages { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: var(--space-2); }
    .stat { background: var(--surface); }
    @media (max-width: 1080px) { .split { grid-template-columns: minmax(0, 1fr); } .change-list { max-height: 320px; } }
    @media (max-width: 720px) { .pages { grid-template-columns: minmax(0, 1fr); } }`,
})
export class ChangesViewComponent {
  private readonly api = inject(ApiService);
  readonly model = input.required<ModelDetail>();
  readonly pair = input.required<number>();
  readonly labels = FILTER_LABELS;
  readonly outcomes = OUTCOME_LABELS;
  readonly tones = TONES;

  readonly example = computed(() => this.model().pairs[this.pair()]);
  readonly sorted = computed(() => sortChanges(this.model(), this.pair()));
  readonly filters = computed(() => (Object.keys(FILTER_LABELS) as ChangeFilter[]).filter((f) => f === 'main' || this.sorted()[f].length));
  readonly filter = signal<ChangeFilter>('main');
  readonly groups = computed(() => groupChanges(this.sorted()[this.filter()], this.sorted().off));
  readonly current = linkedSignal<ChangeGroup | null>(() => this.groups()[0] ?? null);
  readonly before = linkedSignal(() => this.current()?.first.page ?? 0);
  readonly after = linkedSignal(() => this.current()?.first.processed_page ?? 0);
  readonly original = computed(() => this.pictures('original'));
  readonly processed = computed(() => this.pictures('processed'));
  readonly beforeBoxes = computed<Highlight[]>(() => (this.current()?.changes ?? []).flatMap((c) => (c.before_box && c.page !== null ? [{ page: c.page, box: c.before_box, tone: 'change' as const, label: c.title }] : [])));
  readonly afterBoxes = computed<Highlight[]>(() => (this.current()?.changes ?? []).flatMap((c) => (c.after_box && c.processed_page !== null ? [{ page: c.processed_page, box: c.after_box, tone: 'change' as const, label: c.title }] : [])));

  show(g: ChangeGroup): void { this.current.set(g); }

  private pictures(side: 'original' | 'processed'): (page: number) => string {
    const id = this.model().info.id;
    const pair = this.pair();
    return (page) => this.api.pairPageUrl(id, pair, side, page);
  }
}
