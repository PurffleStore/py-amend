import { TestBed } from '@angular/core/testing';

import { targetAt } from '../core/button-targets';
import { PdfElement } from '../core/models';
import { TOOLS } from '../core/tools';
import { changedValues } from './element-inspector.component';
import { movedBox } from './page-viewer.component';
import { ToolAnswer, ToolDialogComponent } from './tool-dialog.component';
import { closest } from './workspace.component';

const element = (id: number, left: number, kind = 'text') => ({ id, kind, page: 0, box: [left, 0, left + 10, 10], label: '', fields: [
  { name: 'size', label: 'Size', type: 'number', value: 12, choices: null }, { name: 'color', label: 'Colour', type: 'color', value: null, choices: null }] }) as PdfElement;

describe('editing', () => {
  it('sends only the properties that were changed', () => {
    expect(changedValues(element(1, 0), { size: 14, color: null })).toEqual({ size: 14 });
    expect(changedValues(element(1, 0), { size: 12, color: '#ff0000' })).toEqual({ color: '#ff0000' });
  });

  it('keeps a moved box on the page and a resized box open', () => {
    expect(movedBox([10, 10, 30, 30], 'move', -50, 500, [100, 100])).toEqual([0, 80, 20, 100]);
    expect(movedBox([10, 10, 30, 30], 'e', -50, 0, [100, 100])).toEqual([10, 10, 16, 30]);
  });

  it('finds the edited element again by kind and place', () => {
    expect(closest([element(5, 0), element(6, 40), element(7, 41, 'shape')], element(1, 0), [42, 0, 52, 10])).toBe(6);
    expect(closest([], element(1, 0), [0, 0, 1, 1])).toBeNull();
  });

  it('finds the page a button opens by its place', () => {
    const targets = [{ page: 0, box: [0, 0, 10, 10] as [number, number, number, number], target: 4 }];
    expect(targetAt(targets, 0, [1, 0, 10, 11])).toBe(4);
    expect(targetAt(targets, 1, [0, 0, 10, 10])).toBeNull();
  });

  it('asks for what a tool needs before it can be used', async () => {
    HTMLDialogElement.prototype.showModal ??= () => undefined;
    const fixture = TestBed.createComponent(ToolDialogComponent);
    fixture.componentRef.setInput('tool', TOOLS.find((t) => t.kind === 'watermark'));
    const answers: ToolAnswer[] = [];
    fixture.componentInstance.confirmed.subscribe((a) => answers.push(a));
    fixture.detectChanges();
    const button = (fixture.nativeElement as HTMLElement).querySelector<HTMLButtonElement>('button.primary')!;
    expect(button.disabled).toBe(true);
    fixture.componentInstance.options.update((o) => ({ ...o, text: 'Draft' }));
    fixture.detectChanges();
    button.click();
    expect(answers[0].options).toEqual({ text: 'Draft', color: '#808080' });
  });
});
