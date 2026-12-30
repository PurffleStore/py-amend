import { ChangeDetectionStrategy, Component, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';

import { ModelInfo } from '../core/models';
import { ModelStore } from '../core/model-store';

const MAX_NAME_LENGTH = 80;

/** Choose the model to train, start a new one or delete one. */
@Component({
  selector: 'app-model-picker',
  imports: [FormsModule],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <div class="row gap wrap">
      <label class="field inline"><span>Model</span>
        <select [ngModel]="store.draftName() === null ? store.selectedId() : 'draft'" (ngModelChange)="store.select($event)" [disabled]="isTraining() || !store.models().length">
          @if (store.draftName(); as name) { <option value="draft">{{ name }} (not trained)</option> }
          @else if (!store.models().length) { <option [ngValue]="null">{{ store.loading() ? 'Loading' : 'No models yet' }}</option> }
          @for (m of store.models(); track m.id) { <option [value]="m.id">{{ m.name }}</option> }
        </select></label>
      @if (isNaming()) {
        <form class="row gap wrap" (ngSubmit)="create()">
          <input name="name" [ngModel]="name()" (ngModelChange)="name.set($event)" placeholder="New model name" aria-label="New model name" [maxlength]="maxLength" />
          <button class="btn sm" [disabled]="!name().trim()">Create</button>
          <button type="button" class="btn ghost sm" (click)="isNaming.set(false)">Cancel</button>
        </form>
      } @else {
        <button class="btn ghost sm" (click)="isNaming.set(true)" [disabled]="isTraining()">+ New model</button>
        @if (store.selected(); as model) { <button class="btn danger sm" (click)="remove(model)" [disabled]="isTraining()" [attr.aria-label]="'Delete model ' + model.name">Delete model</button> }
      }
    </div>`,
})
export class ModelPickerComponent {
  readonly store = inject(ModelStore);
  readonly maxLength = MAX_NAME_LENGTH;
  readonly isNaming = signal(false);
  readonly name = signal('');
  isTraining(): boolean { return this.store.trainingSince() !== null; }

  create(): void {
    this.store.startDraft(this.name().trim());
    this.name.set('');
    this.isNaming.set(false);
  }

  remove(model: ModelInfo): void {
    if (window.confirm(`Delete model "${model.name}"?\n\nThis permanently removes its ${model.pairs.length} sample PDF pair(s) and everything it learned. PDFs you processed stay. This cannot be undone.`)) {
      this.store.remove(model.id);
    }
  }
}
