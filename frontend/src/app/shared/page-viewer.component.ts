import {
  ChangeDetectionStrategy, Component, ElementRef, OnDestroy, afterNextRender, computed, effect, input, model, output, signal, untracked, viewChild,
} from '@angular/core';

import { Box, Size } from '../core/models';
import { ElapsedComponent } from './elapsed.component';

export interface Highlight {
  page: number;
  box: Box;
  label?: string;
  tone: 'field' | 'button' | 'plain' | 'change';
  /** Clicking the box shows this page, as the button does in a PDF reader. */
  target?: number | null;
  /** CSS colour shown under the mouse: the button's own look in the PDF. */
  hoverColor?: string | null;
  /** Number of the element or change this box stands for. */
  key?: number;
  isSelected?: boolean;
  canMove?: boolean;
  canResize?: boolean;
  /** Changed, but not in the PDF yet. */
  isPending?: boolean;
  /** Goes when the changes are applied. */
  isRemoved?: boolean;
  /** Always shown at the box, for something that is not in the PDF yet. */
  tag?: string;
}
export interface DrawnBox { page: number; box: Box }
export interface MovedBox { highlight: Highlight; box: Box }

export type Handle = 'n' | 's' | 'e' | 'w' | 'nw' | 'ne' | 'se' | 'sw' | 'move';
const RESIZE_HANDLES: Handle[] = ['nw', 'n', 'ne', 'e', 'se', 's', 'sw', 'w'];
const MIN_RESIZE_PX = 6;
const MIN_DRAW_PX = 6;
const MAX_FIT_SCALE = 2;
const PANEL_DELAY_MS = 120;
/** Zoom steps relative to "fit to width"; larger pages scroll inside the viewer. */
export const ZOOM_STEPS = [1, 1.25, 1.5, 2, 2.5, 3] as const;

/** Shows one page of a PDF with boxes on it (PDF points from the top left), which can act like buttons,
 *  be selected, moved and resized; and lets the user draw a new box. */
