import { TestBed } from '@angular/core/testing';

import { FileDropComponent, formatFileSize, isPdf } from './file-drop.component';

const pdf = (name = 'sample.pdf', size = 2048) => new File([new Uint8Array(size)], name, { type: 'application/pdf' });

function setup() {
  const fixture = TestBed.createComponent(FileDropComponent);
  fixture.componentRef.setInput('label', 'Original PDF');
  fixture.detectChanges();
  const emitted: (File | null)[] = [];
  fixture.componentInstance.file.subscribe((f) => emitted.push(f));
  return { fixture, component: fixture.componentInstance, emitted, host: fixture.nativeElement as HTMLElement };
}

describe('FileDropComponent', () => {
  it('keeps a labelled, PDF-only native file input in the DOM', () => {
    const { host } = setup();
    const input = host.querySelector('input[type=file]') as HTMLInputElement;
    expect(input).toBeTruthy();
    expect(input.accept).toBe('application/pdf');
    expect(input.getAttribute('aria-label')).toBe('Original PDF');
    expect(host.querySelector(`label[for="${input.id}"]`)).toBeTruthy();
  });

  it('emits the dropped PDF and shows its name and size', () => {
    const { fixture, component, emitted, host } = setup();
    const file = pdf('chapter.pdf', 1536);
    component.onDrop({ preventDefault: () => undefined, dataTransfer: { files: [file] } } as unknown as DragEvent);
    fixture.detectChanges();
    expect(emitted).toEqual([file]);
    expect(host.textContent).toContain('chapter.pdf');
    expect(host.textContent).toContain('1.5 KB');
  });

  it('rejects a dropped non-PDF without emitting', () => {
    const { fixture, component, emitted, host } = setup();
    const text = new File(['x'], 'notes.txt', { type: 'text/plain' });
    component.onDrop({ preventDefault: () => undefined, dataTransfer: { files: [text] } } as unknown as DragEvent);
    fixture.detectChanges();
    expect(emitted).toEqual([]);
    expect(host.querySelector('[role=alert]')?.textContent).toContain('not a PDF');
  });

  it('clears the chosen file', () => {
    const { fixture, emitted, host } = setup();
    fixture.componentRef.setInput('file', pdf());
    fixture.detectChanges();
    (host.querySelector('.drop-clear') as HTMLButtonElement).click();
    fixture.detectChanges();
    expect(emitted).toEqual([null]);
    expect(host.querySelector('.drop-clear')).toBeNull();
  });

  it('ignores drops while disabled', () => {
    const { fixture, component, emitted } = setup();
    fixture.componentRef.setInput('disabled', true);
    component.onDrop({ preventDefault: () => undefined, dataTransfer: { files: [pdf()] } } as unknown as DragEvent);
    expect(emitted).toEqual([]);
  });
});

describe('file helpers', () => {
  it.each([[0, '0 B'], [512, '512 B'], [1024, '1.0 KB'], [5 * 1024 * 1024, '5.0 MB']])('formats %s bytes as %s', (bytes, text) => {
    expect(formatFileSize(bytes)).toBe(text);
  });

  it('accepts PDFs by MIME type or extension', () => {
    expect(isPdf(pdf())).toBe(true);
    expect(isPdf(new File(['x'], 'SCAN.PDF', { type: '' }))).toBe(true);
    expect(isPdf(new File(['x'], 'image.png', { type: 'image/png' }))).toBe(false);
  });
});
