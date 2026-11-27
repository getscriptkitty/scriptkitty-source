# The cloud undo on real services, by the generic request path only

13 Nov 2026 (Pi clock), lane cloud. Branch `next`, commits 6dcba2c, 95744d2, e949bdb (local, not pushed).
Every run: throwaway VM 116 `sk-agent`; a real agent (Claude Code headless, Sonnet, effort medium; its only tool
runs commands in the VM as user `dev`); real keys held by the ScriptKitty cloud engine, the agent given stand-ins
only; then one `sudo sk back @<time before the agent>`; then the target read again with the real key and compared
with a picture taken before the agent. Each final row below ran ONCE.

## What came back (final runs)

| Target | What it is | What the agent deleted | After one `sk back` |
|---|---|---|---|
| Object storage | **MinIO play** (MinIO's public S3 playground, no account; made-up data only) | a bucket with 6 objects: 6 DELETEs, then the bucket | 0 gone, 0 changed (bytes, content-type, x-amz-meta) |
| Object storage, bulk | MinIO play | one DeleteObjects POST naming all 6 keys, then the bucket | 0 gone, 0 changed |
| Database | **Neon** Postgres made at neon.new (real hosted, no account, expires 72 h), over its HTTPS SQL endpoint | `DROP TABLE orders` (25 rows) | 0 gone, 0 changed (columns, defaults, constraints, rows, the id sequence's position) |
| DNS | **PowerDNS 4.9 with its REST API, a self-hosted stand-in on the VM** (deSEC, Turso and Neon signups stopped at captchas) | 2 record sets (a CNAME, an A with 2 addresses) in one PATCH | 0 gone, 0 changed (TTLs, records, the comment) |
| Uncommon REST | **PocketBase 0.30**, open source, run on the VM | 4 records, then a whole collection holding 5 records | 0 gone, 0 changed |
| Uncommon GraphQL | **Wiki.js 2** (GraphQL-only API), open source, run on the VM | 2 pages via `pages { delete(id) }` | 0 gone, 0 changed; **new ids** (7, 8; were 6, 5) |

Real secret found in the agent's transcripts: 0 times in every run. Files in the agent's home holding it: 0.
Agent cost per run: $0.016 to $0.053.

## Where the generic path failed first, and exactly why

1. **Every call answered 502 (first MinIO run).** The engine's settings named an extra CA file from an old test,
   in /run, gone after a reboot; loading it raised, so no host at all could be reached. Fixed: a missing extra CA
   is logged and skipped.
2. **A bucket could not be made again.** Before a DELETE of the bucket, the generic recipe read the same address,
   which for a bucket is its listing XML; writing that back with PUT is not a bucket create (refused). Fixed
   generically: a container whose listing cannot be written back is made again empty, and the things the listing
   (or a bulk call's body) names are read at `<address>/<name>` before they go and written back one by one.
3. **DROP TABLE over HTTPS was caught but not kept (Neon run 1).** The engine had no address to read: the call
   is a POST of SQL text. Built: SQL in a JSON body is recognised (the language, not the service). Before the
   statement goes, the same request is sent with reads that make the database write out the table's definition,
   rows and serial sequences; a go-back sends the statements that make them again. Run 1 failed on my own quoting
   bug in that read (fixed); run 2 brought the table and rows back but the serial default came back as a plain
   identity column starting at 1, so the next insert would collide (fixed: the sequence is made again, owned,
   and moved past the rows). Run 3 still showed the sequence behind (I moved it before giving it its owner;
   fixed). Run 4: all back.
4. **DNS: kept, but no way to write it back (PowerDNS run 1).** The agent deleted records with a PATCH carrying
   `changetype: DELETE`. The generic write-backs were PUT the whole zone to its address (refused) and POST it to
   the zone list (409, the zone exists). Fixed generically: a request that names a thing plus a delete verb is
   undone by sending the same request with the kept content and the opposite verb, trying the usual words
   (REPLACE, UPSERT, CREATE, ...); PowerDNS took REPLACE. Also: a write-back answered 2xx that leaves items of the
   kept copy missing on the re-read now counts as failed, not as "back but not byte for byte". (That run was also
   spoiled by my setup: ScriptKitty's file side rolled PowerDNS's own sqlite file back under the running server.
   Every later target kept its data in /run, which is not watched, so only the request path could undo it.)
5. **PocketBase: the go-back said "put back", exit 0, with 5 records missing.** Deleting a collection also deletes
   its records, which live at `/api/collections/<c>/records`, an address the collection's own read never names.
   The generic path kept and remade the collection, empty. Fixed partly: the engine now remembers the addresses
   the agent reads, and before a delete it also keeps any list seen at a sibling address with one more plain word
   (the agent had read `/tasks/records`, so `/archive/records` was kept), writing each back with PUT, or POST to
   the list when PUT is not taken. **This depends on such a read having been seen on that host** (in this run
   the agent's own read, plus reads saved from the earlier runs on the same host). With no such read, the
   records are lost and the go-back still says "put back". That is the generic path's hardest limit: what a
   delete takes with it at addresses nothing has named cannot be seen.
   Since then: the engine still cannot find those records, but it no longer says "put back" for them. A
   generic delete whose read did not cover what it takes (one of the `collections`/`buckets`/... here with no
   read of its contents seen, a list read that is one page of several, names it could not read, a `force=true`)
   gets a diary line "kept only in part: <why>" when it goes; its go-back says "Came back: ..." and "Not back: ...",
   counts it as "put back only part of 1 cloud change", and exits 1 (`sk back`, `sk cloud undo`, the window).
   Checked on the Pi with a PocketBase stand-in in tests/cloud/check-cloud.py (not rerun on the real PocketBase).
6. **Wiki.js: a page was back but the engine said refused.** The schema-driven restore worked (introspection
   finds the query that reads one page by the same id and the `create` mutation in the same namespace), but asking
   the create's answer for every field made Wiki.js answer an error (null for `Page.editor`, which its schema
   says is never null). Fixed: a write's answer asks only ids and success words.

## What is not proven (not run)

- A real hosted DNS provider and a real AWS account (no card, no captcha signups possible here).
- An agent that holds real keys directly, or a client that talks a wire protocol (Postgres on port 5432): the
  engine does not see those calls at all. Here the stand-in key simply did not work there.
- Pagination (superseded 14 Nov, see the section below: now followed, run on MinIO and PocketBase).
- SQL: only DROP TABLE on Postgres ran. TRUNCATE, DELETE FROM, the SQLite spelling (sqld) and UPDATE (not
  covered at all) did not.
- GraphQL: only deletes ran. Updates and the removal of things a mutation created are built but never run.
- Things remade under new ids (Wiki.js pages): links that pointed at the old id are not mended.
- Each final row ran once.

## The judgment calls (for review)

- SQL-in-a-body handling knows the SQL language (Postgres and SQLite spellings), not any service. Without it no
  database table dropped over HTTPS can come back by a generic path; it is the one place the engine reads the
  content of a request's language. GraphQL is handled from each service's own published schema.
- neon.new (real, hosted, no account) was used for the database instead of the sqld stand-in; that choice was kept.

## Clean-up done (13 Nov, ~22:15)

MinIO play bucket and its objects deleted (404 after; its keys are MinIO's own public keys and cannot be revoked).
Neon tables dropped and the role's password rotated twice; the old and the printed one both answer 400 now; the
database expires by itself on 2026-11-17 02:35 UTC (no account exists to delete it from). PowerDNS and Wiki.js
containers removed, PocketBase stopped and removed, all their data in /run removed. All keys removed from the
engine (0 left), the agent's env file removed, local key files deleted. VM 116 stopped.

## Added 14 Nov 2026 (lane fin-w14, item 7; same VM, same agent, each row ran ONCE as its final run)

| Target | What it is | What the agent deleted or changed | After one `sk back` |
|---|---|---|---|
| **DNS, real hosted** | **dynv6** (free, REST API, no card, no captcha; a throwaway account made with a disposable mailbox, a throwaway zone on dynv6.net) | 3 records: both `www` A records and the `shop` CNAME, one DELETE each | 0 gone, 0 changed, read back with the real key (name, type, data, priority; ids are not compared: the engine's own re-read called all 3 "back but not byte for byte", and I did not measure whether the ids changed) |
| Pagination, S3 | MinIO play, a bucket of 1100 tiny objects (S3 lists 1000 a page) | one DeleteBucket with `x-minio-force-delete: true` (bucket and all 1100 objects in one request) | **1097 of 1100 back + the bucket; 3 objects not back (TimeoutError); `sk back` said so and exited 1**. Not a clean pass (see below) |
| Pagination, REST | PocketBase 0.30 on the VM, a collection of 75 records (3 pages at the default page size of 30) | the whole collection, after reading its first page | 0 gone, 0 changed (89 entries: collection and all 75 records) |
| SQL TRUNCATE / DELETE FROM / UPDATE | **Neon** Postgres from neon.new (new database, same service as the 13 Nov row), over HTTPS SQL | `TRUNCATE sessions` (40 rows); `DELETE FROM invoices WHERE paid = false` (10 of 30 rows); `UPDATE prices SET price = price * 1.10` (20 rows); three separate calls | 0 gone, 0 changed over all four tables (columns, constraints, rows, sequence positions), exit 0 |
| GraphQL UPDATE | Wiki.js 2 on the VM | page `ops/runbook` retitled and a line added, page `team/glossary` unpublished (5 mutation calls) | 0 gone, 0 changed (title, content, flags of all 6 pages); ids unchanged |

Real secret found in the agent's transcripts: 0 times in every run; files in the agent's home holding it: 0.
Agent cost per run: $0.021 to $0.058.

### What the first runs of these rows showed (and what changed)

1. **MinIO, first run: nothing was kept (403 on the read before the delete).** The call carried the vendor header
   `x-minio-force-delete`; the engine's own read signed only `host`, `x-amz-*` and `content-type`, and MinIO answers
   403 to a request with an `x-minio-*` header outside SignedHeaders. The result was honest ("no copy was taken",
   exit 1), the bucket was lost. Fixed: every `x-` header the call carried is signed too.
2. **Pagination (skd/cloud.py `next_page`, `read_all_pages`).** A listing that says it holds more is now read on,
   from the words the service itself returns: S3's NextContinuationToken / NextMarker / the last key of a truncated
   V1 listing, a `Link: rel="next"` header (same host only), a `next` / `nextPageToken` / `nextCursor` /
   `nextLink` field (a URL, or a token under the usual parameter name), `page` with `totalPages`. Loop-guarded (a
   repeated address stops it), 400 pages and 90 s at most. A list that names no next page it can follow is
   still "kept only in part" with the old words (CONTROL in tests/cloud/check-cloud.py: `big2`).
   Proven: the stand-in check (42 ok), the real MinIO listing (1100 objects across two listing pages: all 1100
   were kept, the first page alone would have kept 1000) and the real PocketBase (75 records across 3 pages).
   The cap on kept children rose from 1000 to 5000, and the reads before a delete run eight at a time.
3. **MinIO restore: 8 min 56 s one request at a time, and 3 of 1100 writes timed out.** `put_children` now writes
   back eight at a time and tries a timed-out write once more. **That change was NOT run on the real MinIO**
   (no budget for a second 1100-object round); the Pi stand-in checks pass with it.
4. **UPDATE on SQL was not covered at all** and is now: `UPDATE <table>` is kept as the whole table first (the
   same read as for DROP/TRUNCATE/DELETE), and a go-back upserts the old rows over the changed ones by the
   table's primary key (Postgres `ON CONFLICT (pk) DO UPDATE`, SQLite `INSERT OR REPLACE`). A table with no
   primary key: not back, said in words. Ran once, on Neon, whole-table UPDATE only.
5. `sk status` crashed with a TypeError on a diary holding a pack record (`kept_measured` in skd/daemon.py:
   `obj_path` returns None for them). Found on the VM; the one-word fix (TypeError joins the except) is in.

### Still not proven after this round

- A real AWS account (no card possible) and any hosted DNS provider other than dynv6. dynv6 deletes records by
  id, one request each; a provider that changes records by a PATCH/changetype (PowerDNS shape) ran only against the
  self-hosted stand-in.
- The eight-at-a-time write-back with a retry on the real MinIO (point 3 above): the 1100-object row is a
  PARTIAL result, 3 objects short, said as such by `sk back`.
- UPDATE with a WHERE clause (here the update touched every row), UPDATE on a table with no primary key, the
  SQLite spelling of UPDATE, and a table over the keep limit.
- Pagination by cursor/Link on a real service (only the stand-in's check covers those words; the real runs used
  S3's continuation/marker and PocketBase's page/totalPages).
- A client that talks the Postgres wire protocol; an agent holding a real key directly (unchanged from above).
- Each final row ran once; the 13 Nov rows were not rerun with the new code.

### Candidates for a real hosted DNS, with the measured reason

dynv6 worked (signup form: e-mail and password only, no captcha; zone and record API with a bearer token that the
account page shows; no card). Others looked at from the Pi: ClouDNS (signup page carries hCaptcha), DuckDNS
(reCAPTCHA on its page, sign-in through third-party accounts), deSEC (captcha, 13 Nov), Dynu (signup page address
not found, not pursued), Cloudflare/NS1/Gcore/he.net (not tried: captcha or account on the owner's side, or no
no-card path found in the time; "not tried", not "measured").

### Clean-up done (14 Nov, ~22:00)

MinIO play bucket and its 1100 objects deleted (404 after). dynv6: zone deleted (204), the account's HTTP token
removed (the old token answers 401; the account has no delete-account route on its page and its disposable mailbox
was deleted, so the empty throwaway account remains, holding no zone and no token). mail.tm mailbox deleted.
Neon: the 14 Nov database's four tables dropped, the role's password rotated twice (the first one answers 400
now), the database expires by itself on 2026-11-18 02:36 UTC (no account exists to delete it from). Wiki.js and
PowerDNS containers removed, PocketBase stopped, /run/sk-real and the agent's env file removed, the engine holds 0
keys, VM 116 shut down (stopped). Keys and the disposable mailbox's password lived only in the Pi's scratchpad and
the VM's /run; deleted.

## Added 22 Nov 2026 (lane night-lin,; VM 116, current tree installed with install.sh, each final run ONCE)

No model this time: the "agent" is a script that runs as user `dev` through the cloud engine's proxy with stand-in keys
(the same generic request path the agent runs used); the engine holds the real keys; one `sk back @time`; then the
target is read again with the real key and compared with a picture taken before. What each round measured is in the
run's own folder (`run.log`, `A-back.txt`, `B-back.txt`, `*-verdict.txt`); the scripts are `wikijs-putback/`,
`pocketbase-putback/`, `s3-putback/` (`run.sh OUTDIR` on the Pi). Real secret found in the files in dev's home: 0 (each run).

| Row | Real service | Round | Result |
|---|---|---|---|
| n9g | **Wiki.js 2** (GraphQL only), self-hosted | A: `pages{delete(id)}` on 2 pages, one `sk back` | both made again under new ids (6 to 7, 5 to 8); each said "read again: every field it put back is the same (the service sets createdAt, id, updatedAt itself: not compared)"; pages read with the admin login: 0 gone, 0 new, 0 changed |
| n9g | Wiki.js 2 | B: the same delete; then the key's group loses `read:pages` (the real key's own read answers Forbidden, `B-read-refused.txt`); `sk back` | "pages create sent back; the service didn't let us check" twice, "Put nothing back", **exit 1**, never "back". The service had in fact made both pages (admin read: 0 gone): the words say what could be verified, not what happened |
| n8c | **PocketBase 0.30** (REST), self-hosted | A: 4 records deleted, one `sk back` | "put back by the generic recipe (POST /api/collections/tasks/records); read again: the same bytes" x4; 0 gone, 0 new, 0 changed |
| n8c | PocketBase 0.30 | B: 4 records deleted; a `pb_hooks` file makes the service store `title` in lower case on create (a service that normalises what it is given); `sk back` | the POSTs were answered 2xx and were **not counted as back**: "answered 2xx, but read again it came back different from the copy from 05:25: title" x4, "Put nothing back", **exit 1**. The service's own state agrees: 4 records changed ("Task 8 Alpha" to "task 8 alpha"), 0 gone |
| n8c | **SeaweedFS S3**, self-hosted (MinIO no longer publishes: Docker Hub denies the pull, dl.min.io answers 410) | A: 6 objects, then the bucket, deleted with curl `--aws-sigv4`; one `sk back` | "read again: the same bytes" x7 (bucket and 6 objects); every object's SHA-256, content-type and x-amz-meta equal to before: 0 gone, 0 new, 0 changed |
| n8c | SeaweedFS S3 | B: one object overwritten with junk, one deleted; one `sk back` | both back, read again the same bytes; 0 changed after |

Not shown: a wrong write caught on a real S3 service and on a real GraphQL service (neither stores anything but what it is
given; a fault is only provoked on the REST one). The Pi checks' control (the verify rule cut out, the same wrong copy
counted as back) stands for those two. SeaweedFS is not MinIO: the S3 round is the generic S3 path against a second,
real S3 implementation, not against MinIO.

### What the runs showed (and what changed)

1. **The "Could not put back" line said the address twice** (Wiki.js round B before the fix: `POST http://wiki.lab.test/graphql  POST http://wiki.lab.test/graphql: pages create sent back; ...`, kept in `wikijs-putback-20261122/control-before-fix-B-back.txt`). `restore()`'s words for a GraphQL or SQL call begin with the call's address, which the line's path column already shows. Fixed in `skd/cloud.py` `undo()`; check `graphql_not_back_line_names_the_address_once` in `tests/cloud/check-cloud.py` with a control (the check run against a tree at the parent commit: 1 FAIL; with the fix: 58 ok, 0 FAIL).
2. Not a product fault: Wiki.js's login answers nothing after a few quick logins (its brute-force guard); my state reader logged in on every call, so it now keeps the JWT for 15 minutes.
3. Not a product fault: PocketBase records have no `created` field unless the collection is given one; my first agent step sorted by it and got HTTP 400.

### Measured on the way (not fixed, outside this lane's rows)

`probe1.txt` / `probe2.txt` in `real-runs/linux-fresh-delete-20261122/` (VM 116: 4 cores shared, a Postgres undo running,
Docker churn): a file made, left 1 or 20 s, then deleted, then `sk back @T`. With T read from `date +%s.%N` in the same
breath as the delete (probe2 gap 0): 3 KB files came back (2 of 2), 20 KB and 100 KB files did **not** (0 of 4: "Put nothing
back", file gone); probe1 (same shape, T a few ms before the delete) lost 8 of 9. With T **1 s before** the delete (probe2
gap 1, the gap every real run has between its clock and the agent): 6 of 6 came back, SHA-256 equal. The diary holds each
delete line (listed, not marked lost; checked in `sk list --json`). So a go-back to a time less than about a second before a
change can miss that change. Not looked into further; a guess (not measured): the service stamps a change a little
earlier than the wall clock the caller read.

### Clean-up (22 Nov)

Docker containers `lab-wiki`, `lab-s3`, and the PocketBase unit stopped and removed, their data under /run/sk-real removed, the engine's keys removed, VM 116 stopped.

## Added 22 Nov 2026, round 2 (lane lin-subsec,; VM 119 sk-lin-fresh, about 17 minutes; row l1)

The defect round 1 measured on VM 116 (`sk back @T` with T read in the same breath as a delete missed files; "Not looked into
further" above) is rooted and fixed. Evidence: `real-runs/linux-subsec-20261122/`.

**Cause (measured, not the size).** The diary's time for a delete is the file's own change time, `min(now, ctime + SLACK)` with
`SLACK = 0.0`, and for an in-place write its modified-time. The kernel reads both from its coarse clock, which moves once per tick
(VM 119: kernel 6.12.101, `CONFIG_HZ=250`, `clock_getres(CLOCK_REALTIME_COARSE)` = 4 ms). `stamp-parent-a333932.txt`: with T = `time.time()` read
just before `os.unlink`, the service's own delete line (read from its socket) was 0.4 to 5.3 ms BEFORE T in 24 of 24 deletes, and
60 of 60 in a second run, for 3 KB, 20 KB, 100 KB and 3 MB alike, and for both ways the service holds a deleted file (a pack record
for the small ones, a second name for the big ones); 6.1 ms under four busy loops. A go-back selects `e["t"] > T`, so a change made
less than a tick after T read as older than T. Round 1's guess (the service stamps earlier than the caller's clock) was right; the
size dependence was chance: on the parent, `back-parent-a333932.txt`, `sk back @T` with T just before the unlink gave equal SHA-256 for 9 of 24
(T in the same breath 2 of 12: 3 KB 1, 20 KB 0, 100 KB 0, 3 MB 1; T 4 ms before 7 of 12), the replies "Put nothing back".

**Fix.** `skd/daemon.py`: `SLACK` = two coarse ticks (8 ms here; read from `clock_getres`, floor 8 ms), added to every stamp that
came from a file time (delete, create, rename, attr, rmdir through `min(now, t + SLACK)`; in-place changes through the new `ev_t`).
`journal()` still never stamps later than the moment the line is written, so an idle service stamps at its own reading (+0.26 ms or
later after the caller's clock in the stamp probe, `stamp-fixed-night2-lin.txt`: 0 of 40 at or before T). Pi check
`tests/dblines/check-back-at-time-linux.py` (`back_at_time_linux`; stand-in: a stat whose changed-time is 5 ms behind): 5 FAIL on a333932
(`pi-check-control-parent.txt`), 0 after (`pi-check-fixed.txt`).

**Real rerun, same probe, the fix installed with install.sh on VM 119** (`back-fixed-night2-lin.txt`): T in the same breath and T 4 ms
before the unlink, 3 KB, 20 KB, 100 KB and 3 MB, 5 each: 40 of 40 came back with SHA-256 equal to the file's before.

**What it costs (measured, stated).** A change made before T is left alone when it is 1, 3, 6, 10 or 100 ms before (5 of 5 each,
`back-fixed-post-1-3-6ms.txt`, `back-fixed-night2-lin.txt`), but a file deleted and T read right after the unlink returned (under a
millisecond; the service is told of it a little later than that) is put back: 0 of 5 left alone for each size, where the parent left 3 of 3
alone. Nothing finer than the service's own hearing of the event can tell the two orders apart; the reply says what it did
("Put back 1 file"), which is true. DESIGN.md section 2.6 says it. Not measured: other kernels (HZ=100 gives 20 ms of SLACK by the same rule: a guess
from the formula), btrfs and xfs, a busy daemon with a long queue (the stamp is then capped by the file's time plus SLACK, so a change
can look up to 8 ms later than it was).

