import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { of } from 'rxjs';

import { ApiService } from '../core/api.service';
import { CorrectionDetail, UserRole } from '../core/models';
import { SessionStore } from '../core/session.store';
import { CorrectionsPage } from './corrections.page';

const SENT = { id: 'c', name: 'Lesson.pdf', author: 'Worker', model_id: 'm', model_name: 'Savings', status: 'submitted', note: 'Green title', review_note: '',
               sizes: { original: [[100, 100]], generated: [[100, 100]], corrected: [[100, 100]] } } as unknown as CorrectionDetail;
const CHANGE = { id: 1, title: 'Text colour changed', what: 'Title', before: '#000000', after: '#00aa00', is_color: true, page: 0, processed_page: 0, before_box: null, after_box: [1, 1, 9, 9] };

function open(role: UserRole, id: string) {
  const api = { correction: () => of(SENT), correctionChanges: () => of([CHANGE]), correctionPageUrl: () => 'data:,',
                reviewCorrection: vi.fn(() => of({ ...SENT, status: 'approved' })) };
  TestBed.configureTestingModule({ providers: [provideRouter([]), { provide: ApiService, useValue: api }] });
  TestBed.inject(SessionStore).set({ user: { id: 'u', full_name: 'A', email: 'a@b.test', role }, organisation: { id: 'o', name: 'O' }, model: null });
  const fixture = TestBed.createComponent(CorrectionsPage);
  fixture.componentRef.setInput('id', id);
  fixture.detectChanges();
  const page = fixture.nativeElement as HTMLElement;
  const button = (text: string) => [...page.querySelectorAll('button')].find((b) => b.textContent?.includes(text));
  return { fixture, api, page, button };
}

describe('CorrectionsPage', () => {
  it('shows the administrator what was corrected and accepts it', () => {
    const { fixture, api, page, button } = open('admin', 'c');
    expect(page.textContent).toContain('Text colour changed');
    button('Accept for training')!.click();
    fixture.detectChanges();
    expect(api.reviewCorrection).toHaveBeenCalledWith('c', 'approve', '');
    expect(page.textContent).toContain('Ready for training');
    expect(button('Accept for training')).toBeUndefined();
  });

  it('gives users no decision', () => {
    const { button, page } = open('user', 'c');
    expect(page.textContent).toContain('Waiting for review');
    expect(button('Accept for training')).toBeUndefined();
  });
});
