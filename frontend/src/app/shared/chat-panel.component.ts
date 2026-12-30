import { ChangeDetectionStrategy, Component, ElementRef, effect, inject, input, output, signal, viewChild } from '@angular/core';
import { FormsModule } from '@angular/forms';

import { ApiError, ApiService } from '../core/api.service';
import { ChatReply, PdfElement } from '../core/models';
import { IconComponent } from './icon.component';

export const MAX_MESSAGE = 1000;
/** What the assistant can do, with example requests (clicking one puts it in the message box). */
const EXAMPLES: { title: string; examples: string[] }[] = [
  { title: 'Buttons and text boxes', examples: ['Change the colour of the second button to blue', 'Make the first text box bigger', 'Move the first text box slightly to the right',
                                                'Remove all buttons from page 2', 'Make the first button open page 3'] },
  { title: 'Text', examples: ['Make the title bold', 'Change the font size of the title to 30', 'Change “James” to “Emma”', 'Highlight “Summary” in yellow', 'Remove the text “Draft”',
                              'Write “Name:” at the top'] },
  { title: 'Interactive', examples: ['Put text boxes on the answer lines', 'Zoom in on the title', 'Link “Contents” to page 3'] },
  { title: 'Pages', examples: ['Add page numbers', 'Add a watermark saying “DRAFT”', 'Move page 3 to the beginning', 'Rotate page 2', 'Delete page 4'] },
  { title: 'Ask', examples: ['How many text boxes are on this page?', 'Which page has the word “Summary”?', 'What is this page about?'] },
];
const SUGGESTIONS = ['Make the title bold', 'Put text boxes on the answer lines', 'What is this page about?'];

interface ChatMessage { role: 'user' | 'ai'; text: string; tone?: 'ok' | 'error' }

/** Corrects a PDF by plain requests. The PDF itself belongs to the workspace around it, which is told when it changed. */
@Component({
  selector: 'app-chat-panel',
  imports: [FormsModule, IconComponent],
  changeDetection: ChangeDetectionStrategy.OnPush,
  styleUrl: '../pages/apply.page.scss',
  styles: `:host { display: flex; flex-direction: column; gap: 10px; flex: 1; min-height: 0; } :host([hidden]) { display: none; } .bubble { white-space: pre-line; overflow-wrap: anywhere; }`,
  template: `
    <div class="chat-log" #log aria-live="polite">
      @for (m of messages(); track $index; let last = $last) {
        <div class="bubble" [class.user]="m.role === 'user'" [class.ai]="m.role === 'ai'" [class.ok]="m.tone === 'ok'" [class.error]="m.tone === 'error'">{{ m.text }}
          @if (last && m.tone === 'ok' && canUndo()) { <button class="btn ghost sm bubble-action" (click)="undone.emit()" [disabled]="busy()"><app-icon name="undo" [size]="16" /> Undo</button> }
        </div>
      } @empty {
        <div class="chat-empty"><strong>Say what to change</strong>
          <span class="muted small">For example “make the second button blue” or “move it a little to the right”. Changes appear in the PDF straight away.</span></div>
      }
      @if (asking()) { <div class="bubble ai thinking"><span class="typing" aria-hidden="true"><i></i><i></i><i></i></span> Working on page {{ page() + 1 }}</div> }
    </div>
    @if (showExamples()) {
      <div class="capabilities">
        @for (g of groups; track g.title) {
          <div><span class="cap-title">{{ g.title }}</span><div class="cap-chips">@for (e of g.examples; track e) { <button class="chip" (click)="use(e)">{{ e }}</button> }</div></div>
        }
      </div>
    } @else if (!asking() && !messages().length) {
      <div class="suggestions" aria-label="Suggested requests">@for (s of suggestions; track s) { <button class="chip" (click)="use(s)">{{ s }}</button> }</div>
    }
    @if (selected(); as e) {
      <span class="about">About the selected {{ nameOf(e) }} <button (click)="forgotten.emit()" aria-label="Forget the selected element"><app-icon name="close" [size]="14" /></button></span>
    }
    <div class="composer">
      <textarea [ngModel]="text()" (ngModelChange)="text.set($event)" [maxlength]="maxLength" rows="2" (keydown.enter)="onEnter($event)"
                placeholder="Say what to change, or ask about this page" aria-label="Message for the PDF assistant"></textarea>
      <button class="send" [class.is-busy]="asking()" (click)="send()" [disabled]="asking() || busy() || !text().trim()" aria-label="Send">@if (!asking()) { <app-icon name="send" /> }</button>
    </div>
    <button class="btn ghost sm start" (click)="showExamples.set(!showExamples())" [attr.aria-expanded]="showExamples()">{{ showExamples() ? 'Hide examples' : 'Show examples' }}</button>`,
})
export class ChatPanelComponent {
  private readonly api = inject(ApiService);
  private readonly log = viewChild<ElementRef<HTMLElement>>('log');
  readonly documentId = input.required<string>();
  readonly page = input.required<number>();
  readonly selected = input<PdfElement | null>(null);
  readonly busy = input(false);
  readonly canUndo = input(false);
  /** The PDF was changed, or the answer is about another page. */
  readonly answered = output<ChatReply>();
  readonly asked = output<boolean>();
  readonly undone = output<void>();
  readonly forgotten = output<void>();

  readonly groups = EXAMPLES;
  readonly suggestions = SUGGESTIONS;
  readonly maxLength = MAX_MESSAGE;
  readonly messages = signal<ChatMessage[]>([]);
  readonly text = signal('');
  readonly asking = signal(false);
  readonly showExamples = signal(false);

  constructor() {
    effect(() => {
      this.messages(); this.asking();
      const element = this.log()?.nativeElement;
      if (element) setTimeout(() => { element.scrollTop = element.scrollHeight; });
    });
    effect(() => { this.documentId(); this.messages.set([]); });
  }

  nameOf(e: PdfElement): string {
    if (e.kind !== 'field') return e.kind === 'image' ? 'picture' : e.kind;
    return e.fields.some((f) => f.name === 'hover') ? 'button' : 'text box';
  }

  /** Puts an example in the message box to adapt; nothing is sent, so nothing changes by accident. */
  use(example: string): void { this.text.set(example); this.showExamples.set(false); }

  onEnter(event: Event): void {
    if ((event as KeyboardEvent).shiftKey) return;
    event.preventDefault();
    this.send();
  }

  send(): void {
    const text = this.text().trim();
    if (!text || this.asking() || this.busy()) return;
    const id = this.documentId();
    this.text.set('');
    this.add({ role: 'user', text });
    this.setAsking(true);
    this.api.chat(id, text, this.page(), this.selected()?.id ?? null).subscribe({
      next: (reply) => {
        this.setAsking(false);
        if (this.documentId() !== id) return;
        this.add({ role: 'ai', text: reply.message, tone: reply.applied ? 'ok' : undefined });
        this.answered.emit(reply);
      },
      error: (e: ApiError) => {
        this.setAsking(false);
        this.add({ role: 'ai', text: e.message, tone: 'error' });
        this.text.set(text);
      },
    });
  }

  private setAsking(value: boolean): void { this.asking.set(value); this.asked.emit(value); }
  private add(message: ChatMessage): void { this.messages.update((list) => [...list, message]); }
}
