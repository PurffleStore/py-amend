import { ChangeDetectionStrategy, Component, computed, input, linkedSignal, output } from '@angular/core';
import { FormsModule } from '@angular/forms';

import { ToolOptions } from '../core/api.service';
import { Draft } from '../core/drafts';
import { PdfElement, PropertyField } from '../core/models';
import { IconComponent } from './icon.component';

type Values = Record<string, string | number | boolean | null>;

const PLACE = ['left', 'top', 'width', 'height'];
const LOOKS = ['hover', 'pressed'];
const NEW_COLOR = '#ffff00';
const NEW_OPACITY = 20;
const SIDES = ['left', 'top', 'right', 'bottom'];
const GREYSCALE = 'greyscale';

/** Only what was changed is sent, so everything else in the PDF stays as it is. */
export function changedValues(element: PdfElement, values: Values): ToolOptions {
  return Object.fromEntries(element.fields.filter((f) => values[f.name] !== f.value && values[f.name] !== null && values[f.name] !== '')
    .map((f) => [f.name, values[f.name] as string | number | boolean]));
}

/** Changes of a picture that are no property of it: a share to cut off, and greyscale. */
function pictureEdits(values: Values): ToolOptions {
  return Object.fromEntries([...SIDES.map((side) => `crop_${side}`), GREYSCALE].filter((name) => values[name]).map((name) => [name, values[name] as string | number | boolean]));
}
const draftOf = (element: PdfElement, values: Values): ToolOptions => ({ ...changedValues(element, values), ...(element.kind === 'image' ? pictureEdits(values) : {}) });
const isSame = (a: ToolOptions, b: ToolOptions) => Object.keys({ ...a, ...b }).every((name) => a[name] === b[name]);

