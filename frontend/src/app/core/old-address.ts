const OLD_PREFIX = '#/';

/** Links from before the "#" was removed, such as /#/train, as an address below the base; null for every other link. */
export function withoutHash(hash: string): string | null {
  return hash.startsWith(OLD_PREFIX) ? hash.slice(OLD_PREFIX.length).replace(/^\/+/, '') : null;
}

/** Puts the new address in place of an old one, before the router reads it. */
export function replaceOldAddress(): void {
  const path = withoutHash(window.location.hash);
  if (path !== null) {
    window.history.replaceState(null, '', document.baseURI.split('#')[0] + path);
  }
}
