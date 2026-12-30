import { withoutHash } from './old-address';

describe('withoutHash', () => {
  it('keeps the page and its query', () => {
    expect(withoutHash('#/train')).toBe('train');
    expect(withoutHash('#/login?ended=1')).toBe('login?ended=1');
    expect(withoutHash('#/')).toBe('');
  });
  it('never leads to another website', () => expect(withoutHash('#//example.test')).toBe('example.test'));
  it('leaves other links alone', () => {
    expect(withoutHash('')).toBeNull();
    expect(withoutHash('#features')).toBeNull();
  });
});
