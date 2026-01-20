#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import argparse
import sys
from datetime import datetime, timedelta, timezone

import psycopg2
from psycopg2.extras import execute_values


# --- CONFIG DB LOCAL ---
DB_LOCAL = {
    "host": "127.0.0.1",
    "port": "5432",
    "dbname": "noc_dashboard",
    "user": "noc",
    "password": "admin1234",
}

# --- CONFIG DB REMOTE (OpenBMP) ---
DB_REMOTE = {
    "host": "10.160.222.189",
    "port": "5432",
    "dbname": "openbmp",
    "user": "openbmp",
    "password": "openbmp",
}


def get_dual_timestamp():
    utc_now = datetime.now(timezone.utc)
    wib_now = utc_now + timedelta(hours=7)
    return f"[TIME] {wib_now.strftime('%Y-%m-%d %H:%M:%S')} WIB | {utc_now.strftime('%Y-%m-%d %H:%M:%S')} UTC"


def log(msg: str):
    print(msg, flush=True)


def fetch_existing_monitoring_keys(cur_l):
    """
    Return set of tuples (asn, remote_ip) existing in local monitoring_state.
    """
    cur_l.execute("SELECT asn, remote_ip FROM monitoring_state;")
    return set(cur_l.fetchall())


def fetch_existing_flap_keys(cur_l, since_days: int):
    """
    Basic dedup key for flapping_logs:
    (asn, remote_ip, event_time)
    We only load last N days to keep memory reasonable.
    """
    cur_l.execute(
        """
        SELECT asn, remote_ip, event_time
        FROM flapping_logs
        WHERE event_time > NOW() - INTERVAL %s;
        """,
        (f"{int(since_days)} DAYS",),
    )
    return set(cur_l.fetchall())


def fetch_existing_recovery_keys(cur_l, since_days: int):
    """
    Basic dedup key for recovery_logs:
    (asn, remote_ip, down_start, up_time)
    """
    cur_l.execute(
        """
        SELECT asn, remote_ip, down_start, up_time
        FROM recovery_logs
        WHERE down_start > NOW() - INTERVAL %s;
        """,
        (f"{int(since_days)} DAYS",),
    )
    return set(cur_l.fetchall())


