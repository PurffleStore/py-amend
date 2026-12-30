import { TestBed } from '@angular/core/testing';
import { Subject } from 'rxjs';

import { ApiError, ApiService } from '../core/api.service';
import { ChatReply, PdfElement } from '../core/models';
import { ChatPanelComponent } from './chat-panel.component';

function setup() {
  const answer = new Subject<ChatReply>();
  const api = { chat: vi.fn(() => answer) };
  TestBed.configureTestingModule({ providers: [{ provide: ApiService, useValue: api }] });
  const fixture = TestBed.createComponent(ChatPanelComponent);
  fixture.componentRef.setInput('documentId', 'doc');
  fixture.componentRef.setInput('page', 2);
  fixture.detectChanges();
  const replies: ChatReply[] = [];
  fixture.componentInstance.answered.subscribe((r) => replies.push(r));
  const say = (text: string) => { fixture.componentInstance.text.set(text); fixture.componentInstance.send(); fixture.detectChanges(); };
  return { fixture, api, answer, replies, say, page: fixture.nativeElement as HTMLElement };
}

const reply = (applied: boolean): ChatReply => ({ message: 'Done.', applied, page: 2, element: null, notes: [] });

describe('ChatPanelComponent', () => {
  it('sends the message with the page and the selected element, and passes the answer on', () => {
    const { fixture, api, answer, replies, say, page } = setup();
    fixture.componentRef.setInput('selected', { id: 7, kind: 'field', page: 2, box: [0, 0, 1, 1], label: '', fields: [] } as PdfElement);
    say(' make it blue ');
    expect(api.chat).toHaveBeenCalledWith('doc', 'make it blue', 2, 7);
    expect(page.textContent).toContain('Working on page 3');
    expect(page.textContent).toContain('About the selected text box');
    answer.next(reply(true));
    fixture.detectChanges();
    expect(replies.length).toBe(1);
    expect(page.querySelector('.bubble.ok')?.textContent).toContain('Done.');
  });

  it('offers undo only for a change that can be undone', () => {
    const { fixture, answer, say, page } = setup();
    say('make the title bold');
    answer.next(reply(true));
    fixture.detectChanges();
    expect(page.querySelector('.bubble-action')).toBeNull();
    fixture.componentRef.setInput('canUndo', true);
    fixture.detectChanges();
    expect(page.querySelector('.bubble-action')).not.toBeNull();
  });

  it('keeps the message when it could not be sent', () => {
    const { fixture, answer, say, page } = setup();
    say('add page numbers');
    answer.error(new ApiError('Cannot reach the application.', 0));
    fixture.detectChanges();
    expect(page.querySelector('.bubble.error')?.textContent).toContain('Cannot reach');
    expect(fixture.componentInstance.text()).toBe('add page numbers');
  });

  it('only fills in an example, without sending it', () => {
    const { fixture, api, page } = setup();
    page.querySelector<HTMLButtonElement>('.suggestions .chip')!.click();
    expect(fixture.componentInstance.text()).toBe('Make the title bold');
    expect(api.chat).not.toHaveBeenCalled();
  });
});
