const fs=require('node:fs');
const root=process.env.ARCHIVIST_REVIEW_ROOT || require('node:path').resolve(__dirname,'../../../..');
const source=fs.readFileSync(root+'/tests/gui_state.test.cjs','utf8');
const prefix=source.slice(0,source.indexOf('\n(async () => {'));
const fixture=new Function('require','__dirname',prefix+'\nreturn {harness,descendants};')(require,root+'/tests');
(async()=>{
 const h=fixture.harness();
 const record={id:'task-fixture',action:'scan',state:'COMPLETE',attempt_count:1,progress:{phase:'Aggregate',done:2,total:2,unit:'entries',elapsed_seconds:1,idle_seconds:0,events:[]}};
 h.respond(()=>[record]);h.api.S.view='jobs';
 await h.api.openJobs(0);
 const before=fixture.descendants(h.node('jobs-list'),'BUTTON').find(b=>b.textContent==='Details and events');before.focus();
 const initial=h.node('jobs-list').contains(before);
 await h.api.polling();
 const after=fixture.descendants(h.node('jobs-list'),'BUTTON').find(b=>b.textContent==='Details and events');
 const report={commit:require('node:child_process').execFileSync('git',['rev-parse','HEAD'],{cwd:root,encoding:'utf8'}).trim(),scope:'Shipped app.js executed through repository minimal-DOM harness; structural node retention only, no renderer or screen-reader claim',focused_node_initially_attached:initial,original_focused_control_attached_after_one_poll:h.node('jobs-list').contains(before),control_identity_retained:before===after,scheduled_poll_intervals_ms:[...h.timers.values()].map(x=>x.ms),native_browser_attempt:'Not executed: Playwright browser payload absent and /usr/bin/chromium points to missing /usr/lib/chromium/chromium; no dependencies downloaded'};
 console.log(JSON.stringify(report,null,2));
})().catch(e=>{console.error(e);process.exitCode=1;});
