export const adToTextHelp = 'Skill 87 is Ad to Text. It creates a mobile page where visitors can tap Text Me Now, review a message and send it. The Priority Code tells Convert and Flow Go High Level which campaign should handle their text. Say “Open Skill 87” to continue or “Start Ad to Text” for a new draft.';

// Only complete requests match. A mention inside a question, quotation, negation,
// instruction to write copy, or compound request should stay in ordinary chat.
const uuid = '[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}';
const slash = new RegExp('^/adtext (resume|open|export)(?: (' + uuid + '))?$');
const target = /^(?:(?:ad (?:to|two|2) text|ad2text)(?: system)?|text me now(?: funnel| page| campaign)|priority code (?:campaign|funnel)|ad to sms(?: campaign)?|skill87|skill ?(?:number |# ?)?(?:87|eighty seven|eight seven)|# ?87)$/;
const action = /^(start|create|build|make|set up|begin|get started with|open|show me|run|use|launch|go to|bring up|pull up|fire up|activate|take me to|resume|continue|reopen|return to|pick up|pick up where (?:i|we) left off (?:in|on|with)|export|download) (.+)$/;
const campaignId = new RegExp('(?:^| )(' + uuid + ')$');
const followUp = /^(?:resume|continue|pick up where (?:i|we) left off|(?:resume|continue|reopen) (?:my|the) campaign)$/;

const createFromAd = [
  /^(?:make|build|create|set up|i'd like|i want|i need) (?:my|this|the|an) ad (?:to )?(?:open|launch) (?:a |an )?(?:text|text message|sms)(?: draft)?$/,
  /^(?:i want |i need |let |have |get )(?:people|customers|leads|prospects) (?:to )?(?:click|tap) (?:on )?(?:my|our|the|an) ad and (?:send (?:me|us) a text|text (?:me|us))$/,
  /^(?:turn|convert|make) (?:my|our|this|an|the) ads? into (?:a |an )?(?:text|text message|sms|text me now) (?:campaign|funnel)$/,
  /^(?:create|build|make|set up|start|run|i want|i need|i'd like) (?:(?:an|my|our|some|the) )?ads? (?:so|where|that (?:let|lets)) (?:people|customers|leads|prospects) (?:can )?text (?:me|us)(?: now)?$/,
  /^(?:get |have |let |i want |i need |i'd like )(?:people|customers|leads|prospects) (?:to (?:be able to )?)?text (?:me|us) (?:from|through|directly from) (?:my|our|an|the|this) ads?$/,
  /^(?:build|make|create|set up|start)(?: me)? (?:a |an |the )?(?:landing page|page|site|website) (?:where|so|that) (?:customers|people|leads|prospects|visitors) (?:can )?(?:tap|click) (?:to )?text (?:me|us)(?: now)? (?:from|off|on) (?:my|our|the|this|an|a) ads?$/,
];

/**
 * @param {string} message
 * @param {boolean} [inContext] True only after a server-confirmed Ad to Text reply.
 * @returns {{verb: 'new'|'resume'|'export'|'help', id?: string} | null}
 */
export function parseAdToTextIntent(message, inContext = false) {
  if (typeof message !== 'string') return null;
  const raw = message.trim().toLowerCase();
  if (/^\/adtext(?:\s|$)/.test(raw)) {
    const command = raw.replace(/\s+/g, ' ');
    if (command === '/adtext new') return { verb: 'new' };
    const match = slash.exec(command);
    if (!match) return { verb: 'help' };
    return { verb: match[1] === 'export' ? 'export' : 'resume', ...(match[2] && { id: match[2] }) };
  }
  if (!raw || raw.length > 256 || /[\r\n]/.test(raw)) return null;

  // Keep UUID hyphens intact. Normalize only the spoken or hyphenated names.
  const text = raw.replace(/[’]/g, "'").replace(/\s+/g, ' ')
    .replace(/\bad[-‐‑–](to|two|2)[-‐‑–]text(?:[-‐‑–]system)?\b/g, 'ad to text')
    .replace(/\btext-me-now\b/g, 'text me now').replace(/\beighty-seven\b/g, 'eighty seven')
    .replace(/^(?:hey|hi)(?:,)? /, '').replace(/^please,? /, '');
  const explain = /^(?:what (?:is|does)|how (?:does|do i use)|tell me about|explain) (?:the )?(.+?)(?: do| work)?$/.exec(text.replace(/[.!?]+$/, ''));
  if (explain && target.test(explain[1])) return {verb:'help'};
  if (text.endsWith('?') && !/^(?:can|could|would|will) (?:you|we) /.test(text)) return null;
  const request = text.replace(/[.!?]+$/, '').replace(/,? please$/, '')
    .replace(/^(?:(?:can|could|would|will) (?:you|we) |let's |let us |i'd like to |i (?:want|need) to )/, '')
    .replace(/^please /, '').replace(/^help me (?:to )?/, '')
    .replace(/^(make|build|create|set up) me /, '$1 ');
  if (inContext === true && followUp.test(request.replace(/^let me /, ''))) return { verb: 'resume' };

  if (createFromAd.some(pattern => pattern.test(request))) return { verb: 'new' };
  if (target.test(request)) return { verb: 'resume' };

  const match = action.exec(request);
  if (!match) return null;
  const verb = match[1];
  const isNew = /^(?:start|create|build|make|set up|begin|get started with)$/.test(verb);
  const isExport = verb === 'export' || verb === 'download';
  const id = campaignId.exec(match[2])?.[1];
  if (id && isNew) return null;
  let name = match[2].replace(campaignId, '').replace(/^(?:my|our|the|an|a) /, '');
  if (isNew) name = name.replace(/^new /, '');
  if (isNew && /^(?:ad (?:to|two|2) text|ad2text) funnel$/.test(name)) return { verb: 'new' };
  if (isExport) name = name.replace(/ for another ai$/, '').replace(/ (?:playbook|instructions)$/, '');
  if (!id && !isExport) name = name.replace(/ for (?:my|our|this) (?:offer|consultation|business|product|service|event|webinar|book|course)$/, '');
  // "add to text" and "add the text" are common spoken mishearings of "ad to text".
  // Accept them only inside a complete command with an explicit action verb.
  if (!target.test(name)) name = name.replace(/\badd (?:to|the) text\b/, 'ad to text');
  if (!target.test(name)) name = name.replace(/ (?:campaign|project|workspace)$/, '');
  if (!target.test(name)) name = name.replace(/ now$/, '');
  if (id && (name === '' || /^(?:campaign|project|workspace)$/.test(name))) return { verb: isNew ? 'new' : isExport ? 'export' : 'resume', id };
  if (!target.test(name) && !(name === '87' && /^(?:run|use|open|start)$/.test(verb))) return null;
  return { verb: isNew ? 'new' : isExport ? 'export' : 'resume', ...(id && { id }) };
}
