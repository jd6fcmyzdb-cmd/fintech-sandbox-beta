(function(root) {
  function matches(subscription, encoded) {
    const actual = subscription.options?.applicationServerKey;
    if (!actual) return false;
    const expected = Uint8Array.from(atob(encoded.replace(/-/g, '+').replace(/_/g, '/') + '='.repeat((4-encoded.length%4)%4)), ch => ch.charCodeAt(0));
    const bytes = new Uint8Array(actual);
    return bytes.length === expected.length && bytes.every((value, index) => value === expected[index]);
  }
  async function restore(registration, encoded, sync) {
    const subscription = await registration?.pushManager.getSubscription();
    if (!subscription) return 'missing';
    if (!matches(subscription, encoded)) return 'key_changed';
    await sync(subscription.toJSON());
    return 'synced';
  }
  const api = {matches, restore};
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  else root.PushRecovery = api;
})(typeof window !== 'undefined' ? window : this);
