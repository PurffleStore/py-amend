import { ChangeDetectionStrategy, Component, input, model, signal } from '@angular/core';

const PDF_MIME = 'application/pdf';
const PDF_EXTENSION = '.pdf';
const BYTES_PER_KB = 1024;
const SIZE_UNITS = ['B', 'KB', 'MB', 'GB'];

let nextId = 0;

/** Human-readable file size, e.g. 1536 -> "1.5 KB". */
export function formatFileSize(bytes: number): string {
  let size = Math.max(0, bytes);
  let unit = 0;
  while (size >= BYTES_PER_KB && unit < SIZE_UNITS.length - 1) {
    size /= BYTES_PER_KB;
    unit += 1;
  }
  return `${unit === 0 ? size : size.toFixed(1)} ${SIZE_UNITS[unit]}`;
}

/** Dropped files bypass the dialog's accept filter, so they are checked here. */
export function isPdf(file: File): boolean {
  return file.type === PDF_MIME || file.name.toLowerCase().endsWith(PDF_EXTENSION);
}

/**
 * Styled PDF picker: click (or keyboard) opens the native dialog, or drag and drop a file.
 * The real file input stays in the DOM (visually hidden) so it remains focusable and labelled.
 * Two-way bindable: `[(file)]="myFile"` or `[file]="..." (fileChange)="..."`.
 */
@Component({
  selector: 'app-file-drop',
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <div class="drop" [class.compact]="compact()" [class.over]="dragging()" [class.has-file]="!!file()" [class.disabled]="disabled()"
         (dragenter)="onDragEnter($event)" (dragover)="onDragOver($event)" (dragleave)="onDragLeave()" (drop)="onDrop($event)">
      <input #picker type="file" class="sr-only" [id]="inputId" [accept]="accept" [disabled]="disabled()"
             [attr.aria-label]="label()" [attr.aria-describedby]="statusId" (change)="onPick(picker)" />
      <label class="drop-target" [for]="inputId">
        <span class="drop-icon" aria-hidden="true">{{ file() ? '✓' : '⇪' }}</span>
        <span class="drop-text">
          <span class="drop-label">{{ label() }}</span>
          <span class="drop-status" [id]="statusId">
            @if (file(); as f) {
              <span class="drop-name" [title]="f.name">{{ f.name }}</span> <span class="muted">· {{ size(f) }}</span>
            } @else {
              {{ hint() }} <span class="drop-link">browse</span>
            }
          </span>
        </span>
      </label>
      @if (file() && clearable()) {
        <button type="button" class="btn ghost sm drop-clear" (click)="clear(picker)" [disabled]="disabled()"
                [attr.aria-label]="'Remove ' + label()">✕</button>
      }
    </div>
    @if (rejected()) { <div class="drop-error small" role="alert">{{ rejected() }}</div> }
  `,
})
export class FileDropComponent {
  readonly label = input.required<string>();
  readonly hint = input('Drop a PDF here or');
  readonly compact = input(false);
  readonly clearable = input(true);
  readonly disabled = input(false);
  readonly file = model<File | null>(null);

  readonly dragging = signal(false);
  readonly rejected = signal<string | null>(null);
  readonly accept = PDF_MIME;
  readonly inputId = `file-drop-${nextId}`;
  readonly statusId = `file-drop-status-${nextId++}`;
  /** dragenter/dragleave also fire for child elements; counting keeps the highlight steady. */
  private dragDepth = 0;

  size(file: File): string {
    return formatFileSize(file.size);
  }

  onPick(picker: HTMLInputElement): void {
    this.choose(picker.files?.[0] ?? null);
    // Reset so choosing the same file again still fires a change event.
    picker.value = '';
  }

  onDragEnter(event: DragEvent): void {
    event.preventDefault();
    if (this.disabled()) {
      return;
    }
    this.dragDepth += 1;
    this.dragging.set(true);
  }

  onDragOver(event: DragEvent): void {
    event.preventDefault();
    if (event.dataTransfer) {
      event.dataTransfer.dropEffect = this.disabled() ? 'none' : 'copy';
    }
  }

  onDragLeave(): void {
    this.dragDepth = Math.max(0, this.dragDepth - 1);
    if (this.dragDepth === 0) {
      this.dragging.set(false);
    }
  }

  onDrop(event: DragEvent): void {
    event.preventDefault();
    this.dragDepth = 0;
    this.dragging.set(false);
    if (this.disabled()) {
      return;
    }
    this.choose(event.dataTransfer?.files?.[0] ?? null);
  }

  clear(picker: HTMLInputElement): void {
    picker.value = '';
    this.rejected.set(null);
    this.file.set(null);
    picker.focus();
  }

  private choose(candidate: File | null): void {
    if (!candidate) {
      return;
    }
    if (!isPdf(candidate)) {
      this.rejected.set(`"${candidate.name}" is not a PDF. Please choose a .pdf file.`);
      return;
    }
    this.rejected.set(null);
    this.file.set(candidate);
  }
}
