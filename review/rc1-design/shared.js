const DATA=@@DATA@@, $=id=>document.getElementById(id), all=(q,el=document)=>[...el.querySelectorAll(q)], esc=x=>String(x??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const num=(n,p=2)=>Number(n).toLocaleString('en-AU',{maximumFractionDigits:p}),gb=n=>n>=1000?num(n/1000,3)+' TB':n>0&&n<1?num(n*1000,3)+' MB':num(n,3)+' GB';
const option=(value,label,chosen,disabled=false)=>`<option value="${esc(value)}" ${String(chosen)===String(value)?'selected':''} ${disabled?'disabled':''}>${esc(label)}</option>`;
const opts=(rows,value)=>rows.map(r=>Array.isArray(r)?option(r[0],r[1],value,r[2]):option(r,r,value)).join('');
const quote=(val,shell='sh')=>{const s=String(val);return /^[A-Za-z0-9_.:/@,+-]+$/.test(s)?s:"'"+s.replaceAll("'",shell==='ps'?"''":"'\"'\"'")+"'"}; 
const cmd=(argv,shell='sh')=>argv.map(x=>quote(x,shell)).join(' ');
let toastTimer;
function notify(s){const t=$('toast');if(!t)return;t.textContent=s;t.hidden=false;clearTimeout(toastTimer);toastTimer=setTimeout(()=>t.hidden=true,3500)}
async function copyText(text){try{await navigator.clipboard.writeText(text);notify('Copied')}catch{const a=document.createElement('textarea');const host=document.querySelector('dialog[open]')||document.body;host.append(a);a.value=text;a.select();let ok=false;try{ok=document.execCommand('copy')}catch{}a.remove();if(ok)notify('Copied');else window.prompt('Copy the selected text',text)}}
const F=DATA.profiles||{},fmts=F.formats||[],media=F.media||[],fmt=id=>fmts.find(f=>f[0]===id),method=id=>F.methods[id]||['Unavailable','',0,0,0];
const medium=code=>media.find(m=>m[0]===code)||media.at(-1);
function mediaLabel(m){return m[2]?`${m[0]} · LTO-${m[1]}${m[3]==='Data'?'':' '+m[3]} · ${gb(m[2])}`:m[3]}
const suffix=(format,compression)=>'.'+fmt(format)[4]+method(compression)[1];
function mediaRule(code,drive,transport,access='write'){
  const [,g,,kind]=medium(code);drive=Number(drive);
  if(kind==='Cleaning')return ['block','Cleaning media cannot carry data.'];
  if(!g||!drive)return ['block','Identify the drive and cartridge first.'];
  if(!['ltfs','raw'].includes(transport))return ['block','Choose a known transport.'];
  if(transport==='ltfs'&&(g<5||drive<5))return ['block','This generation has no LTFS partition profile.'];
  const pair=code==='M8'?drive===8:drive===10?g===10:drive>=8?g===drive||g===drive-1:g<=drive&&g>=Math.max(1,drive-(access==='read'?2:1));
  if(!pair)return ['block','Drive and recording generation do not match for this operation.'];
  if(kind==='WORM'&&access==='write')return ['block','WORM writing needs a separately qualified append and finalisation profile.'];
  if(code==='M8')return ['hold','LTO-8 only. Confirm recorded Type M density separately.'];
  return ['pass','Generation pair fits. Identity, drive firmware, transport and capacity still need live checks.']
}
function fileSave(name,content,type='text/plain'){
 const b=new Blob([content],{type});const url=URL.createObjectURL(b),a=document.createElement('a');a.href=url;a.download=name;document.body.append(a);a.click();a.remove();setTimeout(()=>URL.revokeObjectURL(url),1000)
}
const pal=['#207b70','#5783cd','#9b79c9','#d38a44','#369dac','#d06f83','#879a40','#7584a1'];
const cap=(s)=>s.charAt(0).toUpperCase()+s.slice(1);
function activeTheme(v){document.documentElement.dataset.theme=v}
function linkSources(){return F.references.map(([label,url])=>`<a href="${esc(url)}" target="_blank" rel="noreferrer">${esc(label)} ↗</a>`).join('')}

