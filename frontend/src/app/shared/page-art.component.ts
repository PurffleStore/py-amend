import { ChangeDetectionStrategy, Component, input } from '@angular/core';

/** Which picture to draw: each door into the app gets its own, so the same image is not repeated everywhere. */
export type PageArtScene = 'sign-in' | 'sign-up';

/**
 * Brand illustrations for the dark side of the sign-in and sign-up pages.
 * sign-in: finished pages stacked up with their quality report, the work waiting for you.
 * sign-up: one trained model reaching every member of the company's team.
 */
@Component({
  selector: 'app-page-art',
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    @switch (scene()) {
      @case ('sign-up') {
        <svg viewBox="0 0 480 352" role="img" aria-label="One trained model shared with everyone on your team">
          <g class="orbit"><circle cx="240" cy="176" r="128" /><circle cx="240" cy="176" r="84" /></g>
          <g class="links">
            <path d="M240 176L96 84" /><path d="M240 176L384 84" /><path d="M240 176L96 268" /><path d="M240 176L384 268" />
          </g>
          <g class="pulses">
            <circle class="pulse p1" r="4"><animateMotion dur="2.4s" repeatCount="indefinite" path="M240 176L96 84" /></circle>
            <circle class="pulse p2" r="4"><animateMotion dur="2.4s" begin=".6s" repeatCount="indefinite" path="M240 176L384 84" /></circle>
            <circle class="pulse p3" r="4"><animateMotion dur="2.4s" begin="1.2s" repeatCount="indefinite" path="M240 176L384 268" /></circle>
            <circle class="pulse p4" r="4"><animateMotion dur="2.4s" begin="1.8s" repeatCount="indefinite" path="M240 176L96 268" /></circle>
          </g>
          <g class="core">
            <rect class="core-card" x="182" y="128" width="116" height="96" rx="14" />
            <rect class="core-top" x="182" y="128" width="116" height="26" rx="14" /><rect class="core-top" x="182" y="141" width="116" height="13" />
            <path class="spark" d="M240 166l5 12 12 5-12 5-5 12-5-12-12-5 12-5z" />
            <path class="core-line" d="M204 212h72" />
          </g>
          @for (person of people; track person.x) {
            <g class="person">
              <circle class="halo" [attr.cx]="person.x" [attr.cy]="person.y" r="30" />
              <circle class="face" [attr.cx]="person.x" [attr.cy]="person.y" r="24" />
              <circle class="head" [attr.cx]="person.x" [attr.cy]="person.y - 6" r="7" />
              <path class="body" [attr.d]="'M' + (person.x - 12) + ' ' + (person.y + 14) + 'a12 10 0 0 1 24 0'" />
              <g class="tick" [style.animation-delay]="person.delay">
                <circle [attr.cx]="person.x + 18" [attr.cy]="person.y - 18" r="9" />
                <path [attr.d]="'M' + (person.x + 14) + ' ' + (person.y - 18) + 'l3 3 5-6'" />
              </g>
            </g>
          }
        </svg>
      }
      @default {
        <svg viewBox="0 0 480 352" role="img" aria-label="Finished pages with their quality report">
          <g class="glow"><circle cx="190" cy="186" r="130" /></g>
          <g class="stack">
            <g transform="rotate(-9 190 190)"><rect class="sheet back" x="110" y="60" width="160" height="220" rx="6" /></g>
            <g transform="rotate(-3 190 190)"><rect class="sheet mid" x="110" y="60" width="160" height="220" rx="6" /></g>
            <g class="front">
              <rect class="sheet" x="112" y="62" width="160" height="220" rx="6" />
              <path class="t" d="M130 90h70" /><path class="l" d="M130 108h120M130 120h104" />
              <rect class="pick" x="130" y="138" width="54" height="40" rx="5" /><rect class="pick" x="196" y="138" width="54" height="40" rx="5" />
              <rect class="box" x="130" y="194" width="120" height="14" rx="3" />
              <rect class="box" x="130" y="216" width="120" height="14" rx="3" />
              <rect class="go" x="130" y="244" width="58" height="20" rx="10" />
            </g>
          </g>
          <g class="report">
            <rect class="card" x="262" y="112" width="176" height="150" rx="14" />
            <circle class="ring-bg" cx="306" cy="160" r="24" />
            <circle class="ring" cx="306" cy="160" r="24" />
            <text class="score" x="306" y="165">96%</text>
            <path class="cl" d="M344 152h70M344 166h52" />
            @for (row of checks; track row) {
              <g class="check" [style.animation-delay]="row * 0.25 + 's'">
                <circle [attr.cx]="288" [attr.cy]="206 + row * 22" r="7" />
                <path [attr.d]="'M284.5 ' + (206 + row * 22) + 'l2.5 2.5 4-5'" />
                <path class="cl" [attr.d]="'M304 ' + (206 + row * 22) + 'h' + (110 - row * 22)" />
              </g>
            }
          </g>
          <g class="chip"><rect x="86" y="292" width="132" height="30" rx="15" /><text x="152" y="312">12 pages ready</text></g>
        </svg>
      }
    }`,
  styles: `
    :host { display: block; }
    svg { display: block; width: 100%; height: auto; overflow: visible; }
    path { fill: none; }
    text { font-family: var(--font-display, inherit); font-weight: 700; text-anchor: middle; }

    /* sign-in */
    .glow circle { fill: var(--teal-400); opacity: .22; filter: blur(30px); }
    .sheet { fill: var(--white); }
    .sheet.back { fill: var(--teal-300); }
    .sheet.mid { fill: var(--teal-200); }
    .stack { animation: float 7s ease-in-out infinite; transform-origin: 190px 190px; }
    .t { stroke: var(--ink-900); stroke-width: 8; stroke-linecap: round; }
    .l { stroke: var(--slate-300); stroke-width: 5; stroke-linecap: round; }
    .pick { fill: var(--teal-100); stroke: var(--teal-400); stroke-width: 2; }
    .box { fill: var(--teal-50); stroke: var(--primary); stroke-width: 1.5; }
    .go { fill: var(--primary); }
    .report { animation: float 7s ease-in-out -3.5s infinite; }
    .card { fill: var(--white); filter: drop-shadow(0 16px 26px rgb(var(--shadow-color) / .4)); }
    .ring-bg { fill: none; stroke: var(--slate-200); stroke-width: 6; }
    .ring { fill: none; stroke: var(--primary); stroke-width: 6; stroke-linecap: round; stroke-dasharray: 150.8; stroke-dashoffset: 150.8;
            transform: rotate(-90deg); transform-origin: 306px 160px; animation: fill 6s ease-out infinite; }
    .score { font-size: 13px; fill: var(--ink-900); }
    .cl { stroke: var(--slate-300); stroke-width: 6; stroke-linecap: round; }
    .check circle { fill: var(--primary); }
    .check > path:first-of-type { stroke: var(--white); stroke-width: 2; stroke-linecap: round; stroke-linejoin: round; }
    .check { animation: appear 6s ease-out infinite both; }
    .chip rect { fill: var(--on-ink-fill); stroke: var(--on-ink-line); }
    .chip text { text-transform: none; font-size: 13px; fill: var(--white); font-weight: 600; }

    /* sign-up */
    .orbit circle { fill: none; stroke: var(--on-ink-line); stroke-dasharray: 3 7; }
    .links path { stroke: var(--teal-400); stroke-width: 2; }
    .pulse { fill: var(--accent); }
    .core { animation: breathe 4s ease-in-out infinite; transform-origin: 240px 176px; }
    .core-card { fill: var(--white); filter: drop-shadow(0 18px 28px rgb(var(--shadow-color) / .5)); }
    .core-top { fill: var(--teal-400); }
    .spark { fill: var(--primary); }
    .core-line { stroke: var(--slate-300); stroke-width: 6; stroke-linecap: round; }
    .halo { fill: var(--teal-400); opacity: .2; }
    .face { fill: var(--teal-100); stroke: var(--white); stroke-width: 3; }
    .head { fill: var(--primary); }
    .body { fill: var(--primary); }
    .tick { animation: appear 4.8s ease-out infinite both; }
    .tick circle { fill: var(--primary); stroke: var(--white); stroke-width: 2; }
    .tick path { stroke: var(--white); stroke-width: 2; stroke-linecap: round; stroke-linejoin: round; }

    @keyframes float { 0%, 100% { transform: translateY(0); } 50% { transform: translateY(-8px); } }
    @keyframes breathe { 0%, 100% { transform: scale(1); } 50% { transform: scale(1.04); } }
    @keyframes fill { 0% { stroke-dashoffset: 150.8; } 30%, 90% { stroke-dashoffset: 6; } 100% { stroke-dashoffset: 150.8; } }
    @keyframes appear { 0%, 20% { opacity: 0; transform: scale(.6); } 30%, 90% { opacity: 1; transform: none; } 100% { opacity: 0; } }
    .check, .tick { transform-box: fill-box; transform-origin: center; }
    @media (prefers-reduced-motion: reduce) {
      .stack, .report, .core, .check, .tick { animation: none; }
      .ring { animation: none; stroke-dashoffset: 6; }
      .pulses { display: none; }
    }`,
})
export class PageArtComponent {
  readonly scene = input<PageArtScene>('sign-in');
  /** Rows of the quality report. */
  readonly checks = [0, 1];
  /** Team members around the model, each lighting up in turn. */
  readonly people = [
    { x: 96, y: 84, delay: '0s' },
    { x: 384, y: 84, delay: '.6s' },
    { x: 384, y: 268, delay: '1.2s' },
    { x: 96, y: 268, delay: '1.8s' },
  ];
}
