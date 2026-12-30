import { ChangeDetectionStrategy, Component, computed, effect, inject, input, output, signal, untracked } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { RouterLink } from '@angular/router';
import { Observable } from 'rxjs';

import { ApiError, ApiService, Notes, ToolOptions } from '../core/api.service';
import { ButtonTarget, Targets, readTargets, targetAt } from '../core/button-targets';
import { Addition, Draft, DraftStep, draftBox, latest, placed, withAddition, withDraft, withDrafts, withoutAddition } from '../core/drafts';
import { LinkedPage, linkedPage, updatedText } from '../core/linked-page';
import { isButton, lookColor } from '../core/looks';
import { Box, ChatReply, PdfDocument, PdfElement, Size, Step } from '../core/models';
import { Removal, removalOf } from '../core/removal';
import { SessionStore } from '../core/session.store';
import { TOOLS, Tool } from '../core/tools';
import { ElementInspectorComponent } from './element-inspector.component';
import { ChatPanelComponent } from './chat-panel.component';
import { IconComponent } from './icon.component';
import { LinkedPageComponent } from './linked-page.component';
import { ModalComponent } from './modal.component';
import { DrawnBox, Highlight, MovedBox, PageViewerComponent } from './page-viewer.component';
import { ToolAnswer, ToolDialogComponent } from './tool-dialog.component';
import { ValueComponent } from './ui';

const NOTICE_MS = 5000;
const APPLY_FIRST = 'Some changes are not applied yet. Click “Apply All Changes” or “Discard” first.';
const LAST_PAGE = 'At least one page has to stay in the PDF.';
const SAME_AREA_PT = 12;
const NOT_ON_PAGE = ['page', 'document'];
/** Drawn, and complete without a question: the options can be changed later. */
const WITHOUT_DIALOG = ['enlarge'];
/** One line in the list of what waits to be applied. */
interface Waiting { key: number; page: number; text: string }
/** What the user has to confirm: an element that takes pages or buttons along. */
interface Question { removal: Removal; text: string }
const areaOf = ([x0, y0, x1, y1]: Box) => (x1 - x0) * (y1 - y0);

