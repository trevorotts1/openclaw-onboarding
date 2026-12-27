import assert from 'node:assert/strict';
import test from 'node:test';
import { registerConversation } from '../openclaw-plugin/conversation.mjs';
import { parseAdToTextIntent } from '../openclaw-plugin/intent.mjs';

test('a private Ad to Text funnel request excludes thread messages and unrelated requests', async () => {
  const content = 'Build me an ad-to-text funnel';
  assert.deepEqual(parseAdToTextIntent(content), { verb: 'new' });
  for (const text of ['Do not build an ad to text funnel', 'Build an Ultimate Funnel',
                      'Build an ad to text funnel or a webinar funnel', 'Open 87 funnel']) {
    assert.equal(parseAdToTextIntent(text), null, text);
  }
  const handlers = {};
  const api = { on(name, fn) { handlers[name] = fn; }, registerTool() {} };
  const senderId = '12345', accountId = 'fixture';
  registerConversation(api, { senderId, accountId, privateFrom: senderId }, assert.fail);
  const event = { senderId, accountId, conversationId: senderId, channel: 'telegram',
                  isGroup: false, senderIsOwner: true, content };
  // An unconfigured direct request returns the owner connection notice. A thread is never claimed.
  assert.equal((await handlers.inbound_claim(event, {})).handled, true);
  for (const field of ['threadId', 'threadParentId', 'messageThreadId', 'parentConversationId']) {
    for (const check of [handlers.inbound_claim, handlers.before_dispatch]) {
      assert.equal(await check({ ...event, [field]: 'topic' }, {}), undefined, field);
      assert.equal(await check(event, { [field]: 'topic' }), undefined, field);
    }
  }
});
