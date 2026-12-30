import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { Observable, Subject, of, throwError } from 'rxjs';

import { ApiError, ApiService } from '../core/api.service';
import { Box, PdfDocument, PdfElement, Step, UserRole } from '../core/models';
import { Pending } from '../core/drafts';
import { SessionStore } from '../core/session.store';
import { TOOLS } from '../core/tools';
import { WorkspaceComponent } from './workspace.component';

function open(role: UserRole, version: number, steps: Step[] | null = []) {
  const doc = { info: { id: 'd', name: 'Lesson.pdf', created: '', version }, sizes: [[100, 100]], elements: [], notes: [] };
  const api = { document: () => of(doc), downloadUrl: () => 'data:,', documentPageUrl: () => 'data:,', sendCorrection: vi.fn(() => of({ model_id: 'm' })), undo: () => of({}) };
  TestBed.configureTestingModule({ providers: [provideRouter([]), { provide: ApiService, useValue: api }] });
  TestBed.inject(SessionStore).set({ user: { id: 'u', full_name: 'A', email: 'a@b.test', role }, organisation: { id: 'o', name: 'O' }, model: null });
  const fixture = TestBed.createComponent(WorkspaceComponent);
  fixture.componentRef.setInput('documentId', 'd');
  fixture.componentRef.setInput('originalSizes', [[100, 100]]);
  fixture.componentRef.setInput('steps', steps);
  fixture.detectChanges();
  const button = () => [...(fixture.nativeElement as HTMLElement).querySelectorAll('button')].find((b) => /for training/.test(b.textContent ?? ''));
  return { fixture, api, button, component: fixture.componentInstance };
}

describe('Sending a PDF for training', () => {
  it('is offered with and without corrections', () => {
    const { fixture, button } = open('user', 1);
    expect(button()?.disabled).toBe(false);
    button()!.click();
    fixture.detectChanges();
    expect((fixture.nativeElement as HTMLElement).textContent).toContain('You have not corrected anything');
    TestBed.resetTestingModule();
    expect(open('user', 2).button()?.disabled).toBe(false);
  });

  it('lets administrators add the result to the samples at once', () => {
    const { fixture, api, component } = open('admin', 2);
    const page = fixture.nativeElement as HTMLElement;
    const add = [...page.querySelectorAll('button')].find((b) => b.textContent?.includes('add to training'))!;
    expect(add.disabled).toBe(false);
    component.send('d');
    fixture.detectChanges();
    expect(api.sendCorrection).toHaveBeenCalledWith('d', '');
    expect(add.textContent).toContain('Added to training');
    expect(page.textContent).toContain('Open Training');
  });

  it('is not offered for a PDF no model made', () => expect(open('user', 2, null).button()).toBeUndefined());

  it('has no report', () => expect((open('admin', 2).fixture.nativeElement as HTMLElement).textContent).not.toContain('Report'));

  it('is possible again after another change', () => {
    const { fixture, api, button, component } = open('user', 3);
    component.note.set(' Green title ');
    component.send('d');
    fixture.detectChanges();
    expect(api.sendCorrection).toHaveBeenCalledWith('d', 'Green title');
    expect(button()?.textContent).toContain('Sent for training');
    expect(button()?.disabled).toBe(true);
    component.undo();
    fixture.detectChanges();
    expect(button()?.disabled).toBe(false);
  });
});