/** Look at a PDF beside its original, and correct it: select elements, draw new ones, change pages. */
@Component({
  selector: 'app-workspace',
  imports: [FormsModule, RouterLink, ChatPanelComponent, ElementInspectorComponent, IconComponent, LinkedPageComponent, ModalComponent, PageViewerComponent, ToolDialogComponent, ValueComponent],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { '(window:beforeunload)': 'pendingCount() && $event.preventDefault()' },
  styleUrl: '../pages/apply.page.scss',
  template: `
    @if (error()) { <div class="alert danger" role="alert">{{ error() }}</div> }
    @if (doc(); as d) {
      <header class="result-bar">
        <div class="min0"><strong class="ellipsis result-name" [title]="d.info.name">{{ d.info.name }}</strong>
          <span class="muted small">{{ d.sizes.length }} page{{ d.sizes.length === 1 ? '' : 's' }}, {{ editCount() }} correction{{ editCount() === 1 ? '' : 's' }}{{ editCount() ? ', saved' : '' }}</span></div>
        <div class="result-actions">
          <button class="btn ghost" (click)="isFree() && closed.emit()"><app-icon name="plus" [size]="18" /> New PDF</button>
          <button class="btn ghost" (click)="undo()" [disabled]="busy() || !(editCount() || draftSteps().length)"><app-icon name="undo" [size]="18" /> Undo</button>
          @if (canSend()) { <button class="btn" (click)="startSending()" [disabled]="busy() || isSent()" [title]="isAdmin() ? 'Use this PDF as a sample for the model' : 'Ask your administrator to train the model with this PDF'"><app-icon name="send" [size]="18" /> {{ sendLabel() }}</button> }
          <a class="btn primary" [href]="api.downloadUrl(d.info.id)" (click)="isFree() || $event.preventDefault()"><app-icon name="download" [size]="18" /> Download</a>
        </div>
      </header>
      @if (notice()) { <div class="alert ok flash" role="status" animate.leave="is-leaving">{{ notice() }}</div> }
      @if (isSent() && isAdmin()) { <div class="alert ok" role="status">This PDF is now a sample of its model. <a routerLink="/train" [queryParams]="{ model: sentTo() }">Open Training</a> and press Train, so that the model learns from it.</div> }
      @if (remarks().length) {
        <details class="alert warn" [open]="isSomethingUndone()"><summary>{{ remarks().length === 1 ? '1 note' : remarks().length + ' notes' }} about this result</summary>@for (n of remarks(); track $index) { <div>{{ n }}</div> }</details>
      }
      @for (n of notes(); track $index) { <div class="alert warn">{{ n }}</div> }

      <div class="workspace">
        <aside class="dock" role="toolbar" aria-label="PDF tools" [attr.inert]="busy() ? '' : null">
          <button class="dock-tool" [class.active]="isSelecting() && !tool()" [attr.aria-pressed]="isSelecting() && !tool()" title="Click an element to change, move or resize it" (click)="point(true)"><app-icon name="select" /><span>Select</span></button>
          <button class="dock-tool" [class.active]="!isSelecting() && !tool()" [attr.aria-pressed]="!isSelecting() && !tool()" title="Click a button to open its page, as a reader would" (click)="point(false)"><app-icon name="open" /><span>Try out</span></button>
          <hr />
          @for (t of visibleTools(); track t.kind) {
            <button class="dock-tool" [class.active]="tool() === t" [attr.aria-pressed]="tool() === t" [title]="t.hint" (click)="choose(t)"><app-icon [name]="t.icon" /><span>{{ t.label }}</span></button>
          }
          <button class="dock-tool" [class.danger-text]="!isPageRemoved()" [title]="isPageRemoved() ? 'Keep this page after all' : 'Remove this page when the changes are applied'" (click)="togglePage()"><app-icon [name]="isPageRemoved() ? 'undo' : 'trash'" /><span>{{ isPageRemoved() ? 'Keep page' : 'Remove page' }}</span></button>
          @if (showAll()) {
            <button class="dock-tool" title="Size, rotation and background of this page" (click)="inspect('page')"><app-icon name="size" /><span>Page setup</span></button>
            <button class="dock-tool" title="Title, author, subject and keywords" (click)="inspect('document')"><app-icon name="info" /><span>PDF details</span></button>
          }
          <button class="dock-tool" (click)="showAll.set(!showAll())" [attr.aria-expanded]="showAll()"><app-icon [name]="showAll() ? 'close' : 'plus'" /><span>{{ showAll() ? 'Fewer' : 'More' }}</span></button>
        </aside>

        <section class="canvas">
          @if (tool()?.draw && !drawnBox()) { <div class="draw-hint" role="status">{{ tool()!.hint }}.</div> }
          <div class="row preview-bar between">
            <div class="row gap pending" role="status">
              <button class="btn primary sm" [class.is-busy]="busy() && !!pendingCount()" [disabled]="busy() || !pendingCount()" (click)="applyDrafts()"><app-icon name="check" [size]="16" /> Apply All Changes</button>
              <button class="btn ghost sm" [disabled]="busy() || !pendingCount()" (click)="discard()">Discard</button>
              <span class="muted small">{{ pendingText() }}</span>
            </div>
            <label class="row gap small"><input type="checkbox" [checked]="showOriginal()" (change)="showOriginal.set(!showOriginal())" /> Show original or linked page beside the result</label>
          </div>
          <div class="grid preview-grid" [class.single]="!showOriginal()" [style.--before]="widths()[0] + 'fr'" [style.--after]="widths()[1] + 'fr'">
            @if (showOriginal() && linked(); as link) { <app-page-viewer [title]="link.title" [working]="working()" [sizes]="d.sizes" [picture]="picture()" [page]="link.page" [canTurn]="false" [highlights]="linkedArea()" /> }
            @else if (showOriginal()) { <app-page-viewer title="Original" [sizes]="originalSizes()" [picture]="originalPicture" [page]="originalPage()" (pageChange)="page.set($event)" /> }
            <app-page-viewer [title]="steps() ? 'Processed' : 'Edited'" [sizes]="d.sizes" [picture]="picture()" [(page)]="page" [highlights]="highlights()" [selectMode]="isSelecting()"
                             [drawMode]="!!tool()?.draw && !drawnBox()" [editBusy]="busy()" [working]="working()" [stamp]="isPageRemoved() ? 'This page is removed when you click “Apply All Changes”' : null"
                             (picked)="pick($event)" (drawn)="placeDrawn($event)" (moved)="move($event)" (removed)="removeKey($event)" />
          </div>
        </section>

        <aside class="assistant" aria-label="Chat, changes and properties">
          <div class="segmented" role="tablist">
            <button role="tab" [attr.aria-selected]="tab() === 'chat'" [class.active]="tab() === 'chat'" (click)="tab.set('chat')"><app-icon name="chat" [size]="17" /> Chat</button>
            <button role="tab" [attr.aria-selected]="tab() === 'changes'" [class.active]="tab() === 'changes'" (click)="tab.set('changes')"><app-icon name="review" [size]="17" /> Changes</button>
            <button role="tab" [attr.aria-selected]="tab() === 'properties'" [class.active]="tab() === 'properties'" (click)="tab.set('properties')"><app-icon name="edit" [size]="17" /> Properties</button>
          </div>
          <app-chat-panel [hidden]="tab() !== 'chat'" [documentId]="d.info.id" [page]="page()" [selected]="selected()" [busy]="busy() || pendingCount() > 0" [canUndo]="editCount() > 0"
                          (asked)="busy.set($event)" (answered)="useReply($event)" (undone)="undo()" (forgotten)="selectedId.set(null)" />
          @if (tab() === 'chat') { @if (pendingCount()) { <div class="alert warn">Apply or discard your changes before you use the chat.</div> } } @else if (tab() === 'properties') {
            @if (linked(); as link) { <app-linked-page [link]="link" [picture]="showOriginal() ? null : picture()(link.page)" (opened)="open($event)" /> }
            @if (addition(); as a) {
              <section class="stack tight">
                <div class="row between"><h2 class="min0">New: {{ a.tool.label }}</h2><button class="btn ghost sm" (click)="selectedId.set(null)" aria-label="Close properties"><app-icon name="close" [size]="17" /></button></div>
                <p class="muted small">@if (a.tool.kind === 'enlarge') { This area gets a Zoom Button and an enlarged page. }
                  Drag it to move it, or drag its edges and corners to resize it. It is made when you click “Apply All Changes”.</p>
                <div class="row gap">
                  @if (a.tool.fields.length) { <button type="button" class="btn sm" [disabled]="busy()" (click)="changing.set(a)"><app-icon name="edit" [size]="16" /> Options</button> }
                  <button type="button" class="btn ghost sm danger-text" [disabled]="busy()" (click)="takeBack(a.id)"><app-icon name="trash" [size]="16" /> Remove</button>
                </div>
              </section>
            }
            @else if (selected(); as e) { <app-element-inspector [attr.inert]="busy() ? '' : null" [element]="e" [draft]="drafts().get(e.id)" [canApply]="pendingCount() > 0" [busy]="busy()" (closed)="selectedId.set(null)" (drafted)="draft(e, $event)" (applied)="applyDrafts()" /> }
            @else { <div class="chat-empty"><strong>Select an element</strong><span class="muted small">Click text, a picture, a text box or a button on the page. Drag it to move it, or use its corners to resize it. The PDF changes when you click “Apply All Changes”.</span></div> }
          } @else {
          @if (waiting().length) {
            <section class="waiting" aria-label="Changes that are not applied yet">
              <strong>Waiting for “Apply All Changes”</strong>
              <ul class="change-list">
                @for (w of waiting(); track w.key) {
                  <li class="row between"><button (click)="show(w)"><span class="min0">{{ w.text }}</span><small class="muted">page {{ w.page + 1 }}</small></button>
                    <button class="btn ghost sm" [disabled]="busy()" [attr.aria-label]="'Take back: ' + w.text" title="Take back" (click)="takeBack(w.key)"><app-icon name="undo" [size]="16" /></button></li>
                }
              </ul>
            </section>
          }
          @if (steps()?.length) {
            <ul class="change-list">
              @for (s of steps(); track $index) {
                <li><button (click)="page.set(s.page)"><span class="min0"><strong>{{ s.property }}</strong><br /><span class="small">{{ s.element }}</span><br />
                  <span class="muted small">@if (s.before) { <app-value [value]="s.before" [isColor]="s.is_color" /> → } <app-value [value]="s.after" [isColor]="s.is_color" /></span></span>
                  <small class="muted">page {{ s.page + 1 }}</small></button></li>
              }
            </ul>
          } @else if (!waiting().length) { <div class="chat-empty"><strong>{{ steps() ? 'No list of changes' : 'Edit by hand' }}</strong><span class="muted small">Pick a tool on the left and draw on the page, or select an element to change it. Every step can be undone.</span></div> }
          }
        </aside>
      </div>

      @if (isSending()) {
        <app-modal [heading]="isAdmin() ? 'Save and add to training' : 'Save and send for training'" (closed)="isSending.set(false)">
          <form class="stack" (ngSubmit)="send(d.info.id)">
            <p class="muted">@if (isAdmin()) { This PDF {{ withEdits() }} becomes a sample. The model learns from it the next time you train it. }
              @else { Your administrator gets this PDF {{ withEdits() }}, and decides whether the model is trained with it. }</p>
            @if (!editCount()) { <p class="small">You have not corrected anything. Look through every page first: the model learns this result as right, mistakes included.</p> }
            <label class="field">{{ editCount() ? 'What did you correct? (optional)' : 'Note (optional)' }}<textarea rows="3" name="note" [ngModel]="note()" (ngModelChange)="note.set($event)" maxlength="1000"></textarea></label>
            @if (sendError()) { <div class="alert danger" role="alert">{{ sendError() }}</div> }
            <button class="btn primary" [class.is-busy]="busy()" [disabled]="busy()">{{ isAdmin() ? 'Add' : 'Send' }}</button>
          </form>
        </app-modal>
      }
      @if (question(); as q) {
        <app-modal heading="Remove" (closed)="question.set(null)">
          <div class="stack"><p>{{ q.text }}</p>
            <div class="row gap end"><button type="button" class="btn" (click)="question.set(null)">Cancel</button><button type="button" class="btn danger" (click)="confirmRemoval(q)">Remove</button></div></div>
        </app-modal>
      }
      @if (changing(); as a) { <app-tool-dialog [tool]="a.tool" [start]="a.options" [startFile]="a.file" (closed)="changing.set(null)" (confirmed)="change(a, $event)" /> }
      @if (dialogTool(); as t) { <app-tool-dialog [tool]="t" [start]="dialogStart()" (closed)="closeDialog()" (confirmed)="use(t, $event)" /> }
    } @else if (!error()) { <div class="skeleton tall"></div> }`,
})
export class WorkspaceComponent {
  readonly api = inject(ApiService);
  private readonly session = inject(SessionStore);
  readonly documentId = input.required<string>();
  /** What a model changed; null for a PDF that was only opened for editing. */
  readonly steps = input<Step[] | null>(null);
  /** Page sizes of the PDF as it was uploaded. */
  readonly originalSizes = input.required<Size[]>();
  /** What the model could not do, or left alone on purpose. */
  readonly remarks = input<string[]>([]);
  /** Instructions that were not carried out are shown at once, not only after a click. */
  protected readonly isSomethingUndone = computed(() => this.remarks().some((remark) => remark.startsWith('Not done:')));
  readonly closed = output<void>();

