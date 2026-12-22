# 0077 — SPX options data and the PUT check (A6 step 6a)

Date: 2026-12-22. Status: accepted (owner, 22 Dec: "move on to options, lets continue building"; "yes buy the SPX data"; SPX holdout from 1 December 2024).

**Why SPX first.** Step 6a's exit test (`11-options.md`) is reproducing Cboe's PutWrite (PUT) and BuyWrite (BXM) indices from raw data. PUT needs only option data plus free public inputs, so it is checked first. BXM also needs the S&P 500's daily dividends and its 11:30-13:30 VWAP, which this purchase does not include; it comes after PUT. The owner asked about Nasdaq options: the NQ data bought earlier is futures only. NDX index options and options on the NQ future are about as cheap per year (sample days quoted 22 Dec) and can follow once the PUT check holds; Cboe's only Nasdaq benchmark (BXN) is a buy-write with the same dividend gap.

**Data bought** (Databento OPRA.PILLAR, pay as you go, personal use; each request quoted by `metadata.get_cost` first, cap $40 set with the owner):

| Folder | What | Quoted |
|---|---|---|
| `SPX.OPT/cbbo-1m-close/` | every SPX contract's consolidated BBO in the record stamped at the close (16:00 New York; 13:00 on half days), every XNYS session 2013-04-01 to 2026-12-18 | $25.71 |
| `SPX.OPT/cbbo-1m-close-1315/` | half days: the record stamped 13:15, when SPX options stop trading | $0.10 |
| `SPX.OPT/trades-1130/` | every SPX trade 11:30-12:00 New York on the 165 roll dates | $2.90 |
| `SPX.OPT/cbbo-1m-1100/` | SPX quotes stamped 11:00 on roll dates | $1.15 |
| `SPX.OPT/definition/` | instrument definitions on roll dates | $1.38 |
| `SPXW.OPT/cbbo-1m-1100/` | SPXW quotes stamped 11:00 on roll dates, for the S&P 500 before 11:00 | $2.55 |
| `SPX.OPT/cbbo-1m-1200/` | SPX quotes stamped 12:00 on the six roll dates whose new put did not trade 11:30-12:00 (bought after the first result, owner: "go for it") | $0.04 |

$33.83 in all. A first quote of $58.30 (two closing minutes) was over the cap and nothing was bought; Databento prices a one-minute request the same as a two-minute one, so one record per close was kept. Files are DBN with zstd as delivered, in `~/algoverify-data/databento/OPRA.PILLAR/<parent>/`, with `SHA256SUMS`, `REQUEST.txt` and (for SPX) `condition.json`.

**Free inputs** in `~/algoverify-data/cboe/put-inputs-20261222/` (`REQUEST.txt` names every URL, `SHA256SUMS` every file): Cboe's SET (SOQ) values from its Index Settlement Values data, 1998 on (the JSON behind the page, fetched through a browser because Cboe refuses plain clients; 2013-2019 are HTML tables, a December 2014 heading wraps its text in a tag, and from 2026 SET also settles SPXO weeklies, which are left out by description); the Treasury's 4-week and 13-week bank discount rates; Cboe's SPX, PUT and BXM daily closes; copies of the PUT and BXM methodology PDFs.

