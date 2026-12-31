import sys,time,types
sys.path.insert(0,"/home/claude/work/ORIGINAL-QUANTENGINE-17dec")
from core.monitoring.paper_workstation import PaperMonitoringServer
class Eng: _runtimes={}
srv=PaperMonitoringServer(Eng(),types.SimpleNamespace(),token="fixture-monitor-token",port=8788)
srv.serve_forever_threaded();print("real PaperMonitoringServer on 8788",flush=True)
time.sleep(600)