def safe_merge(
    local_asn: int,
    days: int,
    dry_run: bool,
    allow_state_update: bool,
    seed_email: bool,
    email_recipient: str,
    email_limit: int,
):
    log("[*] Starting SAFE MERGE (V3.0 - InsertOnly + SkipExisting)")
    log(f"[*] {get_dual_timestamp()}")
    log(f"[*] Params: local_asn={local_asn}, days={days}, dry_run={dry_run}, allow_state_update={allow_state_update}, seed_email={seed_email}")

    conn_l = None
    conn_r = None

    try:
        conn_l = psycopg2.connect(**DB_LOCAL)
        conn_r = psycopg2.connect(**DB_REMOTE)
        conn_l.autocommit = False

        with conn_l.cursor() as cur_l, conn_r.cursor() as cur_r:
            # 0) Load existing local keys (so we can insert only)
            log("[0/5] Loading existing local keys for skip logic...")
            existing_ms = fetch_existing_monitoring_keys(cur_l)
            existing_flap = fetch_existing_flap_keys(cur_l, days)
            existing_recov = fetch_existing_recovery_keys(cur_l, days)

            log(f"    - monitoring_state keys: {len(existing_ms)}")
            log(f"    - flapping_logs recent keys: {len(existing_flap)}")
            log(f"    - recovery_logs recent keys: {len(existing_recov)}")

            # 1) SNAPSHOT PEERS dari remote
            log("[1/5] Fetching snapshot peers from OpenBMP...")
            cur_r.execute(
                """
                SELECT
                    p.peer_as,
                    p.peer_addr::text,
                    LOWER(p.state::text) AS state,
                    p.timestamp,
                    COALESCE(p.name, '') AS peer_name,
                    COALESCE(ia.as_name, ia.org_name, 'Partner') AS org_name
                FROM bgp_peers p
                LEFT JOIN info_asn ia ON p.peer_as = ia.asn
                WHERE p.local_asn = %s
                  AND p.peer_as <> %s
                """,
                (local_asn, local_asn),
            )
            peers = cur_r.fetchall()
            log(f"    - Remote snapshot rows: {len(peers)}")

            # 2) INSERT ONLY ke monitoring_state (skip existing)
            log("[2/5] Merging snapshot into local monitoring_state (INSERT ONLY, skip existing)...")
            ms_insert_rows = []
            for (peer_as, peer_addr, state, ts, peer_name, org_name) in peers:
                key = (peer_as, peer_addr)
                if key in existing_ms:
                    # existing -> skip (do not reduce/overwrite local)
                    continue

                s = (state or "down").strip().lower()
                if s not in ("up", "down"):
                    s = "down"
                down_start = ts if s == "down" else None

                ms_insert_rows.append((peer_as, peer_addr, s, down_start, ts))

            if ms_insert_rows:
                execute_values(
                    cur_l,
                    """
                    INSERT INTO monitoring_state (asn, remote_ip, current_state, down_event_start, last_checked)
                    VALUES %s
                    ON CONFLICT (asn, remote_ip) DO NOTHING
                    """,
                    ms_insert_rows,
                    page_size=500,
                )
            log(f"    - Inserted monitoring_state: {len(ms_insert_rows)} (skipped {len(peers) - len(ms_insert_rows)})")

            # OPTIONAL: update state for existing entries if explicitly allowed
            if allow_state_update:
                log("    - allow_state_update=ON: Updating state/last_checked for existing peers...")
                ms_update_rows = []
                for (peer_as, peer_addr, state, ts, peer_name, org_name) in peers:
                    s = (state or "down").strip().lower()
                    if s not in ("up", "down"):
                        s = "down"
                    down_start = ts if s == "down" else None
                    ms_update_rows.append((peer_as, peer_addr, s, down_start, ts))

                # UPSERT but keep local down_event_start if already set
                execute_values(
                    cur_l,
                    """
                    INSERT INTO monitoring_state (asn, remote_ip, current_state, down_event_start, last_checked)
                    VALUES %s
                    ON CONFLICT (asn, remote_ip) DO UPDATE
                    SET current_state = EXCLUDED.current_state,
                        last_checked = EXCLUDED.last_checked,
                        down_event_start = COALESCE(monitoring_state.down_event_start, EXCLUDED.down_event_start)
                    """,
                    ms_update_rows,
                    page_size=500,
                )

            # 3) archived_manual_logs as mapping (INSERT ONLY best effort)
            # Karena tabel tidak punya unique key selain id, kita dedup dengan cek existing map (asn, peer_ip) via query ringan.
            log("[3/5] Seeding archived_manual_logs mapping (INSERT ONLY, best-effort dedup)...")
            cur_l.execute("SELECT asn, peer_ip FROM archived_manual_logs;")
            existing_aml = set(cur_l.fetchall())

            aml_rows = []
            now_naive = datetime.now(timezone.utc).replace(tzinfo=None)
            for (peer_as, peer_addr, state, ts, peer_name, org_name) in peers:
                key = (peer_as, peer_addr)
                if key in existing_aml:
                    continue

                aml_rows.append(
                    (
                        peer_as,
                        peer_name if peer_name else f"AS{peer_as}",
                        org_name if org_name else "Partner",
                        peer_addr,
                        None,
                        None,
                        None,
                        now_naive,
                        "SYSTEM_MERGE_V3.0",
                        "openbmp_sync",
                        "ACTIVE_SYNC",
                        "inventory_seed",
                    )
                )

            if aml_rows:
                execute_values(
                    cur_l,
                    """
                    INSERT INTO archived_manual_logs
                        (asn, peer_name, org_name, peer_ip, ixp_name, mute_reason, muted_at, archived_at,
                         handled_by, source_sync, final_status, notes)
                    VALUES %s
                    """,
                    aml_rows,
                    page_size=500,
                )
            log(f"    - Inserted archived_manual_logs: {len(aml_rows)}")

            # 4) EVENT LOG reconstruction (insert-only with dedup)
            log("[4/5] Reconstructing flapping/recovery (INSERT ONLY, dedup recent keys)...")
            cur_r.execute(
                f"""
                SELECT
                    p.peer_as,
                    p.peer_addr::text,
                    l.timestamp,
                    LOWER(l.state::text) AS state,
                    COALESCE(ia.as_name, ia.org_name, 'Partner') AS org_name,
                    COALESCE(p.name, '') AS peer_name
                FROM peer_event_log l
                JOIN bgp_peers p ON l.peer_hash_id = p.hash_id
                LEFT JOIN info_asn ia ON p.peer_as = ia.asn
                WHERE l.timestamp > NOW() - INTERVAL '{int(days)} DAYS'
                  AND l.state IN ('up', 'down')
                  AND p.peer_as <> %s
                ORDER BY p.peer_as, p.peer_addr, l.timestamp ASC
                """,
                (local_asn,),
            )
            raw_events = cur_r.fetchall()
            log(f"    - Remote events fetched: {len(raw_events)}")

            temp_down_tracker = {}
            flap_rows = []
            recov_rows = []

            for asn, ip, ts, state, org_name, peer_name in raw_events:
                sid = f"{asn}|{ip}"
                state = (state or "").strip().lower()

                if state == "down":
                    temp_down_tracker[sid] = (ts, org_name, peer_name)
                elif state == "up" and sid in temp_down_tracker:
                    down_ts, org_name2, peer_name2 = temp_down_tracker[sid]
                    up_ts = ts
                    gap = (up_ts - down_ts).total_seconds()

                    if gap < 300:
                        key = (asn, ip, down_ts)
                        if key not in existing_flap:
                            flap_rows.append((asn, ip, down_ts, int(gap)))
                    else:
                        key = (asn, ip, down_ts, up_ts)
                        if key not in existing_recov:
                            name = peer_name2 if peer_name2 else f"AS{asn}"
                            recov_rows.append((asn, ip, name, down_ts, up_ts, int(gap / 60)))

                    del temp_down_tracker[sid]

            if flap_rows:
                execute_values(
                    cur_l,
                    """
                    INSERT INTO flapping_logs (asn, remote_ip, event_time, gap_seconds)
                    VALUES %s
                    """,
                    flap_rows,
                    page_size=500,
                )
            if recov_rows:
                execute_values(
                    cur_l,
                    """
                    INSERT INTO recovery_logs (asn, remote_ip, peer_name, down_start, up_time, duration_minutes)
                    VALUES %s
                    """,
                    recov_rows,
                    page_size=500,
                )

            log(f"    - Inserted flapping_logs: {len(flap_rows)}")
            log(f"    - Inserted recovery_logs: {len(recov_rows)}")
            log(f"    - Persistent down not forced (to avoid overwriting local inventory/state).")

            # 5) Optional seed email (OFF by default)
            if seed_email:
                log("[5/5] Seeding email_logs for DOWN peers (limited)...")
                cur_l.execute(
                    """
                    SELECT asn, remote_ip, down_event_start
                    FROM monitoring_state
                    WHERE current_state = 'down'
                    ORDER BY down_event_start NULLS LAST
                    LIMIT %s
                    """,
                    (email_limit,),
                )
                down_samples = cur_l.fetchall()
                log(f"    - DOWN samples for email seed: {len(down_samples)} (limit={email_limit})")

                if down_samples:
                    email_rows = []
                    now_utc_naive = datetime.utcnow()
                    for asn, ip, down_start in down_samples:
                        email_rows.append(
                            (
                                asn,
                                f"AS{asn}",
                                "auto_down",
                                email_recipient,
                                "SUCCESS",
                                now_utc_naive,
                                f"Seed via SAFE MERGE V3.0 (down_since={down_start}, peer_ip={ip})",
                            )
                        )

                    execute_values(
                        cur_l,
                        """
                        INSERT INTO email_logs (asn, peer_name, email_type, recipient, status, sent_at, error_message)
                        VALUES %s
                        """,
                        email_rows,
                        page_size=200,
                    )
            else:
                log("[5/5] Email seeding skipped (seed_email=OFF).")

            # Commit / Dry-run
            if dry_run:
                conn_l.rollback()
                log("[DRY-RUN] Rolled back local changes (no data written).")
            else:
                conn_l.commit()
                log("=" * 70)
                log("[OK] SAFE MERGE COMPLETED SUCCESSFULLY")
                log(f"[OK] monitoring_state inserted: {len(ms_insert_rows)} (existing skipped)")
                log(f"[OK] archived_manual_logs inserted: {len(aml_rows)}")
                log(f"[OK] flapping_logs inserted: {len(flap_rows)} | recovery_logs inserted: {len(recov_rows)}")
                log("=" * 70)

    except Exception as e:
        log(f"\n[ERROR] [FATAL] {e}")
        if conn_l:
            conn_l.rollback()
        sys.exit(1)
    finally:
        if conn_l:
            conn_l.close()
        if conn_r:
            conn_r.close()