@Component({
  selector: 'app-page-viewer',
  imports: [ElapsedComponent],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <div class="viewer">
      <div class="viewer-bar">
        <span class="viewer-title">{{ title() }}</span>
        @if (sizes().length > 1 && canTurn()) {
          <button class="btn ghost sm" (click)="go(-1)" [disabled]="current() === 0" aria-label="Previous page">‹</button>
          <span class="muted">{{ current() + 1 }} / {{ sizes().length }}</span>
          <button class="btn ghost sm" (click)="go(1)" [disabled]="current() >= sizes().length - 1" aria-label="Next page">›</button>
        }
        @if (history().length) { <button class="btn ghost sm" (click)="back()">↩ Back</button> }
        <span class="zoom" role="group" aria-label="Zoom">
          <button class="btn ghost sm" (click)="zoomBy(-1)" [disabled]="zoomIndex() === 0" aria-label="Zoom out">−</button>
          <button class="btn ghost sm zoom-value" (click)="zoomIndex.set(0)" [disabled]="zoomIndex() === 0" title="Fit the page to the panel width">{{ zoomLabel() }}</button>
          <button class="btn ghost sm" (click)="zoomBy(1)" [disabled]="zoomIndex() === lastZoom" aria-label="Zoom in">+</button>
        </span>
      </div>
      @if (failed()) { <div class="alert danger">This page could not be displayed.</div> }
      <div class="canvas-scroll" #scroller [class.zoomed]="zoomIndex() > 0">
        <div class="canvas-wrap" #wrap [class.drawing]="drawMode()" [class.selecting]="selectMode()" [style.width.px]="pixels()[0]" [style.height.px]="pixels()[1]"
             (click)="clickPage()" (pointerdown)="startDraw($event)" (pointermove)="moveDraw($event)" (pointerup)="endDraw()" (pointercancel)="cancelDraw()">
          <img [src]="source()" [attr.width]="pixels()[0]" [attr.height]="pixels()[1]" [alt]="title() + ', page ' + (current() + 1)" draggable="false"
               (load)="loading.set(false); failed.set(false)" (error)="loading.set(false); failed.set(true)" />
          @if (loading()) { <div class="loading">Loading</div> }
          @for (h of boxes(); track $index; let i = $index) {
            @let box = pixelBox(h, i);
            @let canEdit = selectMode() && !!h.isSelected && !drawMode() && !editBusy();
            <div [class]="'hl ' + h.tone" [class.clickable]="!selectMode() && h.target != null" [class.pickable]="isPickable(h)" [class.selected]="h.isSelected" [class.pending]="h.isPending" [class.removed]="h.isRemoved"
                 [class.resizing]="moving()?.index === i" [attr.tabindex]="isPickable(h) ? 0 : null" [attr.role]="isPickable(h) ? 'button' : null" [attr.aria-label]="h.label || null"
                 (keydown.enter)="picked.emit(h)" (pointerdown)="grab($event, h, i)" (pointermove)="drag($event)" (pointerup)="drop(h)" (pointercancel)="cancelMove()"
                 [style.left.px]="box[0]" [style.top.px]="box[1]" [style.width.px]="box[2] - box[0]" [style.height.px]="box[3] - box[1]"
                 [style.--hover-color]="h.hoverColor || null" [attr.title]="h.label || null" (click)="click(h, $event)">
              @if (h.tag) { <span class="hl-tag">{{ h.tag }}</span> }
              @if (canEdit) {
                <button type="button" class="hl-remove" [attr.aria-label]="h.isRemoved ? 'Keep this element' : 'Remove this element'" [title]="h.isRemoved ? 'Keep this element' : 'Remove this element'" (pointerdown)="$event.stopPropagation()"
                        (click)="$event.stopPropagation(); removed.emit(h)">{{ h.isRemoved ? '↩' : '×' }}</button>
                @if (h.canResize) {
                  @for (handle of handles; track handle) {
                    <span [class]="'hl-handle ' + handle" aria-hidden="true" (click)="$event.stopPropagation()" (pointerdown)="startMove($event, i, handle)"
                          (pointermove)="drag($event)" (pointerup)="drop(h)" (pointercancel)="cancelMove()"></span>
                  }
                }
              }
            </div>
          }
          @if (stamp()) { <div class="page-stamp"><strong>{{ stamp() }}</strong></div> }
          @if (draft(); as d) {
            <div class="hl proposal" [style.left.px]="d[0]" [style.top.px]="d[1]" [style.width.px]="d[2] - d[0]" [style.height.px]="d[3] - d[1]"></div>
          }
          @if (cover(); as c) {
            <div class="page-cover" role="status" (click)="$event.stopPropagation()" (pointerdown)="$event.stopPropagation()">
              <div class="page-cover-card"><span class="page-cover-ring" aria-hidden="true"></span>
                <div><strong>{{ c.text }}</strong><span class="small">Please wait. You can edit again when the new page is shown.</span><span class="small" aria-live="off"><app-elapsed [since]="c.since" /></span></div></div>
            </div>
          }
        </div>
      </div>
    </div>`,
})
export class PageViewerComponent implements OnDestroy {
  readonly title = input('');
  /** Page sizes in points. */
  readonly sizes = input.required<Size[]>();
  /** The address of a page's picture. */
  readonly picture = input.required<(page: number) => string>();
  readonly page = model(0);
  readonly highlights = input<Highlight[]>([]);
  /** Whether the user can go to other pages. */
  readonly canTurn = input(true);
  readonly drawMode = input(false);
  readonly selectMode = input(false);
  /** While a change is being applied, nothing else can be changed. */
  readonly editBusy = input(false);
  /** What is being done with the PDF. It is shown over the page until the new page is there. */
  readonly working = input<string | null>(null);
  /** Words across a page that is about to go. */
  readonly stamp = input<string | null>(null);
  readonly drawn = output<DrawnBox>();
  /** The chosen box; null when the page beside the boxes was clicked. */
  readonly picked = output<Highlight | null>();
  readonly moved = output<MovedBox>();
  readonly removed = output<Highlight>();

  private readonly wrap = viewChild.required<ElementRef<HTMLElement>>('wrap');
  private readonly scroller = viewChild.required<ElementRef<HTMLElement>>('scroller');
  readonly handles = RESIZE_HANDLES;
  readonly lastZoom = ZOOM_STEPS.length - 1;
  readonly zoomIndex = signal(0);
  readonly zoomLabel = computed(() => (this.zoomIndex() ? `${Math.round(ZOOM_STEPS[this.zoomIndex()] * 100)}%` : 'Fit'));
  readonly loading = signal(true);
  readonly failed = signal(false);
  readonly history = signal<number[]>([]);
  readonly cover = signal<{ text: string; since: number } | null>(null);
  readonly draft = signal<Box | null>(null);
  readonly moving = signal<{ index: number; box: Box } | null>(null);
  private readonly panelWidth = signal(0);
  readonly current = computed(() => Math.max(0, Math.min(this.page(), this.sizes().length - 1)));
  readonly source = computed(() => this.picture()(this.current()));
  readonly boxes = computed(() => this.highlights().filter((h) => h.page === this.current()));
  readonly scale = computed(() => {
    const width = this.sizes()[this.current()]?.[0] ?? 1;
    return Math.min(MAX_FIT_SCALE, (this.panelWidth() || width) / width) * ZOOM_STEPS[this.zoomIndex()];
  });
  readonly pixels = computed<Size>(() => {
    const [width, height] = this.sizes()[this.current()] ?? [0, 0];
    return [width * this.scale(), height * this.scale()];
  });

  private drawStart: [number, number] | null = null;
  /** The browser reports a click after every drawing; it must not take the selection off what was just drawn. */
  private hasDrawn = false;
  private moveStart: { x: number; y: number; handle: Handle; box: Box } | null = null;
  private observer?: ResizeObserver;
  private timer?: ReturnType<typeof setTimeout>;

  constructor() {
    effect(() => {
      this.source();
      this.loading.set(true);
    });
    effect(() => {
      const text = this.working(), isLoading = this.loading();
      untracked(() => {
        if (text) this.cover.update((c) => ({ text, since: c?.since ?? Date.now() }));
        else if (!isLoading) this.cover.set(null);            // the work is done and its result is on the screen
      });
    });
    afterNextRender(() => {
      const panel = this.scroller().nativeElement;
      this.panelWidth.set(panel.clientWidth);
      this.observer = new ResizeObserver(() => {
        clearTimeout(this.timer);
        this.timer = setTimeout(() => this.panelWidth.set(panel.clientWidth), PANEL_DELAY_MS);
      });
      this.observer.observe(panel);
    });
  }

  ngOnDestroy(): void {
    this.observer?.disconnect();
    clearTimeout(this.timer);
  }

  zoomBy(step: 1 | -1): void {
    this.zoomIndex.update((i) => Math.min(this.lastZoom, Math.max(0, i + step)));
  }

  go(step: number): void {
    this.page.set(Math.min(Math.max(0, this.current() + step), this.sizes().length - 1));
  }

  back(): void {
    this.page.set(this.history().at(-1) ?? 0);
    this.history.update((pages) => pages.slice(0, -1));
  }

  clickPage(): void {
    if (this.selectMode() && !this.hasDrawn) this.picked.emit(null);
    this.hasDrawn = false;
  }

  isPickable(h: Highlight): boolean {
    return this.selectMode() && !this.drawMode() && h.key !== undefined;
  }

  click(h: Highlight, event: MouseEvent): void {
    event.stopPropagation();
    if (!this.selectMode() && !this.drawMode() && h.target != null) {
      this.history.update((pages) => [...pages, this.current()]);
      this.page.set(h.target);
    }
  }

  // -- moving and resizing ---------------------------------------------------
  pixelBox(h: Highlight, index: number): Box {
    const moving = this.moving();
    return moving?.index === index ? moving.box : (h.box.map((v) => v * this.scale()) as Box);
  }

  /** The first press selects an element; pressing the selected one starts moving it. */
  grab(event: PointerEvent, h: Highlight, index: number): void {
    if (!this.isPickable(h) || this.editBusy()) {
      return;
    }
    if (!h.isSelected) {
      this.picked.emit(h);
    } else if (h.canMove) {
      this.startMove(event, index, 'move');
    }
  }

  startMove(event: PointerEvent, index: number, handle: Handle): void {
    event.preventDefault();
    event.stopPropagation();
    (event.target as HTMLElement).setPointerCapture(event.pointerId);
    const box = this.pixelBox(this.boxes()[index], index);
    this.moveStart = { x: event.clientX, y: event.clientY, handle, box };
    this.moving.set({ index, box });
  }

  drag(event: PointerEvent): void {
    const start = this.moveStart;
    if (start) {
      const box = movedBox(start.box, start.handle, event.clientX - start.x, event.clientY - start.y, this.pixels());
      this.moving.update((m) => m && { ...m, box });
    }
  }

  drop(h: Highlight): void {
    const start = this.moveStart;
    const moving = this.moving();
    this.cancelMove();
    if (start && moving && moving.box.some((v, i) => Math.abs(v - start.box[i]) >= 1)) {
      this.moved.emit({ highlight: h, box: this.toPoints(moving.box) });
    }
  }

  cancelMove(): void {
    this.moveStart = null;
    this.moving.set(null);
  }

  // -- drawing ---------------------------------------------------------------
  private toPoints(box: Box): Box {
    return box.map((v) => Math.round((v / this.scale()) * 10) / 10) as Box;
  }

  private point(event: PointerEvent): [number, number] {
    const area = this.wrap().nativeElement.getBoundingClientRect();
    const within = (v: number, limit: number) => Math.min(Math.max(0, v), limit);
    return [within(event.clientX - area.left, this.pixels()[0]), within(event.clientY - area.top, this.pixels()[1])];
  }

  startDraw(event: PointerEvent): void {
    this.hasDrawn = false;
    if (this.drawMode() && !this.editBusy()) {
      event.preventDefault();
      this.wrap().nativeElement.setPointerCapture(event.pointerId);
      const [x, y] = this.drawStart = this.point(event);
      this.draft.set([x, y, x, y]);
    }
  }

  moveDraw(event: PointerEvent): void {
    if (this.drawStart) {
      const [x, y] = this.point(event);
      const [sx, sy] = this.drawStart;
      this.draft.set([Math.min(sx, x), Math.min(sy, y), Math.max(sx, x), Math.max(sy, y)]);
    }
  }

  endDraw(): void {
    const box = this.draft();
    this.hasDrawn = !!box;
    this.cancelDraw();
    if (box && box[2] - box[0] >= MIN_DRAW_PX && box[3] - box[1] >= MIN_DRAW_PX) {
      this.drawn.emit({ page: this.current(), box: this.toPoints(box) });
    }
  }

  cancelDraw(): void {
    this.drawStart = null;
    this.draft.set(null);
  }
}

/** The box after dragging one of its handles: only the held sides move, and the box stays on the page. */
export function movedBox([x0, y0, x1, y1]: Box, handle: Handle, dx: number, dy: number, [width, height]: Size): Box {
  if (handle === 'move') {
    const right = Math.min(Math.max(dx, -x0), width - x1);
    const down = Math.min(Math.max(dy, -y0), height - y1);
    return [x0 + right, y0 + down, x1 + right, y1 + down];
  }
  return [
    handle.includes('w') ? Math.min(Math.max(0, x0 + dx), x1 - MIN_RESIZE_PX) : x0,
    handle.includes('n') ? Math.min(Math.max(0, y0 + dy), y1 - MIN_RESIZE_PX) : y0,
    handle.includes('e') ? Math.max(Math.min(width, x1 + dx), x0 + MIN_RESIZE_PX) : x1,
    handle.includes('s') ? Math.max(Math.min(height, y1 + dy), y0 + MIN_RESIZE_PX) : y1,
  ];
}
