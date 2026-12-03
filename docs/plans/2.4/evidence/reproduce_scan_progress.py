import subprocess
import os
import contextlib,json,sys,tempfile
from pathlib import Path
from unittest import mock
ROOT=Path(os.environ.get("ARCHIVIST_REVIEW_ROOT", str(Path(__file__).resolve().parents[4])));sys.path.insert(0,str(ROOT))
from archivist.application import Application
from archivist import inventory
from archivist.progress import Progress
observations=[];p=Progress();read_total=0;original=inventory.regular_source
class ObservedStream:
    def __init__(self, stream):self.stream=stream
    def read(self,*args):
        global read_total
        block=self.stream.read(*args);read_total+=len(block)
        if block:
            state=p.state();observations.append({'actual_bytes_read':read_total,**{k:state[k] for k in ('phase','unit','done','total','path')}})
        return block
    def fileno(self):return self.stream.fileno()
@contextlib.contextmanager
def observed_source(*args,**kwargs):
    with original(*args,**kwargs) as (stream,opened):yield ObservedStream(stream),opened
with tempfile.TemporaryDirectory(prefix='archivist24-ux-hash-') as temp:
    base=Path(temp);source=base/'source';source.mkdir();(source/'large.bin').write_bytes(b'Z'*(8*1024*1024));app=Application(base/'workspace')
    with mock.patch.object(inventory,'regular_source',observed_source):result=app.call('scan',{'root':str(source),'backend':'filesystem','hash_files':True},p)
report={'commit':subprocess.check_output(['git','rev-parse','HEAD'],cwd=ROOT,text=True).strip(),'scope':'Real 8 MiB file and actual scan; wrapper observes progress without altering reads or delays; no physical throughput claim','state':result['state'],'samples':observations}
print(json.dumps(report,indent=2))
