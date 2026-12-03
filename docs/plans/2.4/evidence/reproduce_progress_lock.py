import subprocess
import os
import json,sys,tempfile,threading,time
from pathlib import Path
from unittest import mock
ROOT=Path(os.environ.get("ARCHIVIST_REVIEW_ROOT", str(Path(__file__).resolve().parents[4])));sys.path.insert(0,str(ROOT))
from archivist.application import Application
from archivist.jobs import Coordinator
from archivist.store import Store
report={'commit':subprocess.check_output(['git','rev-parse','HEAD'],cwd=ROOT,text=True).strip(),'scope':'Controlled temporary SQLite EXCLUSIVE interval in DELETE mode; same coordinator list/control methods used by HTTP; no storage-I/O latency or universal bound claimed'}
locked=threading.Event();release=threading.Event();listed=threading.Event();controlled=threading.Event();output={}
def worker(store,action,args,progress):
    progress.phase('Controlled SQL lock',None,'items')
    store.db.execute('BEGIN EXCLUSIVE')
    locked.set()
    if not release.wait(5):raise RuntimeError('Reproducer release deadline')
    store.db.rollback()
    progress.check()
    return {'fixture':True}
with tempfile.TemporaryDirectory(prefix='archivist24-ux-lock-') as temp, mock.patch('archivist.compat.sqlite3.sqlite_version_info',(3,40,1)):
    app=Application(Path(temp)/'workspace');app._write=worker;c=Coordinator(app)
    try:
        ident=c.submit('scan',{'root':str(Path(temp)),'backend':'filesystem'})
        assert locked.wait(5)
        def list_job():
            started=time.monotonic()
            try:output['list_rows']=len(c.list())
            except Exception as e:output['list_error']=str(e)
            finally:output['list_seconds']=time.monotonic()-started;listed.set()
        def control_job():
            started=time.monotonic()
            try:output['gui_control']=c.control(ident,'cancel')
            except Exception as e:output['gui_control_error']=str(e)
            finally:output['gui_control_seconds']=time.monotonic()-started;controlled.set()
        t=threading.Thread(target=list_job);t.start();time.sleep(.12)
        u=threading.Thread(target=control_job);u.start();time.sleep(.4)
        output['gui_control_completed_while_list_blocked']=controlled.is_set()
        started=time.monotonic();output['direct_stop']=Application.request_job_control(app.workspace,ident,'cancel');output['direct_stop_seconds']=time.monotonic()-started
        time.sleep(.4);release.set();t.join(5);u.join(5)
        report.update(output)
    finally:
        release.set();c.close()
print(json.dumps(report,indent=2))
