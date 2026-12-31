"""Layout-verification stand-in for the application API (port 8789).
Serves SYNTHETIC FIXTURE data in the real snapshot schema so the real dashboard.html
(served by the real PaperMonitoringServer on 8788) can be rendered. Not runtime data."""
import json, math, time, random
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
random.seed(7)
now=int(time.time())
def candles(base,n=60):
    out=[];p=base
    for i in range(n):
        o=p;c=o*(1+random.uniform(-.004,.004));h=max(o,c)*(1+random.uniform(0,.002));l=min(o,c)*(1-random.uniform(0,.002))
        out.append({"timestamp":now-(n-i)*60,"open":round(o,2),"high":round(h,2),"low":round(l,2),"close":round(c,2),"volume":round(random.uniform(5,90),2),"closed":True,"freshness_gate_enabled":True});p=c
    return out
def trades():
    rows=[];eq=[]
    for i in range(34):
        sym="BTCUSDT" if i%3 else "ETHUSDT";pnl=round(random.gauss(.8,9),2)
        rows.append({"trade_id":f"T{1000+i}","symbol":sym,"strategy_id":"breakout_v1" if i%4 else "range_fade_v1","direction":"LONG" if i%2 else "SHORT","entry_time":now-86400*(34-i)-3600,"exit_time":now-86400*(34-i),"pnl":pnl,"status":"CLOSED","quantity":0.02,"entry":97000+i*10,"exit_price":97000+i*10+pnl*50,"initial_stop_loss":96800+i*10,"take_profit":97400+i*10})
    return rows
T=trades()
def curve(sym):
    v=1000.0;pts=[[0,v]]
    for t in T:
        if t["symbol"]==sym: v+=t["pnl"];pts.append([len(pts),round(v,2)])
    return pts
def rep(sym):
    ts=[t for t in T if t["symbol"]==sym];w=sum(1 for t in ts if t["pnl"]>0);net=sum(t["pnl"] for t in ts)
    eq=[p[1] for p in curve(sym)];pk=eq[0];dd=0
    for e in eq: pk=max(pk,e);dd=min(dd,e-pk)
    return {"total_trades":len(ts),"wins":w,"losses":len(ts)-w,"breakeven":0,"net_profit":round(net,2),"expectancy":round(net/len(ts),3),"win_rate":round(100*w/len(ts),1),"profit_factor":1.34,"max_drawdown":round(dd,2),"max_drawdown_percent":round(100*dd/1000,2),"total_modeled_costs":12.4,"cost_basis":"modeled","equity_curve":curve(sym)}
def sub(sym,recv,status): return {"status":status,"received":recv,"delivered":max(0,recv-2),"duplicates":1,"out_of_order":0,"reconnect_attempts":0 if status=="CONNECTED" else 3,"last_seen_at":now-4 if recv else None,"last_closed_at":now-31 if recv else None}
def ws(data,src="fixture"): return {"availability":"AVAILABLE","observed_at":"fixture","source":src,"reason":"","data":data}
caps=[{"name":n,"status":s,"source_reference":ref,"limitations":lim,"runtime_available":ra,"implementation":im,"verification":ve,"runtime_availability":"AVAILABLE" if ra else "UNAVAILABLE","data_readiness":dr,"reason":""} for n,s,ref,lim,ra,im,ve,dr in [
 ("PAPER market-data feed","IMPLEMENTED_LIMITED","core/market_data",'Receipt is not admission',True,"PARTIAL","LIMITED VERIFICATION","STALE"),
 ("Lifecycle fencing","IMPLEMENTED_LIMITED","core/lifecycle","Single-writer lease only",True,"PARTIAL","LIMITED VERIFICATION","UNKNOWN"),
 ("Option-chain explorer","PLANNED","No option-chain service","Not wired",False,"PLANNED","UNVERIFIED","UNSUPPORTED"),
 ("Live execution","BLOCKED","Disabled by policy","LIVE NO-GO",False,"BLOCKED","UNVERIFIED","UNSUPPORTED"),
 ("Research experiment registry","PLANNED","No registry connected","Not wired",False,"PLANNED","UNVERIFIED","UNSUPPORTED"),
 ("Performance analytics","IMPLEMENTED_LIMITED","core/analytics","Realized only",True,"PARTIAL","LIMITED VERIFICATION","INCOMPLETE")]]
