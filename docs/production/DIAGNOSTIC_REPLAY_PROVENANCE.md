# Diagnostic replay provenance

The Research Lab records the selected dataset SHA-256, source row order,
strategy and policy versions, date window, configured starting balance,
commission, slippage, tick size, gap handling and funding schedule choice.
The report also records the Python and platform identity and a fingerprint
of selected on-disk replay components. These fingerprints cover the listed
files only and do not establish the complete loaded environment.

New reports embed the configuration in the saved result artifact. Reading a
report checks that the embedded configuration agrees with the saved job.
Older reports are labelled LEGACY_JOB_ONLY when their configuration comes
from the job record.

Strictly ascending and strictly descending source timestamps are supported.
Descending rows are reversed in memory for chronological replay. The original
dataset bytes and SHA-256 remain unchanged. Duplicate and mixed-order
timestamps are rejected.

The configured zero-cost mode retains the backtester's legacy order-cost
handling. It does not establish venue fees or slippage. No funding schedule
is supplied by this diagnostic workflow.

A local diagnostic replay of the latest 300 rows of
BTCUSDT_1m_oos_topup.json completed with zero closed trades. The exported
report is in reports/diagnostic_replay_20261221T091429Z_5ab5d25c.json.
The run used an unverified local cache and does not establish an edge.