def parse_args():
    p = argparse.ArgumentParser(description="SAFE MERGE local noc_dashboard from OpenBMP (insert-only, skip existing).")
    p.add_argument("--local-asn", type=int, default=153087, help="Filter bgp_peers.local_asn. Default: 153087")
    p.add_argument("--days", type=int, default=2, help="Lookback days for peer_event_log reconstruction. Default: 2")
    p.add_argument("--dry-run", action="store_true", help="Rollback at end (no local changes).")
    p.add_argument("--allow-state-update", action="store_true", help="Allow updating current_state/last_checked for existing peers. Default OFF.")
    p.add_argument("--seed-email", action="store_true", help="Seed email_logs for DOWN peers. Default OFF.")
    p.add_argument("--email-recipient", default="ajiaidil6@gmail.com", help="Recipient used if --seed-email enabled.")
    p.add_argument("--email-limit", type=int, default=5, help="How many DOWN peers to seed into email_logs. Default: 5")
    return p.parse_args()


if __name__ == "__main__":
    args = parse_args()
    safe_merge(
        local_asn=args.local_asn,
        days=args.days,
        dry_run=args.dry_run,
        allow_state_update=args.allow_state_update,
        seed_email=args.seed_email,
        email_recipient=args.email_recipient,
        email_limit=args.email_limit,
    )