import { ChangeDetectionStrategy, Component, input } from '@angular/core';

@Component({
  selector: 'app-empty',
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `<div class="empty"><strong>{{ title() }}</strong><p class="muted">{{ text() }}</p><ng-content /></div>`,
})
export class EmptyStateComponent {
  readonly title = input.required<string>();
  readonly text = input('');
}

/** A property value; colours come with a sample of the colour. */
@Component({
  selector: 'app-value',
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `@if (swatch()) { <i [style.background]="value()"></i> }{{ value() }}`,
  styles: `i { display: inline-block; width: 13px; height: 13px; margin-right: 5px; border: 1px solid var(--border-strong); border-radius: 3px; vertical-align: -2px; }
           :host { overflow-wrap: anywhere; }`,
})
export class ValueComponent {
  readonly value = input.required<string>();
  readonly isColor = input(false);
  swatch(): boolean { return this.isColor() && /^#[0-9a-f]{6}$/i.test(this.value()); }
}
