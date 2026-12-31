# Admission Known Limitations V1

1. **Builder-acceptance density (confirmed):** Class-A-grade completed bars
   require an accepted delivery (dispatch + callback TRUE + delay ≤600s +
   point-in-time normalized event). The runtime dispatches only a sparse
   subset of bars (~450 of ~2,078 expected in the live window), so live
   windows measure ~78% "missing" against the step grid even though raw
   polls captured ~2,079 unique bars. This is conservative by canonical
   design; a future increment could admit on normalized-event completion
   with receipt-delay evidence instead of dispatch evidence.
2. **Live windows cannot reach ADMITTED yet (by design):** usage remains
   COLLECTED_UNASSESSED until terminal reconciliation, and live journals
   carry no verified market-type — both gates fail closed until the
   Class-A terminal path runs. Live preview is therefore advisory
   (decision + measurements), enforcement remains on the Class-A path.
3. **Freshness profile dependency:** if the saved market-data profile is
   unavailable, freshness_ok=False (BLOCKED) — fail-closed, but couples
   admission to profile provisioning.
4. **Dashboard accumulation index undercount:** `accumulation_status`
   health (index-based) reported ~13–14 unique/symbol vs ~3,700 journal
   deliveries for BTC at verification time. Admission decisions shown on
   the dashboard come from the admission store (correct), but the health
   counts beside them derive from the index. **Update (continuation):**
   root-caused to repair skipping unstamped historical rows; repair now
   attributes by session window / explicit pre-session bucket
   (`test_accumulation_index_repair_v1.py`, genuine-copy verification).
   Owner index backfills on next restart/repair cycle.
5. **Cross-process concurrency** beyond in-process BEGIN IMMEDIATE
   serialization is provided by SQLite locking but was not load-tested
   with concurrent processes.
6. **Market closures:** step-grid missing computation assumes continuous
   (24/7) trading — correct for Delta perpetuals in scope; equity-like
   symbols would need calendar awareness before admission use.
