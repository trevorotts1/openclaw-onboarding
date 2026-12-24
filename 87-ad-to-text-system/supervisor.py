"""Generate private supervisor definitions for an authorized deployment. Starts nothing."""
from pathlib import Path
import json
import os
import sys
import re
from isolation import check_lane, private

ROOT = Path(__file__).resolve().parent
os.umask(0o077)


def main():
    config = json.load(sys.stdin)
    interpreter = Path(config["python"])
    state = Path(config["stateDir"])
    output = Path(config["destination"])
    if not all(path.is_absolute() for path in (interpreter,state,output)) or not state.is_dir():
        raise ValueError("Use an existing absolute private state directory")
    private(state,True)
    if not re.fullmatch("[A-Za-z0-9_-]{1,64}",config["installationKey"]):
        raise ValueError("Use a unique installation label")
    identity = None
    if not interpreter.is_file() or not os.access(interpreter,os.X_OK):
        raise ValueError("Use the installed service interpreter")
    apps = []
    for name, entry, args in (("writer","worker.py",["serve"]),("visits","relay.py",[]),
                              ("receiver","receiver.py",[]),("backfill","daily.py",[])):
        env = Path(config["envFiles"][name])
        if not env.is_absolute():
            raise ValueError("Use absolute secret file references")
        settings = json.loads(private(env).read_text())
        current = check_lane(name,settings)
        if identity is not None and identity!=current:
            raise ValueError("Mixed installation settings")
        identity = current
        if name!="visits" and settings["AD_TO_TEXT_CRM_STATE_DIR"]!=str(state):
            raise ValueError("Mixed durable state")
        apps.append({"name":"ad-to-text-"+name+"-"+config["installationKey"],
                     "cwd":str(ROOT),"script":str(interpreter),"interpreter":"none",
                     "args":["-B",str(ROOT/"service.py"),str(env),name,entry,*args],
                     "instances":1,"autorestart":True,"restart_delay":30000,
                     "max_restarts":8,"kill_timeout":40000,
                     "error_file":str(state/(name+".err")),"out_file":str(state/(name+".log"))})
    output.mkdir(mode=0o700,exist_ok=False)
    (output/"ecosystem.config.cjs").write_text("module.exports = "+json.dumps({"apps":apps},indent=2)+"\n")


if __name__=="__main__":
    main()