  readonly doc = signal<PdfDocument | null>(null);
  readonly targets = signal<ButtonTarget[]>([]);
  readonly page = signal(0);
  readonly busy = signal(false);
  readonly error = signal<string | null>(null);
  readonly notice = signal<string | null>(null);
  readonly notes = signal<string[]>([]);
  /** What is being done with the PDF, shown over the page until the result is on the screen. */
  readonly working = signal<string | null>(null);
  /** Everything that waits for “Apply All Changes”: new values, removals, new things and changed pages. */
  readonly draftSteps = signal<DraftStep[]>([]);
  readonly pending = computed(() => latest(this.draftSteps()));
  readonly drafts = computed(() => this.pending().edits);
  readonly waiting = computed(() => this.listWaiting());
  readonly pendingCount = computed(() => this.waiting().length);
  readonly pendingText = computed(() => { const n = this.pendingCount(); return n ? `${n} change${n === 1 ? '' : 's'}, not applied yet` : 'No open changes'; });
  readonly question = signal<Question | null>(null);
  /** The new thing whose options are being changed. */
  readonly changing = signal<Addition | null>(null);
  private nextAddition = -1;
  /** The page to show after changes that remove pages before it. */
  private pageAfter: number | null = null;
  readonly isSelecting = signal(true);
  readonly tool = signal<Tool | null>(null);
  readonly drawnBox = signal<DrawnBox | null>(null);
  readonly selectedId = signal<number | null>(null);
  readonly tab = signal<'chat' | 'changes' | 'properties'>('chat');
  /** Something new that is selected; it has no element in the PDF yet. */
  readonly addition = computed(() => this.pending().additions.find((a) => a.id === this.selectedId()) ?? null);
  readonly isPageRemoved = computed(() => { const e = this.pageElement(this.page()); return !!e && this.drafts().get(e.id) === null; });
  readonly showAll = signal(false);
  readonly showOriginal = signal(true);
  readonly isSending = signal(false);
  /** The PDF as it is now was sent to the administrator. */
  readonly isSent = signal(false);
  readonly note = signal('');
  readonly sendError = signal<string | null>(null);
  /** The model that got this PDF as a sample. */
  readonly sentTo = signal<string | null>(null);
  readonly isAdmin = computed(() => this.session.isAdmin());
  /** Results of a model only: a PDF edited without one teaches no model anything. Users ask, administrators add it at once. */
  readonly canSend = computed(() => this.steps() !== null);
  readonly withEdits = computed(() => { const n = this.editCount(); return n ? `with your ${n} correction${n === 1 ? '' : 's'}` : 'as the model made it'; });
  readonly sendLabel = computed(() => (this.isAdmin() ? (this.isSent() ? 'Added to training' : 'Save and add to training') : this.isSent() ? 'Sent for training' : 'Save and send for training'));