OV={"mode":"PAPER","workspaces":{
 "health":ws({"lifecycle_state":"RUNNING","engine_started":True,"control_thread_alive":True,"last_error":None}),
 "runtime":ws({s:{"instrument_id":i,"exchange":"DELTA","product_type":"PERPETUAL","processed_bars":120,"rejected_market_data_candles":0,"market_data_gate_enabled":True,"balance":1000,"equity":1000+rep(s)["net_profit"],"open_position":s=="BTCUSDT","retired":False,"subscription_status":sub(s,812,"CONNECTED")} for s,i in [("BTCUSDT","BTC-1"),("ETHUSDT","ETH-1")]}),
 "data":ws({"subscriptions":{"enabled":True,"symbols":["BTCUSDT","ETHUSDT"],"statuses":{"BTCUSDT":sub("BTCUSDT",812,"CONNECTED"),"ETHUSDT":sub("ETHUSDT",0,"RECONNECTING")}},"market":{"BTCUSDT":{},"ETHUSDT":{}},"processed_closed_candles":{"BTCUSDT":candles(97000),"ETHUSDT":candles(3400)}}),
 "signals":ws({}),"orders":ws({}),
 "strategies":ws({"paper_execution_enabled":False,"definitions":{"breakout_v1":{"strategy_id":"breakout_v1","name":"Breakout Momentum","strategy_version":"1.4.0","metadata_version":"2","status":"REGISTERED","runtime_wired":True,"policy_version":"p3","symbols":["BTCUSDT","ETHUSDT"],"timeframes":["1m","5m"],"policy_source":"GLOBAL_DEFAULT","policy":{"rr_numerator":0.5,"rr_denominator":3}},"range_fade_v1":{"strategy_id":"range_fade_v1","name":"Range Fade","strategy_version":"0.9.2","metadata_version":"1","status":"REGISTERED","runtime_wired":False,"symbols":["BTCUSDT"],"timeframes":["15m"]}}}),
 "positions":ws({"BTCUSDT":{"open_trades":[{"trade_id":"T2001","strategy_id":"breakout_v1","direction":"LONG","quantity":0.02,"entry":97120.5,"initial_stop_loss":96800,"stop_loss":97010,"take_profit":98080,"status":"OPEN"}]}}),
 "trades":ws({"completed":T,"performance":{"per_symbol":{"BTCUSDT":rep("BTCUSDT"),"ETHUSDT":rep("ETHUSDT")}},"persisted_history":{"available":True,"strategy_performance":{"complete":True,"groups":[]}}}),
 "risk":ws({"account":{"currency":"UNKNOWN","margin_mode":"per-instrument"},"policy":{"rr":"0.5:3","max_open_positions":1}}),
 "lifecycle":ws({"available":True,"records":[{"runtime":"BTCUSDT","events":[{"created_at":"fixture","event_type":"ORDER_FILLED","record_id":"o1"}],"unresolved_orders":[],"unresolved_candles":[],"rejections":[]}]}),
 "audit":ws({"events":[]}),
 "operations":ws({"health":{"lifecycle_state":"RUNNING","engine_started":True,"control_thread_alive":True,"last_error":None},"workers":{"coverage":"PARTIAL","workers":[],"available":True},"controls_enabled":False,"lifecycle_stores":[{"name":"BTCUSDT"},{"name":"ETHUSDT"}],"errors":[]}),
 "research":ws({"artifacts":[],"local_candle_datasets":{"datasets":[],"unreadable_count":0,"unsupported_count":0}}),
 "capabilities":ws(caps)}}
P=["workstation.read","market_data.read","paper_account.read","strategies.read","research.read","performance.read","risk.read","audit.read","operations.read","capabilities.read"]
class H(BaseHTTPRequestHandler):
    protocol_version="HTTP/1.1"
    def log_message(self,*a):pass
    def _s(self,obj,code=200):
        b=json.dumps(obj).encode();self.send_response(code)
        for k,v in [("Content-Type","application/json"),("Content-Length",len(b)),("Access-Control-Allow-Origin","http://127.0.0.1:8788"),("Access-Control-Allow-Headers","Authorization, Content-Type"),("Access-Control-Allow-Methods","GET, POST, OPTIONS")]:self.send_header(k,str(v))
        self.end_headers();self.wfile.write(b)
    def do_OPTIONS(self):self._s({})
    def do_POST(self):
        n=int(self.headers.get("Content-Length",0));self.rfile.read(n);self._s({"data":{"session_token":"fixture-session"}})
    def do_GET(self):
        p=self.path.split("?")[0].replace("/api/workstation/v1","")
        r=time.strftime("%Y-%m-%dT%H:%M:%SZ",time.gmtime())
        if p=="/setup/status":self._s({"data":{"initial_admin_required":False,"runtime_freshness":{"status":"CURRENT"}}})
        elif p=="/overview":self._s({"data":OV,"response_at":r})
        elif p=="/session":self._s({"data":{"application_role":"ADMIN","operator_id":1,"expires_at":"fixture"}})
        elif p=="/permissions":self._s({"data":{"granted":P}})
        else:self._s({"data":{}},404)
ThreadingHTTPServer(("127.0.0.1",8789),H).serve_forever()
