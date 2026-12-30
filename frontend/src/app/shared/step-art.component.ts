import { ChangeDetectionStrategy, Component, input } from '@angular/core';

export type StepArtScene = 'compare' | 'learn' | 'process';

/** The three pictures of how the application works: compare a pair, learn its pattern, finish new documents. */
@Component({
  selector: 'app-step-art',
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    @switch (scene()) {
      @case ('compare') {
        <svg class="compare" viewBox="0 0 340 210" role="img" aria-label="A plain page beside the same page with text boxes added">
          <circle class="blob" cx="262" cy="46" r="74" /><circle class="blob b" cx="54" cy="190" r="58" />
          <g transform="rotate(-5 100 108)"><rect class="shade" x="44" y="30" width="112" height="152" rx="12" /><rect class="sheet" x="38" y="22" width="112" height="152" rx="11" />
            <path class="t" d="M54 44h54" /><path class="s" d="M54 72h34M54 106h26M54 140h38" /><path class="l" d="M54 88h78M54 122h64M54 156h72" /></g>
          <g transform="rotate(4 240 104)"><rect class="shade" x="190" y="28" width="118" height="160" rx="12" /><rect class="sheet" x="184" y="20" width="118" height="160" rx="11" />
            <path class="t" d="M200 42h56" /><path class="s" d="M200 70h34M200 104h26M200 138h38" /><path class="l" d="M200 87h84M200 121h70M200 155h78" />
            <rect class="box" x="246" y="61" width="42" height="17" rx="4" /><rect class="box" x="246" y="95" width="42" height="17" rx="4" /><rect class="box" x="246" y="129" width="42" height="17" rx="4" /></g>
          <circle class="hub" cx="168" cy="104" r="21" /><path class="arrows" d="M159 98h17l-5-5M177 110h-17l5 5" />
        </svg>
      }
      @case ('learn') {
        <svg class="learn" viewBox="0 0 340 210" role="img" aria-label="Patterns rising from an open book and connecting to each other">
          <circle class="blob" cx="170" cy="84" r="86" />
          <ellipse class="shade" cx="170" cy="190" rx="122" ry="9" />
          <path class="cover" d="M50 134q62-19 120 5 58-24 120-5v48q-62-17-120 7-58-24-120-7z" />
          <path class="leaf" d="M60 124q58-17 110 7v50q-52-23-110-7zM280 124q-58-17-110 7v50q52-23 110-7z" /><path class="l" d="M78 138q42-7 76 7M78 153q42-7 76 7M186 145q34-14 76-7M186 160q34-14 76-7" />
          <path class="links" d="M88 74L170 44 252 74M170 44v66M88 74l82 36 82-36" />
          <g class="card c1"><rect x="56" y="56" width="66" height="38" rx="10" /><path class="s" d="M68 75h16" /><rect class="box" x="92" y="67" width="20" height="15" rx="4" /></g>
          <g class="card c2"><rect x="137" y="22" width="66" height="38" rx="10" /><path class="t" d="M150 36h34" /><path class="l" d="M150 48h40" /></g>
          <g class="card c3"><rect x="218" y="56" width="66" height="38" rx="10" /><rect class="tickbox" x="229" y="67" width="15" height="15" rx="4" /><path class="s" d="M254 75h18" /></g>
          <circle class="core" cx="170" cy="106" r="13" /><path class="tick" d="M164 106l4.500 4.500 8-9" />
        </svg>
      }
      @default {
        <svg class="process" viewBox="0 0 340 210" role="img" aria-label="New documents being completed on a laptop">
          <circle class="blob" cx="80" cy="56" r="68" /><circle class="blob b" cx="288" cy="150" r="60" />
          <ellipse class="shade" cx="170" cy="192" rx="140" ry="8" /><rect class="frame" x="58" y="20" width="224" height="150" rx="14" /><rect class="screen" x="68" y="30" width="204" height="130" rx="7" />
          <path class="base" d="M34 170h272l-10 14a10 10 0 0 1-8 4H52a10 10 0 0 1-8-4z" />
          @for (x of [82, 143, 204]; track x; let i = $index) {
            <g class="page" [style.animation-delay.s]="i * 0.5">
              <rect class="sheet" [attr.x]="x" y="46" width="52" height="82" rx="6" /><path class="t" [attr.d]="'M' + (x + 9) + ' 59h22'" />
              <path class="s" [attr.d]="'M' + (x + 9) + ' 76h11M' + (x + 9) + ' 94h8M' + (x + 9) + ' 112h12'" />
              <g class="fill" [style.animation-delay.s]="i * 0.9">@for (y of [70, 88, 106]; track y) { <rect class="box" [attr.x]="x + 26" [attr.y]="y" width="18" height="11" rx="3" /> }</g>
              <g class="seal" [style.animation-delay.s]="i * 0.9 + 0.35"><circle [attr.cx]="x + 26" cy="140" r="9" /><path class="tick" [attr.d]="'M' + (x + 22) + ' 140l3 3 5.500-6'" /></g>
            </g>
          }
        </svg>
      }
    }`,
  styles: `
    :host { display: block; } svg { display: block; width: 100%; height: auto; border-radius: var(--radius-lg); }
    path { fill: none; stroke-linecap: round; stroke-linejoin: round; }
    svg { background: var(--teal-100); }
    .blob { fill: var(--teal-200); opacity: .6; } .blob.b { opacity: .4; }
    .sheet, .leaf { fill: var(--white); } .shade { fill: var(--ink-900); opacity: .1; }
    .t { stroke: var(--ink-900); stroke-width: 7; } .s { stroke: var(--teal-400); stroke-width: 6; } .l { stroke: var(--slate-300); stroke-width: 5; } .process .t, .process .s { stroke-width: 5; }
    .box { fill: var(--teal-100); stroke: var(--primary); stroke-width: 2; } .tickbox { fill: var(--gold); stroke: var(--gold); stroke-width: 2; }
    .hub, .core, .seal circle { fill: var(--primary); } .hub { stroke: var(--white); stroke-width: 5; } .arrows, .tick { stroke: var(--white); stroke-width: 2.600; }
    .compare .box { transform-box: fill-box; transform-origin: left; animation: grow 7s var(--ease) infinite; } .compare .box:nth-of-type(4) { animation-delay: .35s; } .compare .box:nth-of-type(5) { animation-delay: .7s; }
    .cover { fill: var(--teal-800); } .leaf { stroke: var(--teal-200); stroke-width: 1.500; } .links { stroke: var(--primary); stroke-width: 2; stroke-dasharray: 3 7; animation: run 1.600s linear infinite; }
    .card > rect:first-child { fill: var(--white); stroke: var(--teal-200); stroke-width: 1.500; } .card { animation: lift 5s ease-in-out infinite; } .c2 { animation-delay: -1.700s; } .c3 { animation-delay: -3.300s; }
    .core { stroke: var(--white); stroke-width: 4; }
    .frame { fill: var(--ink-900); } .screen { fill: var(--teal-50); } .base { fill: var(--teal-300); }
    .page { animation: lift 5s ease-in-out infinite; } .fill { transform-box: fill-box; transform-origin: left; animation: grow 7s var(--ease) infinite; } .seal { transform-box: fill-box; transform-origin: center; animation: grow 7s var(--ease) infinite; }
    @keyframes grow { 0%, 10% { opacity: 0; transform: scale(.2); } 20%, 92% { opacity: 1; transform: none; } 100% { opacity: 0; } }
    @keyframes lift { 0%, 100% { transform: translateY(0); } 50% { transform: translateY(-5px); } }
    @keyframes run { to { stroke-dashoffset: -20; } }
    @media (prefers-reduced-motion: reduce) { * { animation: none !important; } }`,
})
export class StepArtComponent {
  readonly scene = input.required<StepArtScene>();
}
