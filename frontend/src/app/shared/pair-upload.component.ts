import { ChangeDetectionStrategy, Component, computed, output, signal } from '@angular/core';

import { SamplePair } from '../core/api.service';
import { FileDropComponent } from './file-drop.component';

interface Row { original: File | null; processed: File | null }
const emptyRow = (): Row => ({ original: null, processed: null });
const isComplete = (row: Row): row is SamplePair => !!row.original && !!row.processed;

/** Choose one or more pairs of an original PDF and the same PDF finished by a person. */
@Component({
  selector: 'app-pair-upload',
  imports: [FileDropComponent],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    @for (row of rows(); track $index; let i = $index) {
      <div class="pair-card">
        <div class="pair-head"><span class="pair-index">Pair {{ i + 1 }}</span>
          @if (rows().length > 1) { <button type="button" class="btn ghost sm" (click)="remove(i)" [attr.aria-label]="'Remove pair ' + (i + 1)">✕ Remove</button> }
        </div>
        <div class="pair-grid">
          <app-file-drop label="Original (unprocessed) PDF" [file]="row.original" (fileChange)="pick(i, 'original', $event)" />
          <span class="pair-arrow" aria-hidden="true">→</span>
          <app-file-drop label="Finished (processed) PDF" [file]="row.processed" (fileChange)="pick(i, 'processed', $event)" />
        </div>
      </div>
    }
    <div class="row gap wrap pair-actions">
      <button type="button" class="btn ghost" (click)="add()"><span aria-hidden="true">＋</span> Another pair</button>
      <button type="button" class="btn primary" (click)="use()" [disabled]="!complete().length">Add samples</button>
    </div>`,
})
export class PairUploadComponent {
  readonly chosen = output<SamplePair[]>();
  readonly rows = signal<Row[]>([emptyRow()]);
  readonly complete = computed(() => this.rows().filter(isComplete));

  pick(index: number, side: keyof Row, file: File | null): void {
    this.rows.update((rows) => rows.map((row, i) => (i === index ? { ...row, [side]: file } : row)));
  }

  add(): void { this.rows.update((rows) => [...rows, emptyRow()]); }
  remove(index: number): void { this.rows.update((rows) => rows.filter((_, i) => i !== index)); }

  use(): void {
    this.chosen.emit(this.complete());
    this.rows.set([emptyRow()]);
  }
}
