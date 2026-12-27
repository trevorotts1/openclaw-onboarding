import {dispatchEnvironment} from './dispatch.mjs';
import {registerConversation} from './conversation.mjs';
import {createHash} from 'node:crypto';
import {execFile} from 'node:child_process';
import {fileURLToPath} from 'node:url';
import {setTimeout as sleep} from 'node:timers/promises';

const entry=fileURLToPath(new URL('../ad-to-text-entry.sh',import.meta.url));
const fallback={text:'Open Ad to Text from your own Command Center.'};
const help={text:'Use /adtext new, /adtext resume or /adtext export. Add a campaign ID after resume or export to choose a particular campaign.'};
function runDispatch(config,action,metadata,id,resumeLatest=false){
 return new Promise((resolve,reject)=>{
  const child=execFile('/bin/sh',[entry,action],{
   env:{PATH:'/usr/local/bin:/usr/bin:/bin',...dispatchEnvironment(config),...metadata},timeout:30000,maxBuffer:16384,windowsHide:true
  },(error,stdout)=>{
   if(error)return reject(new Error('Command unavailable'));
   try{resolve(JSON.parse(stdout));}catch{reject(new Error('Response unavailable'));}
  });
  child.stdin.on('error',()=>reject(new Error('Command interrupted')));
  child.stdin.end(JSON.stringify({campaignId:id,resumeLatest}));
 });
}
export default {
 id:'ad-to-text-owner',
 name:'Ad to Text owner commands',
 register(api){
  const config=api.pluginConfig??{};
  const dispatch=(...args)=>runDispatch(config,...args);
  registerConversation(api,config,dispatch);
  api.registerCommand({
   name:'adtext',description:'Start, resume or export an Ad to Text campaign',
   agentPromptGuidance:[
    'Skill 87 is Ad to Text. For a private owner asking by name, skill number, or intent to make an ad open an SMS draft, use open_ad_to_text. Use resume for a bare name or to continue and new only for a requested new campaign. Use the exact returned link. Never ask the owner to type a command or give you credentials.',
    'For explanations, quotations, unrelated advertising, ambiguous goals or requests to send, spend or publish, do not launch. Explain or clarify. The owner reviews changes in the private app.'
   ],
   acceptsArgs:true,requireAuth:true,
   async handler(ctx){
    const assertOwnerCurrent=ctx.assertOwnerCurrent;
    try{
     const sender=String(ctx.senderId??''),peer=String(ctx.from??'');
     if(!ctx.isAuthorizedSender||ctx.senderIsOwner!==true||typeof assertOwnerCurrent!=='function'||
        ctx.channel!=='telegram'||!config.accountId||ctx.accountId!==config.accountId||
        !/^[1-9]\d{3,19}$/.test(sender)||sender!==config.senderId||peer!==config.privateFrom||
        ![sender,'telegram:'+sender,'telegram:direct:'+sender].includes(peer)||
        ctx.messageThreadId!=null||ctx.threadParentId!=null||ctx.threadId!=null||ctx.parentConversationId!=null||
        ctx.isGroup===true||
        (ctx.chatType&&ctx.chatType!=='direct')||!config.ownerChatId)return fallback;
     if((await ctx.assertOwnerCurrent())===false)return fallback;
     const origin=new URL(dispatchEnvironment(config).CC_PUBLIC_URL);
     if(origin.protocol!=='https:'||origin.origin!==config.origin||origin.username||origin.password)return fallback;
     const match=/^(new|resume|open|export)(?:\s+([a-f0-9-]{36}))?$/i.exec(String(ctx.args??'').trim());
     if(!match)return help;
     const action=(match[1].toLowerCase()==='open'?'resume':match[1].toLowerCase()),id=match[2]?.toLowerCase();
     if(action==='new'&&id)return help;
     if(action==='export')return {text:id?'Open your campaign and choose Download Other AI Playbook. '+origin.origin+'/ad-to-text?campaignId='+encodeURIComponent(id):'Choose the campaign and select Download instructions. '+origin.origin+'/ad-to-text'};
     // Some command transports lack a stable provider event ID. Fold repeated
     // identical commands into one two-minute window on those transports.
     const event=createHash('sha256').update(JSON.stringify(['telegram',ctx.accountId,peer,action,id,
         ctx.messageId??ctx.eventId??Math.floor(Date.now()/120000)])).digest('hex');
     const metadata={OPENCLAW_CHAT_ID:config.ownerChatId,OPENCLAW_CHAT_KIND:'direct',OPENCLAW_EVENT_ID:event};
     if((await ctx.assertOwnerCurrent())===false)return fallback;
     const launch=await dispatch('launch',metadata,id,action==='resume'&&!id);
     const url=new URL(launch.url);
     if(url.origin!==origin.origin||url.pathname!=='/ad-to-text'||url.username||url.password)return fallback;
     if(launch.paired&&!launch.opened){
      await sleep(5500);
      if((await ctx.assertOwnerCurrent())===false)return fallback;
      try{
       const ack=await dispatch('opened',metadata,id);
       if(ack.opened===true&&launch.campaignId&&ack.campaignId===launch.campaignId)launch.opened=true;
      }catch{/* Keep the one-use link when the acknowledgement lookup fails. */}
     }
     if((await ctx.assertOwnerCurrent())===false)return fallback;
     return launch.opened?{text:'Your campaign opened on your linked device.'}:
      {text:'Open my campaign\n'+url.href};
    }catch{return fallback;}
   }
  });
 }
};
