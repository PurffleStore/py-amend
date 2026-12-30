import { DatePipe } from '@angular/common';
import { ChangeDetectionStrategy, Component, inject } from '@angular/core';
import { RouterLink } from '@angular/router';

import { ApiService } from '../core/api.service';
import { ResultsStore, StoredResult } from '../core/results-store';
import { EmptyStateComponent } from '../shared/ui';

@Component({
  selector: 'app-results-page',
  imports: [DatePipe, RouterLink, EmptyStateComponent],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <header class="page-head"><div><h1>Results</h1><p class="muted">PDFs processed in this browser, most recent first.</p></div></header>
    <section class="card">
      @if (!store.results().length) { <app-empty title="No results yet" text="Processed PDFs are listed here."><a class="btn primary" routerLink="/apply">Process a PDF</a></app-empty> }
      @else {
        <div class="table-wrap"><table class="table">
          <thead><tr><th>PDF</th><th>Model</th><th>Changes</th><th>Created</th><th></th></tr></thead>
          <tbody>
            @for (r of store.results(); track r.id) {
              <tr><td><a class="strong" routerLink="/apply" [queryParams]="{ doc: r.id }">{{ r.name }}</a></td>
                <td>{{ r.modelName ?? 'Edited by hand' }}</td><td>{{ r.steps ? r.stepCount : '' }}</td><td class="small muted">{{ r.created | date: 'd MMM y, HH:mm' }}</td>
                <td class="end"><a class="btn ghost sm" routerLink="/apply" [queryParams]="{ doc: r.id }">Open</a>
                  <a class="btn ghost sm" [href]="api.downloadUrl(r.id)">Download</a>
                  <button class="btn ghost sm" (click)="forget(r)" [attr.aria-label]="'Remove ' + r.name + ' from the list'">Remove from list</button></td></tr>
            }
          </tbody></table></div>
      }
    </section>`,
})
export class ResultsPage {
  readonly store = inject(ResultsStore);
  readonly api = inject(ApiService);

  forget(r: StoredResult): void {
    if (window.confirm(`Remove “${r.name}” from this list? You cannot open it from here afterwards, so download it first if you still need it.`)) {
      this.store.forget(r.id);
    }
  }
}
