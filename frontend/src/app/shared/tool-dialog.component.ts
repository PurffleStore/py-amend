import { ChangeDetectionStrategy, Component, computed, input, linkedSignal, output } from '@angular/core';
import { FormsModule } from '@angular/forms';

import { ToolOptions } from '../core/api.service';
import { Tool, ToolField } from '../core/tools';
import { ModalComponent } from './modal.component';

export interface ToolAnswer { options: ToolOptions; file: File | null }

/** Asks for the options of one tool. */
@Component({
  selector: 'app-tool-dialog',
  imports: [FormsModule, ModalComponent],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <app-modal [heading]="tool().label" (closed)="closed.emit()">
      <form class="stack" (ngSubmit)="confirmed.emit({ options: options(), file: file() })">
        @if (!tool().draw && tool().hint) { <p class="muted">{{ tool().hint }}</p> }
        @for (f of tool().fields; track f.name) {
          @switch (f.type) {
            @case ('check') { <label class="check"><input type="checkbox" [name]="f.name" [ngModel]="options()[f.name]" (ngModelChange)="set(f, $event)" /> {{ f.label }}</label> }
            @case ('choice') { <label class="field">{{ f.label }}<select [name]="f.name" [ngModel]="options()[f.name]" (ngModelChange)="set(f, $event)">
              @for (c of f.choices; track c) { <option [value]="c">{{ c }}</option> }</select></label> }
            @case ('lines') { <label class="field">{{ f.label }}<textarea rows="4" [name]="f.name" [ngModel]="options()[f.name]" (ngModelChange)="set(f, $event)" required></textarea></label> }
            @case ('picture') { <label class="field">{{ f.label }}<input type="file" accept="image/*" (change)="pick($event)" /></label> }
            @case ('pdf') { <label class="field">{{ f.label }}<input type="file" accept="application/pdf" (change)="pick($event)" /></label> }
            @default { <label class="field">{{ f.label }}<input [type]="f.type" [name]="f.name" step="any" [ngModel]="options()[f.name]" (ngModelChange)="set(f, $event)" required /></label> }
          }
        }
        <button class="btn primary" [disabled]="!isComplete()">{{ tool().draw ? 'Place on the page' : 'Add to my changes' }}</button>
      </form>
    </app-modal>`,
})
export class ToolDialogComponent {
  readonly tool = input.required<Tool>();
  /** Values that depend on the document, such as the present page order. */
  readonly start = input<ToolOptions>({});
  readonly confirmed = output<ToolAnswer>();
  readonly closed = output<void>();
  /** A file chosen before, when the options are changed later. */
  readonly startFile = input<File | null>(null);
  readonly file = linkedSignal<File | null>(() => this.startFile());
  readonly options = linkedSignal<ToolOptions>(() => ({ ...Object.fromEntries(this.tool().fields.filter((f) => !needsFile(f)).map((f) => [f.name, f.value])), ...this.start() }));
  readonly isComplete = computed(() => this.tool().fields.every((f) => (needsFile(f) ? !!this.file() : f.type === 'check' || String(this.options()[f.name] ?? '').trim() !== '')));

  set(field: ToolField, value: string | number | boolean): void { this.options.update((o) => ({ ...o, [field.name]: value ?? '' })); }
  pick(event: Event): void { this.file.set((event.target as HTMLInputElement).files?.[0] ?? null); }
}

function needsFile(field: ToolField): boolean {
  return field.type === 'picture' || field.type === 'pdf';
}
