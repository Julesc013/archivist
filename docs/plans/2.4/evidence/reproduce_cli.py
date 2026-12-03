import os
import json, platform, sqlite3, subprocess, sys, tempfile
from pathlib import Path
ROOT=Path(os.environ.get("ARCHIVIST_REVIEW_ROOT", str(Path(__file__).resolve().parents[4])))
report={"commit":subprocess.check_output(["git","rev-parse","HEAD"],cwd=ROOT,text=True).strip(),"python":sys.version,"sqlite":sqlite3.sqlite_version,"platform":platform.platform(),"scope":"Temporary local no-payload fixtures; no production source edits or media access","cases":[]}
with tempfile.TemporaryDirectory(prefix="archivist24-ux-cli-") as temp:
    base=Path(temp)
    cases=[("transport_write",{"bundles":[],"media":[]}), ("scan",{"root":str(base/"missing-source"),"backend":"filesystem"})]
    for action,args in cases:
        argfile=base/(action+".json");argfile.write_text(json.dumps(args))
        command=[sys.executable,str(ROOT/"archivist.py"),"--workspace",str(base/(action+"-workspace")),"--quiet","--json","jobs","submit",action,"--arguments",str(argfile),"--yes","--run"]
        run=subprocess.run(command,cwd=ROOT,capture_output=True,text=True,timeout=15)
        data=json.loads(run.stdout) if run.stdout else {}
        report["cases"].append({"action":action,"argv":command,"exit_code":run.returncode,"state":data.get("state"),"error":data.get("error"),"approval_in_arguments":"approval" in data.get("arguments",{}),"stderr":run.stderr})
print(json.dumps(report,indent=2))
