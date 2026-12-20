const chip=(label,c='')=>`<span class="chip ${c}">${esc(label)}</span>`;
const box=(label,n,text)=>`<div class="panel stack" style="gap:7px"><small>${esc(label)}</small><div class="num">${esc(n)}</div><small>${esc(text)}</small></div>`;
const get=k=>$(k).value,put=(k,s)=>$(k).innerHTML=s;
const filterRows=(rows,q)=>{let terms=q.toLowerCase().trim().split(/\s+/);return rows.filter(x=>{let line=Object.values(x).join(' ').toLowerCase();return terms.every(t=>line.includes(t))})};
const table=(head,rows)=>`<div class="scroll" tabindex="0"><table><thead><tr>${head.map(t=>'<th>'+esc(t)+'</th>').join('')}</tr></thead><tbody>${rows.map(row=>'<tr>'+row.map(x=>'<td>'+x+'</td>').join('')+'</tr>').join('')||`<tr><td colspan="${head.length}">No results. Try fewer filters.</td></tr>`}</tbody></table></div>`;
const note=(text,c='')=>`<div class="note ${c}">${esc(text)}</div>`;
const printButton='<button onclick="window.print()">Print</button>';
document.body.insertAdjacentHTML('afterbegin',`<header><div class="wrap mast"><div class="mark">Archivist</div><small>3.0 &nbsp;/&nbsp; Beta 1 design review &nbsp;·&nbsp; 20 December 2026</small><div class="right row"><button id="theme">Dark view</button>${printButton}</div></div></header><nav><div class="wrap">${all('main [data-nav]').map(el=>`<a href="#${el.id}">${esc(el.dataset.nav)}</a>`).join('')}</div></nav>`);
document.body.insertAdjacentHTML('beforeend','<footer>Archivist 3.0 · Design review · Live inventory at build time · Offline reference, no host operations · 20 December 2026</footer><div id="toast" role="status" hidden></div>');
$('theme').onclick=()=>{const d=document.documentElement.dataset.theme!=='dark';activeTheme(d?'dark':'light');$('theme').textContent=d?'Light view':'Dark view'};
function activeNav(){let block=all('main [data-nav]').filter(e=>e.getBoundingClientRect().top<140).at(-1)||document.querySelector('main [data-nav]');for(let a of all('nav a'))a.classList.toggle('active',a.hash==='#'+block.id)}
addEventListener('scroll',activeNav,{passive:true});activeNav();
document.addEventListener('click',e=>{const b=e.target.closest('[data-copy]');if(b)copyText($(b.dataset.copy).textContent)});
