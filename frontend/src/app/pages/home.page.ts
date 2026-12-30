import { ChangeDetectionStrategy, Component, inject } from '@angular/core';
import { toSignal } from '@angular/core/rxjs-interop';
import { RouterLink } from '@angular/router';
import { catchError, of } from 'rxjs';

import { ApiService } from '../core/api.service';
import { PRODUCT_NAME } from '../core/brand';
import { scrollToSection } from '../core/motion';
import { SessionStore } from '../core/session.store';
import { BrandComponent } from '../shared/brand.component';
import { IconComponent, IconName } from '../shared/icon.component';
import { PlanCardsComponent } from '../shared/plan-cards.component';
import { StepArtComponent, StepArtScene } from '../shared/step-art.component';
import { HomeHeroComponent } from './home-hero.component';

interface HowStep { scene: StepArtScene; title: string; text: string }
interface Feature { icon: IconName; title: string; text: string }
interface Example { title: string; text: string }
interface Question { question: string; answer: string }

const HOW_IT_WORKS: HowStep[] = [
  { scene: 'compare', title: 'Show one finished PDF', text: 'Upload an original PDF and the same PDF the way you finished it by hand.' },
  { scene: 'learn', title: 'Train a model', text: `${PRODUCT_NAME} compares the two, lists every change it finds and learns the patterns behind them.` },
  { scene: 'process', title: 'Process new PDFs', text: 'The model finds the matching places in a new PDF and makes the same changes there.' },
];

const FEATURES: Feature[] = [
  { icon: 'train', title: 'Learns from examples', text: 'No templates to build. One pair of PDFs is enough to start, and more pairs make the model more reliable.' },
  { icon: 'review', title: 'Shows every change', text: 'What changed, where, and how it looked before and after, side by side.' },
  { icon: 'button', title: 'Buttons and zoom views', text: 'Enlarged pages, their buttons and their hover colours follow your example.' },
  { icon: 'field', title: 'Text boxes', text: 'Answer fields are placed on writing lines and empty boxes, in the font and colours of your example.' },
  { icon: 'edit', title: 'All tools at hand', text: 'Correct a result by hand or in the chat: text, pictures, boxes, links, pages, watermark and more.' },
  { icon: 'send', title: 'Gets better with use', text: 'Send a corrected PDF for training. Once your administrator accepts it, the model learns from it.' },
];

const EXAMPLES: Example[] = [
  { title: 'Headings', text: 'Resized, recoloured, capitalised or set in another font.' },
  { title: 'Text boxes', text: 'Fields to type in, placed on writing lines and in empty boxes.' },
  { title: 'Buttons', text: 'Areas that open an enlarged page and light up under the pointer.' },
  { title: 'Pictures', text: 'Resized, moved, cropped, recoloured or removed.' },
  { title: 'Layout', text: 'Margins, spacing, alignment and page size.' },
  { title: 'Design', text: 'Backgrounds, borders, boxes and lines that were added or changed.' },
];

const QUESTIONS: Question[] = [
  { question: 'How many examples does a model need?', answer: 'One original PDF and its finished version are enough to start. A second pair in a different size clears up what one example leaves open.' },
  { question: 'Where are my PDFs kept?', answer: `On the computer or server where ${PRODUCT_NAME} runs. They are processed and stored there, and are not sent to any other service. Only accounts in your company can open them. The license key of a paid plan is checked with Gumroad.` },
  { question: 'How do I pay?', answer: 'An administrator chooses a plan on the Plan page and pays on Gumroad. The receipt contains a license key. Paste it on the Plan page to activate the plan for the whole company.' },
  { question: 'Is every change learned?', answer: 'No. Each change is marked as learned or not learned, with the reason. Check a result before you share it.' },
  { question: 'Does it read scanned pages?', answer: 'No. Text inside a scanned picture is not recognised, so changes to it cannot be learned.' },
];

/**
 * The public front page. Open to everyone: visitors find sign-in and sign-up here,
 * signed-in people a way back to their work (the app bar is shown above it once they are inside).
 */