  /** Version 0 is the uploaded PDF; for a processed one, version 1 is what the model made. */
  readonly firstVersion = computed(() => (this.steps() ? 1 : 0));
  readonly editCount = computed(() => Math.max(0, (this.doc()?.info.version ?? 0) - this.firstVersion()));
  readonly visibleTools = computed(() => TOOLS.filter((t) => t.primary || this.showAll()));
  readonly selected = computed(() => this.doc()?.elements.find((e) => e.id === this.selectedId()) ?? null);
  /** The page that belongs to the selection or to the page shown; it is drawn again with every change. */
  readonly linked = computed((): LinkedPage | null => {
    const doc = this.doc(), e = this.selected();
    return doc && linkedPage(doc, this.page(), e, e && isButton(e) ? targetAt(this.targets(), e.page, e.box) : null);
  });
  readonly linkedArea = computed((): Highlight[] => { const link = this.linked(); return link?.area ? [{ page: link.page, box: link.area, tone: 'change', label: 'Shown enlarged' }] : []; });
  readonly picture = computed(() => { const { id, version } = this.doc()!.info; return (n: number) => this.api.documentPageUrl(id, version, n); });
  readonly originalPicture = (n: number) => this.api.documentPageUrl(this.documentId(), 0, n);
  readonly originalPage = computed(() => Math.min(this.page(), Math.max(0, this.originalSizes().length - 1)));
  readonly widths = computed<Size>(() => [this.originalSizes()[this.originalPage()]?.[0] ?? 1, this.doc()?.sizes[this.page()]?.[0] ?? 1]);
  readonly highlights = computed<Highlight[]>(() => [...(this.doc()?.elements ?? [])
    .filter((e) => !NOT_ON_PAGE.includes(e.kind) && this.isShown(e))
    .sort((a, b) => areaOf(b.box) - areaOf(a.box))  // small boxes on top, so they can be reached
    .map((e) => this.highlightOf(e)), ...this.pending().additions.flatMap((a) => this.newHighlight(a)), ...this.drawnHighlight()]);
  readonly dialogTool = computed(() => { const tool = this.tool(); return tool && (!tool.draw || this.drawnBox()) ? tool : null; });
  readonly dialogStart = computed((): ToolOptions => {
    const tool = this.tool();
    const before = tool && !tool.draw ? this.pending().additions.find((a) => a.tool.kind === tool.kind)?.options : undefined;
    return before ?? (tool?.kind === 'order' ? { order: (this.doc()?.sizes ?? []).map((_, i) => i + 1).join(', ') } : {});
  });