**New dependencies:** `databento-dbn` (Databento's decoder, Apache-2.0) and `zstandard`. DBN is binary and compressed; decoding it is not a few lines.

**Snapshot** (`pipeline/marketdata/index_options.py`, `make snapshot-spx`): sessions with the instant their closing quotes are stamped (16:00, or 13:15 on half days, reading the methodology's "last bid and ask reported before 4:00 p.m." literally), every SPX contract's closing BBO, roll-date trades, 11:00 SPX and SPXW quotes, SET values and bill rates, all cut at `data_end` (2024-11-29, the last session before the holdout). Every raw file read is checked against its folder's `SHA256SUMS`. A session without quotes stamped at its close, a roll date without trades or a month without SET is refused; the snapshot never holds a crossed quote. A missing bid is null, never zero.

**What the real data showed, and how each case is handled** (all found by the builder refusing; each handling is in the code, tested, and listed in the manifest or the check's output):

- *Empty half-day files.* On 2023-07-03, 2023-11-24, 2024-07-03, 2024-11-29 and 2024-12-24 the 13:15 file holds symbol mappings and no records, though Databento marks those days available. Only there, the record stamped at the 13:00 market close is used; the session's close instant says 13:00 and the manifest lists the days (`half_days_closed_at_1300`; four fall before `data_end`). A 13:15 file with records but none at 13:15 is still refused.
- *Identical trade records.* Before 2023 one print's fills can be identical records: same contract, nanosecond, exchange and sequence number, sizes such as 200, 200, 200, 300. Nothing tells them apart, and they are fills, so every record is kept, numbered by its row in the raw file.
- *Empty quote sides.* OPRA's consolidated BBO shows no bid or no offer as price 0 with size 0 (size 0 never comes with a price in 2013-2024). Such a side is read as missing; read as 0, a missing offer would have valued a put at half its bid. A priced side with size 0 is refused.
- *Crossed quotes.* One in 2013-2024: the May 2015 1700 put at the 17 April 2015 close, bid 0.45, ask 0.40, far from any strike PUT holds. Both sides are set missing and the quote is listed in the manifest (`crossed_quotes_blanked`).

**The PUT calculation** (`engine/put_reference.py`) follows the methodology's equations (1a)-(14), with these readings, each stated in the code:

- After a third roll everything is in three-month bills (equation (6) prices the whole balance at `K/(1+R3)`); on other rolls a payoff is paid from one-month bills first, then three-month bills, and the premium goes into one-month bills (equations (9)-(12)).
- R1 and R3 "to the next roll date" are compounded at the roll date's USBR over the calendar days to the next roll. Daily accrual uses the previous close's USBR; a day without a Treasury rate uses the last one, at most a week old.
- The strike: the SPX put strike listed for the next monthly expiry closest to but not greater than the S&P 500 before 11:00, which is taken from put-call parity on the nearest SPXW expiry at 11:00 (the strike where |call - put| is smallest, carry ignored; the expiry is the same day, or a few days away early in the history).
- The sale price is the VWAP of the new put's trades from 11:30 to 12:00. Cboe excludes trades OPRA codes as late, cancelled or spread legs; Databento's trade records do not carry OPRA's sale condition, so all trades are averaged. When the put did not trade in the window (6 of 139 rolls: 2013-06, 2015-01, 2015-03, 2020-03, 2022-06, 2024-08), Cboe takes the last bid before 12:00; that is the record stamped 12:00 (the same convention as the 16:00 close), bought for those six days and kept in the snapshot's `quotes_1200` table (format 2). The first result used the 11:00 bid instead; the 12:00 bid moved the final ratio from 0.9916 to 1.0048 and halved the largest level gap.
- A day on which the held put has no two-sided closing quote (20 of 2,895 days, 4 with neither side, 16 with an ask only, some 50.00 to 80.00 wide in 2020) is left unpriced: Cboe takes the last bid and ask before 4:00 p.m., which the 16:00 record alone cannot give. The daily mark feeds no state (N, M1 and M3 change only on rolls), so no other day's level changes; the comparison leaves those days out and counts them.
- SPX monthlies were listed with the Saturday after the third Friday as expiry until February 2015; a contract expiring on the roll date or up to two days after is that month's.
- The calculation starts on a third roll date from cash and is compared with Cboe's PUT rebased at that close (`pipeline/put_check.py`, `make put-check`). Cboe's values after the snapshot's last session are not read.

**Tested.** `tests/engine/test_put_reference.py`: a hand-worked four-roll sequence (third roll, a payoff paid from three-month bills, one paid from one-month bills) done with exact fractions outside the code; equation (4) against a hand value; accrual at the previous close's rate; an ordinary roll with rates; the strike, VWAP and parity rules; refusals. Nine planted bugs (R3 multiplied, payoff not from M1, today's rate, strike strictly below, no third roll, premium dropped, R1 missing, R3 missing, R3 on a 28-day term) were each caught. `tests/pipeline/marketdata/test_opra.py`: OSI symbols, quotes and trades from DBN files written in the test, a zero bid kept, no bid missing, unmapped ids and wrong schemas refused. `test_put_inputs.py`: roll dates (Good Friday, Juneteenth), SET from both formats including a tagged heading and an SPXO row, bill rates, closes, refusals. `test_index_options.py`: a synthetic month built, written and read back; `data_end` cuts every table; a close stamped a minute early, a changed raw file, a roll without trades, a missing SET and a changed table refused; the PUT check's spot, strike, VWAP and closing marks, never a same-strike SPXW decoy. Five of six planted bugs there were caught; the sixth (taking the spot from SPX as well as SPXW) changes nothing, because on a roll date the SPX monthly has expired. Each handling above has its own tests (an empty 13:15 file, one with the wrong stamp, none at all; an identical second fill counted in the VWAP; empty sides; a crossed quote blanked and listed; a roll priced at its own strike's 12:00 bid, and refused without one; a day with no offer and one with no bid left unpriced, every other level unchanged), and eight more planted bugs were each caught (fallback on a wrong stamp, the empty file's checksum skipped, identical fills dropped, only the bid blanked, the crossed record dropped, the ask taken for the bid, a neighbouring strike's bid, a missing bid read as zero), and two more for the 12:00 bid (the 11:00 table used, the ask taken).

**Result on the real data** (22 Dec; snapshot `165be55e...`, 2013-04-01 to 2024-11-29; computed from 100 on the first third roll, 21 June 2013, against Cboe's PUT rebased there; 2,875 common days, 139 rolls):

| Measure | Value |
|---|---|
| Final level, ours / Cboe's | 1.0048 (0.48% higher after 11.4 years) |
| Annual return, ours / Cboe's | 7.71% / 7.66% |
| Tracking error of daily returns, annualised | 0.39% |
| Largest level gap on any day | 0.76% |
| Largest one-day return gap | 0.39% |

The step 6a tolerance is the owner's to set; until then this is a measurement, not a pass.

**Not done yet.** The tolerance for the exit test (the owner's); the holdout copy (the 2025-02-19 close file maps one instrument id to two symbols, which the reader refuses: to look at before that copy is built); LEAN's index-option path; BXM.