/** The properties of the selected element, as the backend describes them. */
@Component({
  selector: 'app-element-inspector',
  imports: [FormsModule, IconComponent],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    @let v = values();
    <div class="row between"><h2 class="min0"><span class="ellipsis" [title]="element().label">{{ element().label }}</span></h2>
      <button class="btn ghost sm" (click)="closed.emit()" aria-label="Close properties"><app-icon name="close" [size]="17" /></button></div>
    @if (isRemoved()) { <div class="alert warn">This is removed when you click “Apply All Changes”.</div> }
    <form class="stack tight" (ngSubmit)="canApply() && applied.emit()">
      @if (place().length) {
        <div class="quad">
          @for (f of place(); track f.name) { <label class="field">{{ f.label }}<input type="number" step="any" [name]="f.name" [ngModel]="v[f.name]" (ngModelChange)="set(f, $event)" /></label> }
        </div>
      }
      @if (colors().length) {
        <div class="swatches">
          @for (f of colors(); track f.name) {
            <label class="swatch"><input type="color" [name]="f.name" [ngModel]="v[f.name] || '#ffffff'" (ngModelChange)="set(f, $event)" />
              <span>{{ f.label }}<small class="muted">{{ v[f.name] || 'none' }}</small></span></label>
          }
        </div>
      }
      @for (f of looks(); track f.name) {
        <div class="pair">
          <label class="swatch"><input type="color" [name]="f.name + '-color'" [ngModel]="lookPart(f, 0)" (ngModelChange)="setLook(f, $event, lookPart(f, 1))" />
            <span>{{ f.label }}<small class="muted">{{ v[f.name] || 'none' }}</small></span></label>
          <label class="field">Opacity (%)<input type="number" min="1" max="100" [name]="f.name + '-opacity'" [ngModel]="lookPart(f, 1)" (ngModelChange)="setLook(f, lookPart(f, 0), $event)" /></label>
        </div>
      }
      <div class="pair">
        @for (f of others(); track f.name) {
          @if (f.type === 'bool') { <label class="check"><input type="checkbox" [name]="f.name" [ngModel]="v[f.name]" (ngModelChange)="set(f, $event)" /> {{ f.label }}</label> }
          @else if (f.choices) { <label class="field">{{ f.label }}<select [name]="f.name" [ngModel]="v[f.name]" (ngModelChange)="set(f, $event)">
            @for (c of f.choices; track c) { <option [value]="c">{{ c }}</option> }</select></label> }
          @else { <label class="field">{{ f.label }}<input [type]="f.type === 'number' ? 'number' : 'text'" step="any" [name]="f.name" [ngModel]="v[f.name]" (ngModelChange)="set(f, $event)" /></label> }
        }
      </div>
      @for (f of texts(); track f.name) { <label class="field">{{ f.label }}<textarea rows="4" [name]="f.name" [ngModel]="v[f.name]" (ngModelChange)="set(f, $event)"></textarea></label> }
      @if (element().kind === 'image') {
        <div class="quad">
          @for (side of sides; track side) { <label class="field">Crop {{ side }} %<input type="number" min="0" max="45" [name]="'crop-' + side" [ngModel]="v['crop_' + side] ?? 0" (ngModelChange)="put('crop_' + side, +$event)" /></label> }
        </div>
        <label class="check"><input type="checkbox" name="greyscale" [ngModel]="!!v['greyscale']" (ngModelChange)="put('greyscale', $event)" /> Greyscale</label>
      }
      <div class="row between">
        <button class="btn primary" [class.is-busy]="busy()" [disabled]="busy() || !canApply()">Apply All Changes</button>
        @if (element().kind !== 'document') {
          <button type="button" class="btn ghost danger-text" (click)="drafted.emit(isRemoved() ? {} : null)" [disabled]="busy()"><app-icon [name]="isRemoved() ? 'undo' : 'trash'" [size]="17" /> {{ isRemoved() ? 'Keep' : 'Remove' }}{{ element().kind === 'page' ? ' page' : '' }}</button>
        }
      </div>
    </form>`,
})
export class ElementInspectorComponent {
  readonly element = input.required<PdfElement>();
  readonly busy = input(false);
  /** The changes of this element that are not applied yet. */
  readonly draft = input<Draft | undefined>(undefined);
  /** Whether anything in the PDF waits to be applied. */
  readonly canApply = input(false);
  readonly drafted = output<Draft>();
  readonly applied = output<void>();
  readonly closed = output<void>();

  readonly sides = SIDES;
  readonly isRemoved = computed(() => this.draft() === null);
  /** Follows the element and its draft, which dragging and undo change too. What is being typed stays, also an empty box. */
  readonly values = linkedSignal<{ element: PdfElement; draft: ToolOptions }, Values>({
    source: () => ({ element: this.element(), draft: this.draft() ?? {} }),
    computation: ({ element, draft }, before) => before?.source.element === element && isSame(draftOf(element, before.value), draft)
      ? before.value : { ...Object.fromEntries(element.fields.map((f) => [f.name, f.value])), ...draft },
  });
  private readonly shown = computed(() => {
    const rest = this.element().fields.filter((f) => !PLACE.includes(f.name) && !LOOKS.includes(f.name));
    return { colors: rest.filter((f) => f.type === 'color'), texts: rest.filter((f) => f.name === 'text'), others: rest.filter((f) => f.type !== 'color' && f.name !== 'text') };
  });
  readonly place = computed(() => this.element().fields.filter((f) => PLACE.includes(f.name)));
  readonly looks = computed(() => this.element().fields.filter((f) => LOOKS.includes(f.name)));
  readonly colors = computed(() => this.shown().colors);
  readonly texts = computed(() => this.shown().texts);
  readonly others = computed(() => this.shown().others);

  set(field: PropertyField, value: string | number | boolean): void { this.put(field.name, value); }
  put(name: string, value: string | number | boolean): void {
    this.values.update((v) => ({ ...v, [name]: value }));
    this.drafted.emit(draftOf(this.element(), this.values()));
  }

  lookPart(field: PropertyField, part: 0 | 1): string | number {
    const [color, opacity] = String(this.values()[field.name] ?? '').replace(' %', '').split(' at ');
    return part === 0 ? color || NEW_COLOR : Number(opacity ?? NEW_OPACITY);
  }

  setLook(field: PropertyField, color: string | number, opacity: string | number): void { this.set(field, `${color} at ${Math.round(Number(opacity))} %`); }
}