describe('Enlarged pages in the workspace', () => {
  const field = (name: string) => ({ name, label: name, type: 'number', value: 0, choices: null });
  const button: PdfElement = { id: 5, kind: 'link', page: 0, box: [10, 10, 60, 40], label: 'Link', fields: ['left', 'top', 'width', 'height'].map(field) };

  function openLesson() {
    let version = 0;
    let area: Box = [10, 10, 60, 40];
    let updated: number[] = [];
    const lesson = (): PdfDocument => ({ info: { id: 'd', name: 'Lesson.pdf', created: '', version, updated }, sizes: [[100, 100], [100, 100]], notes: [],
      elements: [pageOf(0), pageOf(1), { ...button, box: area }], zooms: [{ page: 1, source: 0, area, button: 5, openers: [5] }], unclear: [] });
    const pageOf = (n: number): PdfElement => ({ id: n + 1, kind: 'page', page: n, box: [0, 0, 100, 100], label: `Page ${n + 1}`, fields: [] });
    const applyChanges = vi.fn((_id: string, { edits }: Pending): Observable<object> => {
      const { left = 10, top = 10 } = (edits.get(5) ?? {}) as Record<string, number>;
      version++; updated = [1]; area = [left, top, left + 50, top + 30];
      return of({ notes: [] });
    });
    const undo = () => { version--; updated = []; area = [10, 10, 60, 40]; return of({}); };
    const api = { document: () => of(lesson()), downloadUrl: () => 'data:,', documentPageUrl: (id: string, v: number, n: number) => `/page/${id}/${v}/${n}`, applyChanges, undo };
    TestBed.configureTestingModule({ providers: [provideRouter([]), { provide: ApiService, useValue: api }] });
    const fixture = TestBed.createComponent(WorkspaceComponent);
    fixture.componentRef.setInput('documentId', 'd');
    fixture.componentRef.setInput('originalSizes', [[100, 100]]);
    fixture.detectChanges();
    const page = fixture.nativeElement as HTMLElement;
    const component = fixture.componentInstance;
    const pictures = () => [...page.querySelectorAll('app-page-viewer img')].map((i) => i.getAttribute('src'));
    const click = (label: string) => { [...page.querySelectorAll('button')].find((b) => b.textContent?.trim() === label)!.click(); fixture.detectChanges(); };
    const select = () => { component.tab.set('properties'); component.selectedId.set(5); fixture.detectChanges(); };
    return { fixture, page, component, pictures, select, applyChanges, click };
  }

  const drag = (component: WorkspaceComponent, box: Box) => component.move({ highlight: component.highlights()[0], box });

  it('changes nothing until the changes are applied', () => {
    const { fixture, page, component, pictures, select, applyChanges, click } = openLesson();
    expect(pictures()).toEqual(['/page/d/0/0', '/page/d/0/0']);
    select();
    drag(component, [15, 15, 65, 45]);
    drag(component, [20, 50, 70, 80]);
    fixture.detectChanges();
    expect(applyChanges).not.toHaveBeenCalled();
    expect(pictures()).toEqual(['/page/d/0/1', '/page/d/0/0']);
    expect(component.highlights()[0]).toMatchObject({ box: [20, 50, 70, 80], isPending: true });
    expect(page.querySelector('.pending')?.textContent).toContain('1 change, not applied yet');
    click('Apply All Changes');
    expect(applyChanges).toHaveBeenCalledExactlyOnceWith('d', { edits: new Map([[5, { left: 20, top: 50 }]]), additions: [] });
    expect(pictures()).toEqual(['/page/d/1/1', '/page/d/1/0']);
    expect(page.querySelector('.flash')?.textContent).toBe('Changes applied. Enlarged page 2 was updated too.');
    expect(component.pendingCount()).toBe(0);
    component.undo();
    fixture.detectChanges();
    expect(page.querySelector('.flash')?.textContent).toBe('Last change undone.');
  });

  it('takes open changes back one by one, or all of them', () => {
    const { fixture, component, applyChanges, click } = openLesson();
    drag(component, [15, 15, 65, 45]);
    component.removeKey(component.highlights()[0]);
    component.confirmRemoval(component.question()!);
    expect(component.highlights()[0]).toMatchObject({ isRemoved: true, canMove: false });
    component.undo();
    expect(component.highlights()[0]).toMatchObject({ box: [15, 15, 65, 45], isRemoved: false });
    fixture.detectChanges();
    click('Discard');
    expect(component.highlights()[0]).toMatchObject({ box: [10, 10, 60, 40], isPending: false });
    expect(applyChanges).not.toHaveBeenCalled();
  });

  it('removes a Zoom Button with its enlarged page, and only after a question', () => {
    const { fixture, page, component, applyChanges, click } = openLesson();
    component.removeKey(component.highlights()[0]);
    fixture.detectChanges();
    expect(page.querySelector('dialog')?.textContent).toContain('Are you sure you want to remove this Zoom Button and its corresponding enlarged page?');
    click('Cancel');
    expect(component.pendingCount()).toBe(0);
    component.removeKey(component.highlights()[0]);
    fixture.detectChanges();
    [...page.querySelectorAll('dialog button')].find((b) => b.textContent === 'Remove')!.dispatchEvent(new Event('click'));
    fixture.detectChanges();
    expect(component.waiting().map((w) => w.text)).toEqual(['Remove Zoom Button and enlarged page 2']);
    component.page.set(1);
    fixture.detectChanges();
    expect(page.querySelector('.page-stamp')?.textContent).toContain('This page is removed');
    click('Apply All Changes');
    expect(applyChanges).toHaveBeenCalledExactlyOnceWith('d', { edits: new Map([[5, null], [2, null]]), additions: [] });
  });

  it('keeps the enlarged page when its button is kept after all', () => {
    const { component } = openLesson();
    component.removeKey(component.highlights()[0]);
    component.confirmRemoval(component.question()!);
    component.removeKey(component.highlights()[0]);
    expect(component.drafts().size).toBe(0);
  });

  it('does not remove the last page', () => {
    const { component } = openLesson();
    component.togglePage();
    expect(component.error()).toContain('At least one page');
    expect(component.question()).toBeNull();
  });

  const zoomTool = TOOLS.find((t) => t.kind === 'enlarge')!;

  it('keeps a new Zoom View on the page, to be adjusted until everything is applied at once', () => {
    const { fixture, page, component, applyChanges, click } = openLesson();
    component.choose(zoomTool);
    component.placeDrawn({ page: 0, box: [10, 60, 50, 90] });
    fixture.detectChanges();
    expect(applyChanges).not.toHaveBeenCalled();
    expect(component.dialogTool()).toBeNull();
    const drawn = () => component.highlights().at(-1)!;
    expect(drawn()).toMatchObject({ box: [10, 60, 50, 90], isPending: true, isSelected: true, canMove: true, canResize: true, tag: 'New: Zoom view' });
    expect(page.querySelectorAll('.hl.selected .hl-handle').length).toBe(8);
    component.move({ highlight: drawn(), box: [20, 60, 80, 95] });
    component.choose(zoomTool);
    component.placeDrawn({ page: 0, box: [60, 10, 90, 40] });
    drag(component, [20, 50, 70, 80]);
    fixture.detectChanges();
    expect(component.pendingCount()).toBe(3);
    click('Apply All Changes');
    expect(applyChanges).toHaveBeenCalledOnce();
    const { edits, additions } = applyChanges.mock.calls[0][1];
    expect([...edits.keys()]).toEqual([5]);
    expect(additions.map((a) => [a.tool.kind, a.box])).toEqual([['enlarge', [20, 60, 80, 95]], ['enlarge', [60, 10, 90, 40]]]);
    expect(component.pendingCount()).toBe(0);
  });

  it('keeps the drawn area selected after the click that ends the drawing', () => {
    const { fixture, page, component } = openLesson();
    component.choose(zoomTool);
    fixture.detectChanges();
    const sheet = page.querySelector<HTMLElement>('.canvas-wrap.drawing')!;
    sheet.setPointerCapture = () => undefined;
    const point = (type: string, x: number, y: number) => sheet.dispatchEvent(new MouseEvent(type, { clientX: x, clientY: y, bubbles: true }));
    point('pointerdown', 10, 10);
    point('pointermove', 60, 50);
    point('pointerup', 60, 50);
    point('click', 60, 50);
    fixture.detectChanges();
    expect(component.addition()?.tool.kind).toBe('enlarge');
    expect(page.querySelectorAll('.hl.selected .hl-handle').length).toBe(8);
    point('pointerdown', 90, 90);
    point('click', 90, 90);
    expect(component.selectedId()).toBeNull();
  });

  it('covers the page until the new page is on the screen', () => {
    const { fixture, page, component, applyChanges, click } = openLesson();
    const answer = new Subject<object>();
    applyChanges.mockReturnValueOnce(answer);
    component.choose(zoomTool);
    component.placeDrawn({ page: 0, box: [10, 60, 50, 90] });
    fixture.detectChanges();
    click('Apply All Changes');
    expect(page.querySelector('.page-cover')?.textContent).toContain('Applying your change');
    expect(page.querySelector('.hl-tag')?.textContent).toBe('New: Zoom view');             // still there while it is made
    expect(page.querySelector('.dock')?.hasAttribute('inert')).toBe(true);
    answer.next({ notes: [] });
    fixture.detectChanges();
    expect(page.querySelector('.page-cover')).not.toBeNull();                               // the picture of the page is still loading
    page.querySelectorAll('app-page-viewer img').forEach((i) => i.dispatchEvent(new Event('load')));
    fixture.detectChanges();
    expect(page.querySelector('.page-cover')).toBeNull();
    expect(page.querySelector('.dock')?.hasAttribute('inert')).toBe(false);
  });

  it('collects typed values too, and shows what was dragged in the properties', async () => {
    const { fixture, page, component, select, applyChanges } = openLesson();
    select();
    drag(component, [20, 10, 70, 40]);
    fixture.detectChanges();
    await fixture.whenStable();
    const input = (name: string) => [...page.querySelectorAll('app-element-inspector label')].find((l) => l.textContent?.trim() === name)!.querySelector('input')!;
    expect(input('left').value).toBe('20');
    input('top').value = '33';
    input('top').dispatchEvent(new Event('input'));
    fixture.detectChanges();
    expect(component.drafts().get(5)).toEqual({ left: 20, top: 33 });
    expect(applyChanges).not.toHaveBeenCalled();
  });

  it('keeps open changes when they cannot be applied', () => {
    const { component, applyChanges } = openLesson();
    drag(component, [15, 15, 65, 45]);
    applyChanges.mockReturnValueOnce(throwError(() => new ApiError('Not possible.', 422)));
    component.applyDrafts();
    expect(component.error()).toBe('Not possible.');
    expect(component.pendingCount()).toBe(1);
  });

  it('asks to apply open changes before the PDF is sent, but not before another tool is used', () => {
    const { component } = openLesson();
    drag(component, [15, 15, 65, 45]);
    component.startSending();
    expect(component.isSending()).toBe(false);
    expect(component.notice()).toContain('Apply All Changes');
    component.choose(TOOLS[0]);
    expect(component.tool()).toBe(TOOLS[0]);
  });

  it('opens the enlarged page and marks its area on the page it came from', () => {
    const { fixture, page, component, pictures, select } = openLesson();
    select();
    page.querySelector<HTMLButtonElement>('app-linked-page button')!.click();
    fixture.detectChanges();
    expect(component.page()).toBe(1);
    expect(pictures()).toEqual(['/page/d/0/0', '/page/d/0/1']);
    expect(page.querySelector('.hl.change')).not.toBeNull();
  });

  it('shows the linked page small when the other side is hidden', () => {
    const { fixture, page, component, select } = openLesson();
    component.showOriginal.set(false);
    select();
    fixture.detectChanges();
    expect(page.querySelector('app-linked-page img')?.getAttribute('src')).toBe('/page/d/0/1');
  });
});
