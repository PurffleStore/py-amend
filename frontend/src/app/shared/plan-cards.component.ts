import { NgTemplateOutlet } from '@angular/common';
import { ChangeDetectionStrategy, Component, TemplateRef, contentChild, input } from '@angular/core';

import { PlanId, PricePlan } from '../core/models';
import { IconComponent } from './icon.component';

/** What a plan includes, in words. */
export function includes(p: PricePlan): string[] {
  const some = (n: number | null, one: string, many: string) => (n === null ? `Unlimited ${many}` : `${n} ${n === 1 ? one : many}`);
  return [`${some(p.pdfs, 'PDF', 'PDFs')} processed ${p.pdfs === null ? '' : 'a month'}`.trim(), p.pages === null ? 'PDFs of any length' : `Up to ${p.pages} pages in a PDF`, some(p.models, 'model', 'models'),
    `${some(p.samples, 'training sample', 'training samples')} for each model`, some(p.people, 'account', 'accounts'), 'All tools to correct a result by hand', p.ai_chat ? 'Smart chat: free wording and questions' : 'Chat with standard requests'];
}

/** The plans side by side; the template inside is the action under each. */
@Component({
  selector: 'app-plan-cards',
  imports: [IconComponent, NgTemplateOutlet],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    @for (p of plans(); track p.id) {
      <article class="card" [class.current]="p.id === currentId()">
        <h3>{{ p.name }}</h3><p class="muted small">{{ p.for }}</p>
        <p class="price"><strong>{{ p.price ? '$' + p.price : 'Free' }}</strong>@if (p.price) { <span class="muted"> a month</span> }</p>
        <ul>@for (line of lines(p); track line) { <li><app-icon name="check" [size]="17" /> {{ line }}</li> }</ul>
        <div class="action"><ng-container [ngTemplateOutlet]="action()" [ngTemplateOutletContext]="{ $implicit: p }" /></div>
      </article>
    }`,
  styles: `
    :host { display: grid; grid-template-columns: repeat(auto-fit, minmax(250px, 1fr)); gap: var(--space-4); }
    .card { display: flex; flex-direction: column; margin: 0; padding: var(--space-5); border-radius: var(--radius-lg); color: var(--text); }
    .card { transition: transform var(--med) var(--ease), box-shadow var(--med) var(--ease), border-color var(--med) var(--ease); } .card:nth-child(2) { animation-delay: var(--stagger); } .card:nth-child(3) { animation-delay: calc(2 * var(--stagger)); }
    .card:hover { transform: translateY(-4px); border-color: var(--teal-300); box-shadow: var(--shadow-hover); } .card.current { border-color: var(--primary); box-shadow: 0 0 0 1px var(--primary), var(--shadow); }
    h3 { margin: 0; font-size: var(--text-xl); } p { margin: 4px 0 0; } .price { margin: 14px 0; } .price strong { font-family: var(--font-display); font-size: var(--text-3xl); }
    ul { display: flex; flex-direction: column; gap: 9px; margin: 0 0 20px; padding: 0; list-style: none; font-size: var(--text-md); } li { display: flex; gap: var(--space-2); } li app-icon { flex: none; color: var(--primary); }
    .action { margin-top: auto; min-height: 44px; display: flex; align-items: center; }`,
})
export class PlanCardsComponent {
  readonly plans = input.required<PricePlan[]>();
  readonly currentId = input<PlanId | null>(null);
  readonly action = contentChild.required<TemplateRef<{ $implicit: PricePlan }>>(TemplateRef);
  readonly lines = includes;
}