  constructor() {
    effect(() => {
      const id = this.documentId();
      untracked(() => { this.doc.set(null); this.draftSteps.set([]); this.page.set(0); this.notes.set([]); this.isSent.set(false); this.reload(id, false); });
    });
    effect((onCleanup) => {
      if (this.notice()) {
        const timer = setTimeout(() => this.notice.set(null), NOTICE_MS);
        onCleanup(() => clearTimeout(timer));
      }
    });
  }

  private pageElement(page: number): PdfElement | undefined { return this.doc()?.elements.find((e) => e.kind === 'page' && e.page === page); }

  /** Something new, or a box just drawn, stays visible until it is part of the page. */
  private newHighlight({ id, tool, page, box }: Addition): Highlight[] {
    return box ? [{ page, box, key: id, tone: 'button', isPending: true, isSelected: id === this.selectedId(), canMove: true, canResize: true, tag: `New: ${tool.label}`, label: `New: ${tool.label}` }] : [];
  }
  private drawnHighlight(): Highlight[] {
    const drawn = this.drawnBox();
    return drawn ? [{ ...drawn, tone: 'button', isPending: true, tag: this.tool()?.label }] : [];
  }

  private listWaiting(): Waiting[] {
    const doc = this.doc(), { edits, additions } = this.pending();
    if (!doc) return [];
    const isGone = (id: number) => edits.get(id) === null;
    const zoomOf = (page: number) => doc.zooms?.find((z) => z.page === page);
    const list: Waiting[] = [];
    for (const [id, draft] of edits) {
      const e = doc.elements.find((x) => x.id === id);
      if (!e) continue;
      const opened = (doc.zooms ?? []).filter((z) => z.openers?.includes(id) && isGone(this.pageElement(z.page)?.id ?? 0));
      if (e.kind === 'page' && draft === null) {
        if (!zoomOf(e.page)?.openers?.some(isGone)) list.push({ key: id, page: e.page, text: `Remove page ${e.page + 1}` });     // otherwise named with its button
      } else if (draft === null && opened.length) list.push({ key: id, page: e.page, text: `Remove Zoom Button and enlarged page ${opened.map((z) => z.page + 1).join(', ')}` });
      else list.push({ key: id, page: e.page, text: `${draft === null ? 'Remove' : 'Change'} ${e.label}` });
    }
    return [...list, ...additions.map((a) => ({ key: a.id, page: a.page, text: a.tool.draw || a.tool.kind === 'blank' ? `New: ${a.tool.label}` : a.tool.label }))];
  }

