import { TestBed } from '@angular/core/testing';
import { Router, provideRouter } from '@angular/router';
import { of, throwError } from 'rxjs';

import { ApiError, ApiService } from '../core/api.service';
import { Session } from '../core/models';
import { SignInPage } from './sign-in.page';

const SESSION: Session = { user: { id: 'u1', email: 'someone@acme.test', full_name: 'Someone', role: 'admin' }, organisation: { id: 'o1', name: 'Acme' }, model: null };

function open(answer: () => ReturnType<ApiService['signIn']>) {
  const signIn = vi.fn(answer);
  TestBed.configureTestingModule({ imports: [SignInPage], providers: [provideRouter([]), { provide: ApiService, useValue: { signIn } }] });
  const navigate = vi.spyOn(TestBed.inject(Router), 'navigateByUrl').mockResolvedValue(true);
  const fixture = TestBed.createComponent(SignInPage);
  fixture.detectChanges();
  return { page: fixture.componentInstance, fixture, signIn, navigate };
}

describe('Sign-in page', () => {
  it('takes people to their work', () => {
    const { page, signIn, navigate } = open(() => of(SESSION));
    page.email = 'boss@acme.test';
    page.password = 'secret password';
    page.submit();
    expect(signIn).toHaveBeenCalledWith('boss@acme.test', 'secret password');
    expect(navigate).toHaveBeenCalledWith('/train');
  });

  it('asks for both fields and shows the server message on failure', () => {
    const { page, fixture, signIn } = open(() => throwError(() => new ApiError('Wrong password.', 401)));
    page.submit();
    expect(signIn).not.toHaveBeenCalled();
    expect(page.error()).toBe('Please fill in every field.');
    page.email = 'worker@acme.test';
    page.password = 'x';
    page.submit();
    fixture.detectChanges();
    expect(page.error()).toBe('Wrong password.');
    expect(page.busy()).toBe(false);
    expect((fixture.nativeElement as HTMLElement).querySelector('a.door')?.getAttribute('href')).toBe('/signup');
  });
});
