import subprocess
import os
import json,sys,tempfile,threading,time
from pathlib import Path
ROOT=Path(os.environ.get("ARCHIVIST_REVIEW_ROOT", str(Path(__file__).resolve().parents[4])));sys.path.insert(0,str(ROOT))
from archivist.application import Application
from archivist.jobs import Coordinator
ready=threading.Event();release=threading.Event()
class Controlled:
    def __init__(self,workspace):self.workspace=workspace
    def call(self,action,args,progress):
        progress.phase('Controlled wait',None,'items');ready.set()
        if not release.wait(5):raise RuntimeError('Reproducer deadline')
        return {'fixture':True}
with tempfile.TemporaryDirectory(prefix='archivist24-ux-follow-') as temp:
    app=Application(Path(temp)/'workspace');c=Coordinator(Controlled(app.workspace))
    try:
        ident=c.submit('scan',{});assert ready.wait(5)
        time.sleep(1.2)
        direct=app.call('job',{'job_id':ident})['progress'];live=c.list(ident)[0]['progress']
        fields=('phase','elapsed_seconds','idle_seconds','finished')
        report={'commit':subprocess.check_output(['git','rev-parse','HEAD'],cwd=ROOT,text=True).strip(),'scope':'Controlled no-counter wait, no payload; compares actual journal/CLI read with coordinator/GUI live overlay','journal_read_used_by_cli_follow':{k:direct[k] for k in fields},'coordinator_read_used_by_gui':{k:live[k] for k in fields}}
    finally:release.set();c.close()
print(json.dumps(report,indent=2))
