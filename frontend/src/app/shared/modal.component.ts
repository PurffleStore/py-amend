import { ChangeDetectionStrategy, Component, ElementRef, afterNextRender, input, output, viewChild } from '@angular/core';

/** A dialog window on the browser's own <dialog>: focus stays inside and Escape closes it. */
@Component({
  selector: 'app-modal',
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <dialog #dialog class="modal" [attr.aria-label]="heading()" (close)="closed.emit()" (click)="onBackdrop($event)">
      <div class="modal-body"><h2>{{ heading() }}</h2><ng-content /></div>
    </dialog>`,
})
export class ModalComponent {
  readonly heading = input.required<string>();
  readonly closed = output<void>();
  private readonly dialog = viewChild.required<ElementRef<HTMLDialogElement>>('dialog');

  constructor() {
    afterNextRender(() => this.dialog().nativeElement.showModal());
  }

  /** Clicks on the backdrop report the dialog element itself. */
  onBackdrop(event: MouseEvent): void {
    if (event.target === this.dialog().nativeElement) {
      this.dialog().nativeElement.close();
    }
  }
}