@Component({
  selector: 'app-home-page',
  imports: [RouterLink, BrandComponent, IconComponent, HomeHeroComponent, PlanCardsComponent, StepArtComponent],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <div class="home">
      @if (!session.user()) {
        <header class="home-bar">
          <a class="brand" routerLink="/" [attr.aria-label]="homeLabel"><app-brand /></a>
          <nav class="home-links" aria-label="Page sections">
            <a href="#features" (click)="jump($event, 'features')">Features</a>
            <a href="#how" (click)="jump($event, 'how')">How it works</a>
            <a href="#examples" (click)="jump($event, 'examples')">Examples</a>
            <a href="#plans" (click)="jump($event, 'plans')">Plans</a>
            <a href="#questions" (click)="jump($event, 'questions')">Questions</a>
          </nav>
          <nav class="home-doors" aria-label="Account">
            <a class="btn ghost" routerLink="/login">Log in</a>
            <a class="btn primary" routerLink="/signup">Sign up</a>
          </nav>
        </header>
      }

      <app-home-hero />

      <section id="features" class="band" aria-labelledby="features-heading">
        <div class="band-head">
          <span class="eyebrow">What it does</span>
          <h2 id="features-heading">Everything a finished PDF needs</h2>
          <p class="muted">Show a change once and apply it to every new PDF.</p>
        </div>
        <ul class="features">
          @for (f of features; track f.title) {
            <li class="feature">
              <span class="feature-icon"><app-icon [name]="f.icon" [size]="22" /></span>
              <h3>{{ f.title }}</h3><p class="muted">{{ f.text }}</p>
            </li>
          }
        </ul>
      </section>

      <section id="how" class="band" aria-labelledby="how-heading">
        <div class="band-head">
          <span class="eyebrow">How it works</span>
          <h2 id="how-heading">From one example to every new PDF, in three steps</h2>
        </div>
        <ol class="steps-row">
          @for (step of steps; track step.title; let i = $index) {
            <li class="step-card">
              <app-step-art [scene]="step.scene" /><h3><span class="step-num">{{ i + 1 }}</span>{{ step.title }}</h3><p class="muted">{{ step.text }}</p>
            </li>
          }
        </ol>
      </section>

      <section id="examples" class="band examples" aria-labelledby="examples-heading">
        <div class="band-head">
          <span class="eyebrow">Examples</span>
          <h2 id="examples-heading">Changes it can learn</h2>
        </div>
        <div class="marquee" tabindex="0" role="group" aria-labelledby="examples-heading">
          <ul class="track">
            @for (e of examples; track e.title) {
              <li class="example"><app-icon name="check" [size]="22" /><strong>{{ e.title }}</strong><p>{{ e.text }}</p></li>
            }
            <!-- The same cards once more, so the strip loops without a gap; hidden from screen readers. -->
            @for (e of examples; track e.title) {
              <li class="example" aria-hidden="true"><app-icon name="check" [size]="22" /><strong>{{ e.title }}</strong><p>{{ e.text }}</p></li>
            }
          </ul>
        </div>
      </section>

      @if (plans().length) {
        <section id="plans" class="band" aria-labelledby="plans-heading">
          <div class="band-head"><span class="eyebrow">Plans</span><h2 id="plans-heading">Start free, grow when you need to</h2>
            <p class="muted">One plan for the whole company. Paid through Gumroad, and you can cancel at any time.</p></div>
          <app-plan-cards [plans]="plans()"><ng-template let-plan>
            @if (session.isAdmin()) { <a class="btn block" routerLink="/plan">{{ session.isDeveloper() ? 'See plan details' : 'See your plan' }}</a> }
            @else if (!session.user()) { <a class="btn block" [class.primary]="plan.id !== 'free'" routerLink="/signup">{{ plan.id === 'free' ? 'Start free' : 'Sign up for ' + plan.name }}</a> }
          </ng-template></app-plan-cards>
        </section>
      }

      <section id="questions" class="band" aria-labelledby="questions-heading">
        <div class="band-head">
          <span class="eyebrow">Questions</span>
          <h2 id="questions-heading">Good to know</h2>
        </div>
        <div class="faq">
          @for (q of questions; track q.question) {
            <details><summary>{{ q.question }}</summary><p class="muted">{{ q.answer }}</p></details>
          }
        </div>
      </section>

      <section class="closing">
        <h2>Your next PDF could finish itself.</h2>
        <p>Sign up your company, add one finished example and train your first model.</p>
        @if (session.user()) {
          <a class="btn on-ink lg" [routerLink]="session.home()">Go to your work</a>
        } @else {
          <a class="btn on-ink lg" routerLink="/signup">Get started</a>
        }
      </section>

      <footer class="foot"><app-brand /><span>PDF editing, learned from your own work.</span></footer>
    </div>`,
  styles: `
    :host { display: block; }
    .home { min-height: 100vh; display: flex; flex-direction: column; overflow-x: clip; }
    .eyebrow { color: var(--primary); font-size: var(--text-md); font-weight: 700; }

    /* Bar */
    .home-bar { position: sticky; top: 0; z-index: 20; display: flex; align-items: center; gap: var(--space-5); min-height: 68px; padding: 10px clamp(16px, 4vw, 56px);
                background: var(--ink); }
    .home-bar :focus-visible { outline: 2px solid var(--primary); outline-offset: 2px; }
    .home-links { display: flex; gap: 2px; margin-left: auto; }
    .home-links a { padding: 9px 14px; border-radius: var(--radius-sm); color: var(--muted); font-weight: 600; transition: background var(--fast) var(--ease), color var(--fast) var(--ease); }
    .home-links a:hover { color: var(--primary); background: var(--primary-soft); text-decoration: none; }
    .home-doors { display: flex; gap: var(--space-2); }

    /* Bands: tinted surfaces, with one dark band and a dark close to give the page its rhythm */
    .band { width: 100%; padding: clamp(56px, 7vw, 100px) max(clamp(16px, 4vw, 56px), calc((100% - 1140px) / 2)); }
    #how, #questions { background: var(--teal-50); }
    .band-head { display: flex; flex-direction: column; align-items: center; gap: var(--space-3); margin-bottom: 40px; text-align: center; }
    .band-head h2 { display: block; margin: 0; font-size: clamp(28px, 3.4vw, 44px); line-height: 1.1; letter-spacing: -0.03em; text-wrap: balance; }
    .band-head p { margin: 0; font-size: var(--text-lg); }

    .features { display: grid; grid-template-columns: repeat(auto-fit, minmax(290px, 1fr)); gap: 18px; margin: 0; padding: 0; list-style: none; }
    .feature { padding: 28px; border: 1px solid var(--border); border-radius: var(--radius-lg); background: var(--surface);
               transition: transform var(--med) var(--ease), box-shadow var(--med) var(--ease), border-color var(--med) var(--ease); }
    .feature:hover { transform: translateY(-4px); border-color: var(--teal-300); box-shadow: var(--shadow-hover); }
    .feature h3 { margin: 18px 0 6px; font-family: var(--font-display); font-size: var(--text-xl); }
    .feature p { margin: 0; }
    .feature-icon { display: inline-grid; place-items: center; width: 48px; height: 48px; border-radius: var(--radius); background: var(--primary-soft); color: var(--primary); transition: background var(--med) var(--ease), color var(--med) var(--ease); }
    .feature:hover .feature-icon { background: var(--primary); color: var(--primary-contrast); }

    .steps-row { display: grid; grid-template-columns: repeat(auto-fit, minmax(270px, 1fr)); gap: 28px; margin: 0; padding: 0; list-style: none; }
    .step-card app-step-art { overflow: hidden; border-radius: var(--radius-lg); transition: transform var(--slow) var(--ease), box-shadow var(--slow) var(--ease); }
    .step-card:hover app-step-art { transform: translateY(-4px); box-shadow: var(--shadow-hover); }
    .step-card h3 { display: flex; align-items: center; gap: 10px; margin: 20px 0 6px; font-family: var(--font-display); font-size: var(--text-xl); }
    .step-card .step-num { flex: none; width: 30px; height: 30px; border-radius: 50%; background: var(--primary-soft); color: var(--primary); font-size: var(--text-md); }
    .step-card p { margin: 0; }

    /* Examples: a strip that keeps moving and stops while it is pointed at or focused. */
    .examples { padding-inline: 0; color: var(--on-ink); background: var(--ink-wash); }
    .examples .eyebrow { color: var(--on-ink-muted); }
    .marquee:focus-visible { outline: 2px solid var(--white); outline-offset: 4px; }
    .marquee { overflow: hidden; mask-image: linear-gradient(90deg, transparent, #000 8%, #000 92%, transparent); }
    .track { display: flex; gap: 18px; width: max-content; margin: 0; padding: 8px 0; list-style: none; animation: scroll 60s linear infinite; }
    .marquee:hover .track, .marquee:focus-within .track { animation-play-state: paused; }
    .example { display: flex; flex-direction: column; gap: var(--space-3); width: 330px; padding: var(--space-5); border: 1px solid var(--on-ink-line); border-radius: var(--radius-lg); background: var(--on-ink-fill); transition: transform var(--med) var(--ease), border-color var(--med) var(--ease); }
    .example:hover { transform: translateY(-4px); border-color: var(--teal-300); }
    .example app-icon { color: var(--accent); }
    .example strong { font-family: var(--font-display); font-size: var(--text-xl); }
    .example p { margin: 0; color: var(--on-ink-muted); font-size: var(--text-base); line-height: 1.5; }

    .faq { display: flex; flex-direction: column; gap: var(--space-3); max-width: 780px; margin: 0 auto; }
    .faq details { padding: 18px 22px; border: 1px solid var(--border); border-radius: var(--radius-lg); background: var(--surface); transition: border-color var(--med) var(--ease), box-shadow var(--med) var(--ease); }
    .faq summary { color: var(--text); font-weight: 650; font-size: var(--text-lg); }
    .faq details:is([open], :hover) { border-color: var(--primary); box-shadow: var(--shadow); }
    .faq details p { margin: 10px 0 0; animation: rise var(--med) var(--ease); }

    .closing { display: flex; flex-direction: column; align-items: center; gap: var(--space-4); padding: clamp(60px, 8vw, 110px) 24px; text-align: center; color: var(--on-ink); background: var(--ink-wash); }
    .closing h2 { display: block; margin: 0; font-size: clamp(30px, 4vw, 52px); line-height: 1.08; letter-spacing: -0.03em; }
    .closing p { margin: 0 0 8px; color: var(--on-ink-muted); font-size: var(--text-lg); }
    .closing .btn { min-height: 52px; padding-inline: 30px; }
    .closing .btn:focus-visible { box-shadow: 0 0 0 3px var(--ink), 0 0 0 5px var(--white); }
    .foot { display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: var(--space-3); padding: 26px clamp(16px, 4vw, 56px); background: var(--ink); color: var(--on-ink-muted); font-size: var(--text-md); }

    /* Parts come up as they scroll into view, where the browser can do this by itself. */
    @supports (animation-timeline: view()) {
      @media (prefers-reduced-motion: no-preference) {
        .band-head, .feature, .step-card, .faq details, app-plan-cards { animation: reveal linear both; animation-timeline: view(); animation-range: entry 0% entry 60%; }
      }
    }
    @keyframes reveal { from { opacity: 0; translate: 0 28px; } to { opacity: 1; translate: 0 0; } }
    @keyframes scroll { to { transform: translateX(calc(-50% - 9px)); } }
    @media (max-width: 960px) { .home-links { display: none; } .home-doors { margin-left: auto; } }
    @media (max-width: 420px) { .home-bar { gap: var(--space-2); } .home-bar .btn { padding-inline: 12px; } }
    @media (max-width: 520px) { .example { width: 280px; } }
    @media (prefers-reduced-motion: reduce) {
      .marquee { overflow-x: auto; }
      .track { animation: none; }
    }`,
})
export class HomePage {
  /** Without an answer the section is left out. */
  protected readonly plans = toSignal(inject(ApiService).plans().pipe(catchError(() => of([]))), { initialValue: [] });
  protected readonly product = PRODUCT_NAME;
  protected readonly homeLabel = `${PRODUCT_NAME}, home page`;
  protected readonly steps = HOW_IT_WORKS;
  protected readonly features = FEATURES;
  protected readonly session = inject(SessionStore);
  protected readonly examples = EXAMPLES;
  protected readonly questions = QUESTIONS;

  /** Scrolls to a section without changing the address, so the router does not treat it as navigation. */
  jump(event: Event, id: string): void {
    event.preventDefault();
    scrollToSection(id);
  }
}