  private isShown(e: PdfElement): boolean {
    return isButton(e) || e.kind === 'field' || this.isSelecting();
  }

  private highlightOf(e: PdfElement): Highlight {
    const has = (name: string) => e.fields.some((f) => f.name === name);
    const target = isButton(e) ? targetAt(this.targets(), e.page, e.box) : null;
    const draft = this.drafts().get(e.id), isRemoved = draft === null;
    return { page: e.page, box: draftBox(e, draft), isPending: draft !== undefined, isRemoved, key: e.id, target, isSelected: e.id === this.selectedId(), canMove: has('left') && !isRemoved, canResize: has('width') && has('height') && !isRemoved,
             tone: isButton(e) ? 'button' : e.kind === 'field' ? 'field' : 'plain', hoverColor: lookColor(e.fields.find((f) => f.name === 'hover')?.value),
             label: target === null ? e.label : `${e.label}, opens page ${target + 1}` };
  }

  /** `isEdited`: the PDF was just changed, so the pages that followed are named. */
  private reload(id: string, isEdited: boolean, near?: PdfElement, box?: Box, zoomed?: DrawnBox): void {
    this.api.document(id).subscribe({
      next: (doc) => {
        if (this.documentId() !== id) return;
        this.doc.set(doc);
        this.draftSteps.set([]);                              // the numbers of the elements are new
        this.busy.set(false);
        this.working.set(null);
        const updated = isEdited ? updatedText(doc.info.updated) : '';
        if (updated) this.notice.update((n) => `${n ?? 'Changed.'} ${updated}`);
        this.page.update((p) => Math.max(0, Math.min(this.pageAfter ?? p, doc.sizes.length - 1)));
        this.pageAfter = null;
        // Numbers of elements change with every edit; the edited one is found again by kind and place.
        this.selectedId.set(near ? closest(doc.elements, near, box ?? near.box) : null);
        if (zoomed) this.showZoom(doc, zoomed.box);
        readTargets(this.api.downloadUrl(id)).then((found) => { if (this.doc() === doc) this.useTargets(found); },
          () => { this.targets.set([]); this.error.set('The targets of the buttons could not be read, so “Try out” does not open pages.'); });
      },
      error: (e: ApiError) => this.fail(e),
    });
  }

  /** Selects the button of a Zoom View that was just made, so that its enlarged page is shown beside it. */
  private showZoom(doc: PdfDocument, box: Box): void {
    const made = (doc.zooms ?? []).filter((z) => z.button !== null && z.area.every((v, i) => Math.abs(v - box[i]) < SAME_AREA_PT)).at(-1);
    if (!made) return;
    this.page.set(made.source);
    this.selectedId.set(made.button);
    this.tab.set('properties');
    this.notice.set(`Changes applied. The enlarged page is page ${made.page + 1}.`);
  }

  private useTargets({ targets, unreadable }: Targets): void {
    this.targets.set(targets);
    if (unreadable.length) {
      this.notes.update((notes) => [...notes, `Buttons on page ${unreadable.join(', ')} cannot be tried out here.`]);
    }
  }

  private fail(e: ApiError): void { this.error.set(e.message); this.busy.set(false); this.working.set(null); this.pageAfter = null; }

