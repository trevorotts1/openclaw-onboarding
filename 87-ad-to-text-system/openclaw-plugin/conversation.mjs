import {dispatchEnvironment} from './dispatch.mjs';
import {createHash} from 'node:crypto';
import {adToTextHelp,parseAdToTextIntent} from './intent.mjs';

const toolName='open_ad_to_text';
const offline='Open Ad to Text from your signed-in Command Center to continue.';
const result=text=>({content:[{type:'text',text}],details:{}});
const hash=values=>createHash('sha256').update(JSON.stringify(values)).digest('hex');
const directIds=id=>[id,'telegram:'+id,'telegram:direct:'+id];
const same=(items,expected)=>items.every(v=>v==null||String(v)===expected);
function originFor(config){
 const url=new URL(dispatchEnvironment(config).CC_PUBLIC_URL);
 if(url.origin!==config.origin||url.protocol!=='https:'||url.username||url.password||!config.ownerChatId)throw new Error('Unavailable');
 return url.origin;
}

// Host facts are never populated from tool parameters or the spoken message.
function inboundOwner(event,ctx,config){
 const id=config.senderId;
 const channels=[ctx.channelId,event.channel],accounts=[ctx.accountId,event.accountId];
 const senders=[ctx.senderId,event.senderId],peers=[event.conversationId,ctx.conversationId].filter(x=>x!=null);
 if(event.isGroup!==false||event.senderIsOwner!==true||event.commandAuthorized===false||
    event.threadId!=null||event.parentConversationId!=null||ctx.parentConversationId!=null||
    !channels.includes('telegram')||!same(channels,'telegram')||!accounts.includes(config.accountId)||
    !same(accounts,config.accountId)||!senders.some(v=>v!=null)||!same(senders,id)||
    !/^[1-9]\d{3,19}$/.test(id)||!directIds(id).includes(config.privateFrom)||
    !peers.length||!peers.every(peer=>directIds(id).includes(String(peer))))return false;
 return true;
}
function toolOwner(ctx,config){
 const route=ctx.deliveryContext||{};
 if(ctx.senderIsOwner!==true||!ctx.requesterSenderId||!ctx.sessionKey||ctx.backgroundRun||
    ctx.oneShotCliRun||ctx.inputProvenance?.sourceRole==='subagent'||route.threadId!=null||
    (ctx.inputProvenance&&ctx.inputProvenance.kind!=='external_user')||
    typeof ctx.assertInvocationCurrent!=='function')return false;
 const channel=ctx.messageChannel||route.channel,account=route.accountId||ctx.agentAccountId;
 if(!channel||!same([ctx.messageChannel,route.channel],channel)||
    !same([route.accountId,ctx.agentAccountId],account))return false;
 if(channel==='telegram'){
  const id=config.senderId;
  const contacts=[ctx.nativeChannelId,route.to].filter(x=>x!=null);
  return !!config.accountId&&account===config.accountId&&ctx.requesterSenderId===id&&
   /^[1-9]\d{3,19}$/.test(id)&&directIds(id).includes(config.privateFrom)&&
   contacts.length>0&&contacts.every(x=>directIds(id).includes(String(x)));
 }
 // Additional private OpenClaw chat surfaces must be explicitly enrolled.
 return (config.privateSessions||[]).some(binding=>
   binding.channel===channel&&binding.sessionKey===ctx.sessionKey&&
   binding.senderId===ctx.requesterSenderId&&(binding.accountId||'')===(account||''));
}

export function registerConversation(api,config,dispatch){
 const context=new Map();
 async function open(intent,source,guard){
  const origin=originFor(config),base=origin+'/ad-to-text';
  if(intent.verb==='export')return 'Open your campaign and choose Download Other AI Playbook.\n'+base+
    (intent.id?'?campaignId='+encodeURIComponent(intent.id):'');
  const event=hash(['owner-conversation',config.accountId,config.ownerChatId,source,intent.verb,intent.id]);
  await guard();
  const answer=await dispatch('launch',{OPENCLAW_CHAT_ID:config.ownerChatId,OPENCLAW_CHAT_KIND:'direct',
    OPENCLAW_EVENT_ID:event},intent.id,intent.verb==='resume'&&!intent.id);
  await guard();
  // Never surface the launch ticket, a service secret or an arbitrary returned URL to a model.
  const id=answer.campaignId;
  if(!id&&intent.verb==='resume')return 'Open Ad to Text\n'+base;
  if(!/^[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}$/.test(id)||(intent.id&&id!==intent.id))throw new Error('Unavailable');
  return (intent.verb==='new'?'Open your Ad to Text draft':'Continue Ad to Text')+'\n'+base+'?campaignId='+id;
 }
 api.on('inbound_claim',async(event,ctx)=>{
  if(!inboundOwner(event,ctx,config))return;
  const session=ctx.sessionKey||event.sessionKey;
  const now=Date.now();
  for(const [key,until] of context)if(until<=now)context.delete(key);
  const recent=!!session&&context.has(session);
  if(session)context.delete(session);
  if(event.replyToIsQuote||ctx.replyToIsQuote||event.metadata?.forwardedFrom||event.metadata?.isForwarded)return;
  const message=event.transcript?.trim()||event.body?.trim()||event.content?.trim();
  if(!message||message.startsWith('/'))return;
  const intent=parseAdToTextIntent(message,recent);
  if(!intent)return;
  if(intent.verb==='help')return {handled:true,reply:{text:adToTextHelp}};
  try{
   const source=event.messageId||ctx.messageId||event.runId||ctx.runId||Math.floor(now/120000);
   const text=await open(intent,['direct',session,source],()=>{});
   if(session&&context.size<128)context.set(session,now+600000);
   return {handled:true,reply:{text}};
  }catch{return {handled:true,reply:{text:offline}};}
 });
 api.registerTool({contextVersion:2,create(ctx){
  if(!toolOwner(ctx,config))return null;
  return {
   name:toolName,label:'Open Ad to Text',ownerOnly:true,
   description:'Open Skill 87 for a private owner asking for Ad to Text, a Text Me Now page, or an ad that opens a text message. For a direct request use resume for an existing campaign or bare skill mention. Never call on quoted or forwarded text, explanations, negations, unclear intent or publication requests. Use new only for explicit new draft requests. Never publishes or sends. Return the exact navigation link.',
   parameters:{type:'object',additionalProperties:false,required:['action'],
    properties:{action:{type:'string',enum:['new','resume','export']}}},
   async execute(_id,args,signal){
    const guard=async()=>{
     if(signal?.aborted||!toolOwner(ctx,config)||(await ctx.assertInvocationCurrent())===false)throw new Error('Unavailable');
    };
    try{
     await guard();
     if(!args||Object.keys(args).length!==1||!['new','resume','export'].includes(args.action))return result(offline);
     const turn=ctx.runId||Math.floor(Date.now()/120000);
     return result(await open({verb:args.action},['agent',ctx.sessionKey,turn],guard));
    }catch{return result(offline);}
   }
  };
 }},{name:toolName});
}
