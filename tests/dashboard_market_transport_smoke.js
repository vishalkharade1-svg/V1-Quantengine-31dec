"use strict";
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const html = fs.readFileSync(path.join(__dirname,"..","core","monitoring","dashboard.html"),"utf8");
const start = html.indexOf("function feedRows(){");
const end = html.indexOf("\nfunction signalRows(",start);
assert.ok(start>=0 && end>start,"feedRows source exists");
const snapshot={data:{subscriptions:{symbols:["SOLUSDT"],statuses:{SOLUSDT:{status:"RECONNECTING",received:0,delivered:0}}},transport:{transport_mode:"DELTA_PUBLIC_REST",endpoint:"https://api.delta.exchange",environment:"GLOBAL_PRODUCTION",symbols:[{symbol:"SOLUSDT",status:"LAST_POLL_OK",polls:10,poll_age_seconds:1,candle_age_seconds:2,provider_rows_received:2400,provider_rows_validated:2400,provider_rows_admitted:2,provider_rows_rejected:0,dispatch_rejections:1,dispatch_rejections_by_reason:{MARKET_DATA_VOLUME_UNAVAILABLE:1},last_dispatch_reason:"MARKET_DATA_VOLUME_UNAVAILABLE",callback_return_false:1,delivery_records_written:2,last_callback_result:"FALSE",empty_primary_windows:1,fallback_windows_used:1,last_fallback_days:2,delivered_closed_candles:1,last_provider_response_at:1797879300,last_closed_candle_delivery_at:1797879300}]},market:{},runtime:{SOLUSDT:{starting_balance_explicit:false,strategy_processing_blocked_for_starting_capital:true}}}};
const feedRows=new Function("payload","safeObject","lastSeen","receiptAgeLabel",html.slice(start,end)+";return feedRows;")(
 key=>key==="data"?snapshot.data:key==="runtime"?snapshot.data.runtime:null,
 value=>value&&typeof value==="object"?value:{},
 value=>value==null?"No event":String(value),
 value=>value==null?"No event":"fresh",
);
const [row]=feedRows();
const verdictStart=html.indexOf("function feedVerdict(rows){");
const verdictEnd=html.indexOf("\nfunction renderOverview(",verdictStart);
const feedVerdict=new Function(html.slice(verdictStart,verdictEnd)+";return feedVerdict;")();
assert.equal(row.symbol,"SOLUSDT");
assert.equal(row.status,"LAST_POLL_OK","REST poll state must override unused socket subscription state");
assert.equal(feedVerdict([row]).state,"REST DATA AVAILABLE");
assert.equal(row.provider_rows_received,2400);
assert.equal(row.provider_rows_admitted,2);
assert.equal(row.provider_rows_validated,2400);
assert.equal(row.polls,10);
assert.equal(row.candle_age_seconds,2);
assert.equal(row.fallback_windows_used,1);
assert.equal(row.last_fallback_days,2);
assert.equal(row.transport_delivered_closed,1);
assert.equal(row.last_dispatch_reason,"MARKET_DATA_VOLUME_UNAVAILABLE");
assert.deepEqual(row.dispatch_rejections_by_reason,{MARKET_DATA_VOLUME_UNAVAILABLE:1});
assert.equal(row.callback_return_false,1);
assert.equal(row.last_callback_result,"FALSE");
assert.equal(row.delivery_records_written,2);
assert.equal(row.starting_balance_explicit,false);
assert.equal(row.strategy_processing_blocked_for_starting_capital,true);
snapshot.data.transport.symbols[0].status="STALE_CANDLE";
const staleRow=feedRows()[0];
assert.equal(staleRow.status,"STALE_CANDLE","stale REST candles must remain visible after successful polls");
assert.equal(feedVerdict([staleRow]).state,"STALE");
assert.match(html,/Selected market-data endpoint/);
assert.match(html,/WebSocket and subscription acknowledgement are not used/);
assert.match(html,/Provider rows received/);
assert.match(html,/Candle age seconds/);
assert.match(html,/Dispatch rejections/);
assert.match(html,/Dispatch rejections by reason/);
assert.match(html,/Last dispatch reason/);
assert.match(html,/Runtime callback returned false/);
assert.match(html,/Last runtime callback result/);
assert.match(html,/Durable delivery records written/);
assert.match(html,/Starting balance explicit/);
assert.match(html,/Blocked awaiting starting capital/);
assert.match(html,/Wider-window retries/);
assert.match(html,/market-data\/provider-history\//);
assert.match(html,/sourceLabel\+" candle view/);
assert.match(html,/not admitted to PAPER/);
console.log("dashboard market transport smoke passed");