  private run(request: Observable<Notes | object>, working: string, done: string, near?: PdfElement, box?: Box, zoomed?: DrawnBox): void {
    if (this.busy()) return;
    this.working.set(working);
    this.busy.set(true);
    this.error.set(null);
    request.subscribe({
      next: (answer) => { this.isSent.set(false); this.notes.set('notes' in answer ? answer.notes : []); this.notice.set(done); this.reload(this.documentId(), true, near, box, zoomed); },
      error: (e: ApiError) => this.fail(e),
    });
  }

  point(isSelecting: boolean): void { this.isSelecting.set(isSelecting); this.tool.set(null); this.drawnBox.set(null); this.selectedId.set(null); }
  open(page: number): void { this.selectedId.set(null); this.page.set(page); }
  choose(tool: Tool): void { this.selectedId.set(null); this.drawnBox.set(null); this.tool.set(this.tool() === tool ? null : tool); }
  closeDialog(): void { this.tool.set(null); this.drawnBox.set(null); }

  pick(h: Highlight | null): void {
    this.selectedId.set(h?.key ?? null);
    if (h && this.tab() !== 'chat') this.tab.set('properties');  // in the chat, the selected element is what “it” means
  }

  inspect(kind: 'page' | 'document'): void {
    this.point(true);
    this.selectedId.set(this.doc()?.elements.find((e) => e.kind === kind && (kind === 'document' || e.page === this.page()))?.id ?? null);
    this.tab.set('properties');
  }

  /** Most tools ask for their options now; a Zoom View is ready to be adjusted at once. */
  placeDrawn(drawn: DrawnBox): void {
    const tool = this.tool();
    this.drawnBox.set(drawn);
    if (tool && WITHOUT_DIALOG.includes(tool.kind)) this.use(tool, { options: Object.fromEntries(tool.fields.map((f) => [f.name, f.value])), file: null });
  }

  /** Notes something new. It is made together with all other changes. */
  use(tool: Tool, { options, file }: ToolAnswer): void {
    const drawn = this.drawnBox();
    const addition: Addition = { id: this.nextAddition--, tool, page: drawn?.page ?? this.page(), box: tool.draw ? drawn?.box ?? null : null, options, file };
    this.closeDialog();
    this.error.set(null);
    this.draftSteps.update((steps) => withAddition(steps, addition));
    this.isSelecting.set(true);
    this.selectedId.set(addition.box ? addition.id : null);
    this.tab.set(addition.box ? 'properties' : 'changes');
  }

  change(a: Addition, { options, file }: ToolAnswer): void {
    this.changing.set(null);
    this.draftSteps.update((steps) => withAddition(steps, { ...a, options, file }));
  }

  /** The chat already changed the PDF on the server; show it. */
  useReply({ applied, page, element, notes }: ChatReply): void {
    this.page.set(page);
    if (!applied) return;
    this.isSent.set(false);
    this.error.set(null);
    this.notes.set(notes);
    this.busy.set(true);
    this.working.set('Showing the changed PDF');
    this.reload(this.documentId(), true, element ? { ...element, id: 0, label: '', fields: [] } : undefined);
  }

  /** Notes a change. The PDF stays as it is until the changes are applied. */
  draft(e: PdfElement, draft: Draft): void {
    this.error.set(null);
    if (draft === null) this.remove(e);
    else if (this.drafts().get(e.id) === null) this.keep(e);
    else this.draftSteps.update((steps) => withDraft(steps, e.id, draft));
  }
  discard(): void { this.error.set(null); this.draftSteps.set([]); }

  private removedIds(): Set<number> { return new Set([...this.drafts()].filter(([, draft]) => draft === null).map(([id]) => id)); }

  /** An element goes at once; one that takes an enlarged page along only after the user agreed. */
  private remove(e: PdfElement): void {
    const doc = this.doc()!, gone = this.removedIds(), removal = removalOf(doc, e, gone);
    const isRemoved = (id: number) => gone.has(id) || removal.ids.includes(id);
    if (doc.elements.filter((x) => x.kind === 'page').every((x) => isRemoved(x.id))) { this.error.set(LAST_PAGE); return; }
    const count = removal.zoomPages.length;
    if (count && e.kind === 'page') this.question.set({ removal, text: `Are you sure you want to remove this page and its ${count === 1 ? 'enlarged page' : `${count} enlarged pages`}?` });
    else if (count) this.question.set({ removal, text: 'Are you sure you want to remove this Zoom Button and its corresponding enlarged page?' });
    else this.confirmRemoval({ removal, text: '' });
    const kept = doc.zooms?.find((z) => z.openers?.includes(e.id) && !isRemoved(this.pageElement(z.page)?.id ?? 0));
    if (kept) this.notice.set(`Enlarged page ${kept.page + 1} stays, because another button opens it too.`);
  }

