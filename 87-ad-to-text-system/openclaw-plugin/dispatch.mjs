import {createHash} from 'node:crypto';
import {closeSync,constants,fstatSync,openSync,readFileSync,realpathSync,statSync} from 'node:fs';
import {dirname,isAbsolute} from 'node:path';

const required=[
 'CC_PUBLIC_URL','AD_TO_TEXT_PYTHON','AD_TO_TEXT_TENANT_ID','AD_TO_TEXT_INSTALLATION_ID',
 'AD_TO_TEXT_LOCATION_ID','AD_TO_TEXT_COMPANY_ID','AD_TO_TEXT_WORKSPACE_ID',
 'AD_TO_TEXT_CRM_PERMISSION_REVISION','AD_TO_TEXT_DISPATCH_SECRET'
];
const allowed=new Set([...required,'SSL_CERT_FILE','TMPDIR','AD_TO_TEXT_ACCESS_FILE']);
function check(value){
 if(!value)throw new Error('Owner connection unavailable');
}
function restricted(stats){
 return stats.uid===process.getuid()&&(stats.mode&0o077)===0;
}

// No shared gateway environment is read or mutated. Re-read on every invocation
// so removing or replacing a role file immediately revokes the existing entry.
export function dispatchEnvironment(config){
 const path=config.dispatchFile;
 check(isAbsolute(path)&&realpathSync(path)===path&&restricted(statSync(dirname(path))));
 const fd=openSync(path,constants.O_RDONLY|constants.O_NOFOLLOW|constants.O_NONBLOCK);
 try{
  const stats=fstatSync(fd);
  check(stats.isFile()&&stats.nlink===1&&restricted(stats)&&stats.size>0&&stats.size<=16384);
  const bytes=readFileSync(fd);
  check(createHash('sha256').update(bytes).digest('hex')===config.dispatchSha256);
  const lane=JSON.parse(bytes.toString('utf8'));
  check(Object.entries(lane).every(([key,v])=>allowed.has(key)&&typeof v==='string'&&!v.includes('\0')));
  check(required.every(key=>lane[key]&&lane[key].trim()===lane[key]));
  check(isAbsolute(lane.AD_TO_TEXT_PYTHON)&&/^[a-f0-9]{64}$/.test(lane.AD_TO_TEXT_DISPATCH_SECRET));
  const origin=new URL(lane.CC_PUBLIC_URL);
  check(origin.protocol==='https:'&&origin.origin===lane.CC_PUBLIC_URL&&origin.origin===config.origin);
  check(config.senderId===config.ownerChatId&&/^[1-9][0-9]{3,19}$/.test(config.senderId));
  return lane;
 }finally{closeSync(fd);}
}