  confirmRemoval({ removal }: Question): void { this.question.set(null); this.draftSteps.update((steps) => withDrafts(steps, removal.ids, null)); }

  /** Takes the removal back, together with that of the pages and buttons that would have gone along. */
  private keep(e: PdfElement): void {
    const along = removalOf(this.doc()!, e).ids.filter((id) => this.drafts().get(id) === null);
    this.draftSteps.update((steps) => withDrafts(steps, along, undefined));
  }

  togglePage(): void {
    const e = this.pageElement(this.page());
    if (e) this.draft(e, this.isPageRemoved() ? {} : null);
  }

  /** Forgets one change that waits. */
  takeBack(key: number): void {
    const e = this.doc()?.elements.find((x) => x.id === key);
    if (e) this.draft(e, {}); else this.draftSteps.update((steps) => withoutAddition(steps, key));
  }

  show({ key, page }: Waiting): void { this.page.set(page); this.isSelecting.set(true); if (this.highlights().some((h) => h.key === key)) this.selectedId.set(key); }

  applyDrafts(): void {
    const count = this.pendingCount(), e = this.selected(), own = e && this.drafts().get(e.id);
    if (!count || this.busy()) return;
    const zooms = this.pending().additions.filter((a) => a.tool.kind === 'enlarge' && a.box);
    const zoom = zooms.find((a) => a.id === this.selectedId()) ?? zooms.at(-1);
    const removedBefore = (page: number) => this.doc()!.elements.filter((x) => x.kind === 'page' && x.page < page && this.drafts().get(x.id) === null).length;
    const near = e && own !== null ? { ...e, page: e.page - removedBefore(e.page) } : undefined;
    this.pageAfter = this.page() - removedBefore(this.page());
    this.tool.set(null);
    this.run(this.api.applyChanges(this.documentId(), this.pending()), `Applying ${count === 1 ? 'your change' : `all ${count} changes`} and drawing the page${zoom ? ', with its enlarged page' : ''}`, 'Changes applied.',
             near, e ? draftBox(e, own ?? undefined) : undefined, zoom?.box ? { page: zoom.page, box: zoom.box } : undefined);
  }

  /** Whether nothing waits to be applied; tells the user otherwise. */
  isFree(): boolean {
    if (this.pendingCount()) this.notice.set(APPLY_FIRST);
    return !this.pendingCount();
  }

  startSending(): void { if (this.isFree()) { this.sendError.set(null); this.isSending.set(true); } }

  move({ highlight, box }: MovedBox): void {
    const e = this.doc()?.elements.find((x) => x.id === highlight.key), a = this.pending().additions.find((x) => x.id === highlight.key);
    if (a) this.draftSteps.update((steps) => withAddition(steps, { ...a, box }));
    if (e) this.draft(e, placed(e, this.drafts().get(e.id), box, !!highlight.canResize));
  }

  removeKey(h: Highlight): void {
    const e = this.doc()?.elements.find((x) => x.id === h.key);
    if (e) this.draft(e, h.isRemoved ? {} : null);
    else if (h.key !== undefined) this.takeBack(h.key);
  }

  send(id: string): void {
    this.busy.set(true);
    this.sendError.set(null);
    this.api.sendCorrection(id, this.note().trim()).subscribe({
      next: (sent) => { this.busy.set(false); this.isSending.set(false); this.sentTo.set(sent.model_id); this.isSent.set(true); this.note.set(''); if (!this.isAdmin()) this.notice.set('Saved and sent. Your administrator was notified.'); },
      error: (e: ApiError) => { this.busy.set(false); this.sendError.set(e.message); },
    });
  }

  /** Takes back the last change: one that waits, otherwise the last one in the PDF. */
  undo(): void {
    if (this.draftSteps().length) { this.draftSteps.update((steps) => steps.slice(0, -1)); return; }
    this.run(this.api.undo(this.documentId()), 'Taking back the last change', 'Last change undone.');
  }
}

/** The element of the same kind on the same page whose place is nearest. */
export function closest(elements: PdfElement[], like: PdfElement, box: Box): number | null {
  const distance = (e: PdfElement) => e.box.reduce((sum, v, i) => sum + Math.abs(v - box[i]), 0);
  const candidates = elements.filter((e) => e.kind === like.kind && e.page === like.page);
  return candidates.length ? candidates.reduce((best, e) => (distance(e) < distance(best) ? e : best)).id : null;
}
