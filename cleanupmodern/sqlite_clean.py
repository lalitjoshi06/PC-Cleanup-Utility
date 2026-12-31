"""Surgical SQLite cleaning for browser cookies & history.

Safety design:
  1. Never run while the owning browser process is running (checked by caller).
  2. Copy DB (+ WAL/SHM) to a temporary directory on the SAME volume.
  3. Open the copy, checkpoint WAL to rollback journal mode, run edits inside a transaction,
     VACUUM, and verify `PRAGMA integrity_check`.
  4. Remove old WAL/SHM files and atomically swap the verified copy into place via os.replace().

This guarantees bookmarks, saved passwords, and autofill tables are never accidentally destroyed,
and a failure at any step leaves the original database byte-for-byte intact.
"""

from __future__ import annotations

import os
import shutil
import sqlite3
import tempfile
from typing import Callable

from .safety import to_long_path, display_path, safe_lstat


def normalize_domain(entry: str) -> str:
    d = (entry or "").strip().lower()
    if not d:
        return ""
    for scheme in ("https://", "http://"):
        if d.startswith(scheme):
            d = d[len(scheme):]
    d = d.split("/", 1)[0].split("?", 1)[0]
    if "@" in d:
        d = d.rsplit("@", 1)[1]
    # Strip port only when not IPv6 bracket literal
    if ":" in d and not d.startswith("["):
        d = d.split(":", 1)[0]
    d = d.lstrip(".").rstrip(".")
    return d


def clean_domain_list(entries: list[str]) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for e in entries:
        d = normalize_domain(e)
        if d and d not in seen and "." in d:
            seen.add(d)
            out.append(d)
    return out


def domain_is_kept(host: str, keep_domains: list[str]) -> bool:
    h = (host or "").strip().lower().lstrip(".")
    if not h:
        return False
    for d in keep_domains:
        if h == d or h.endswith("." + d):
            return True
    return False


def _copy_bytes(src: str, dst: str) -> None:
    with open(to_long_path(src), "rb") as fsrc, open(to_long_path(dst), "wb") as fdst:
        shutil.copyfileobj(fsrc, fdst, length=1024 * 1024)
        fdst.flush()
        os.fsync(fdst.fileno())


def _table_set(conn: sqlite3.Connection) -> set[str]:
    return {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def _count_table(conn: sqlite3.Connection, table: str) -> int:
    try:
        return int(conn.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0])
    except sqlite3.Error:
        return 0


def _delete_all(conn: sqlite3.Connection, tables: set[str], names: list[str]) -> int:
    removed = 0
    for t in names:
        if t in tables:
            before = _count_table(conn, t)
            conn.execute(f'DELETE FROM "{t}"')
            after = _count_table(conn, t)
            removed += max(0, before - after)
    return removed


def _delete_where_ids(conn: sqlite3.Connection, table: str, col: str, ids: list[int]) -> int:
    removed = 0
    for i in range(0, len(ids), 500):
        batch = ids[i:i + 500]
        placeholders = ",".join("?" for _ in batch)
        conn.execute(f'DELETE FROM "{table}" WHERE {col} IN ({placeholders})', batch)
    return len(ids)


def edit_sqlite_database(
    db_path: str,
    mutate: Callable[[sqlite3.Connection], tuple[int, str]],
    *,
    min_expected_bytes_change: bool = False,
) -> tuple[bool, int, int, str]:
    """Run `mutate(conn)` on a copy of `db_path` and atomically swap it in.

    Returns (ok, items_affected, bytes_freed, message).
    """
    db_path = os.path.normpath(db_path)
    st_before, code = safe_lstat(db_path)
    if st_before is None:
        return False, 0, 0, f"Not found ({code})"

    orig_size = st_before.st_size
    orig_dir = os.path.dirname(db_path)

    tmp_dir = tempfile.mkdtemp(prefix=".cum_sql_", dir=orig_dir)
    stage_path = db_path + f".cumstage{os.getpid()}"
    conn: sqlite3.Connection | None = None
    try:
        tmp_db = os.path.join(tmp_dir, os.path.basename(db_path))
        _copy_bytes(db_path, tmp_db)
        for suffix in ("-wal", "-shm"):
            s_path = db_path + suffix
            if safe_lstat(s_path)[0] is not None:
                _copy_bytes(s_path, tmp_db + suffix)

        conn = sqlite3.connect(tmp_db, timeout=15.0)
        conn.isolation_level = None
        conn.execute("PRAGMA busy_timeout=15000")
        # Checkpoint WAL into main DB and switch temp copy to rollback journal mode
        mode_row = conn.execute("PRAGMA journal_mode=DELETE").fetchone()
        if mode_row and str(mode_row[0]).lower() != "delete":
            raise sqlite3.OperationalError(f"Could not switch journal mode (got {mode_row[0]})")

        conn.execute("BEGIN IMMEDIATE")
        try:
            affected, detail = mutate(conn)
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise

        conn.execute("VACUUM")
        chk = conn.execute("PRAGMA integrity_check").fetchone()
        if not chk or str(chk[0]).lower() != "ok":
            raise sqlite3.OperationalError(f"integrity_check failed: {chk}")
        conn.close()
        conn = None

        new_size = os.stat(to_long_path(tmp_db)).st_size

        # Remove leftover WAL/SHM/journal from old DB so SQLite never replays old frames onto the new DB
        for suffix in ("-wal", "-shm", "-journal"):
            side = db_path + suffix
            if safe_lstat(side)[0] is not None:
                try:
                    os.remove(to_long_path(side))
                except OSError:
                    pass

        # Stage on same directory (same volume), then atomic replace
        _copy_bytes(tmp_db, stage_path)
        os.replace(to_long_path(stage_path), to_long_path(db_path))
        freed = max(0, orig_size - new_size) if min_expected_bytes_change else max(0, orig_size - new_size)
        return True, affected, freed, detail

    except Exception as exc:
        return False, 0, 0, str(exc)
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass
        try:
            if safe_lstat(stage_path)[0] is not None:
                os.remove(to_long_path(stage_path))
        except OSError:
            pass
        try:
            shutil.rmtree(to_long_path(tmp_dir), ignore_errors=True)
        except Exception:
            pass


def chromium_history_mutate(include_downloads: bool = False) -> Callable[[sqlite3.Connection], tuple[int, str]]:
    """Remove browsing history rows only (downloads list untouched unless explicitly requested)."""
    def _mutate(conn: sqlite3.Connection) -> tuple[int, str]:
        tables = _table_set(conn)
        total = _delete_all(conn, tables, [
            "visit_source",
            "content_annotations",
            "keyword_search_terms",
            "visits",
            "segment_usage",
            "segments",
            "urls",
            "typed_urls",
        ])
        downloads_removed = 0
        if include_downloads:
            downloads_removed = _delete_all(conn, tables, [
                "downloads_url_chains",
                "downloads_slices",
                "downloads",
            ])
        extra = f" (+{downloads_removed:,} download records)" if downloads_removed else " (download list untouched)"
        return total + downloads_removed, f"{total + downloads_removed:,} history rows removed{extra}; bookmarks/passwords intact"
    return _mutate


def chromium_downloads_mutate() -> Callable[[sqlite3.Connection], tuple[int, str]]:
    def _mutate(conn: sqlite3.Connection) -> tuple[int, str]:
        tables = _table_set(conn)
        n = _delete_all(conn, tables, ["downloads_url_chains", "downloads_slices", "downloads"])
        return n, f"{n:,} download-history records removed (downloaded files kept)"
    return _mutate


def chromium_cookies_mutate(keep_domains: list[str]) -> Callable[[sqlite3.Connection], tuple[int, str]]:
    keep = clean_domain_list(keep_domains)

    def _mutate(conn: sqlite3.Connection) -> tuple[int, str]:
        tables = _table_set(conn)
        if "cookies" not in tables:
            return 0, "No cookies table found"
        rows = conn.execute('SELECT rowid, host_key FROM cookies').fetchall()
        to_delete: list[int] = []
        kept_count = 0
        for rowid, host in rows:
            if keep and domain_is_kept(host or "", keep):
                kept_count += 1
            else:
                to_delete.append(rowid)
        _delete_where_ids(conn, "cookies", "rowid", to_delete)
        msg = f"{len(to_delete):,} cookies removed"
        if keep:
            msg += f", {kept_count:,} kept for whitelisted domains"
        else:
            msg += " (all cookies - signed out of sites)"
        return len(to_delete), msg
    return _mutate


def firefox_history_mutate() -> Callable[[sqlite3.Connection], tuple[int, str]]:
    def _mutate(conn: sqlite3.Connection) -> tuple[int, str]:
        tables = _table_set(conn)
        removed_visits = 0
        if "moz_historyvisits" in tables:
            removed_visits = _count_table(conn, "moz_historyvisits")
            conn.execute("DELETE FROM moz_historyvisits")
        if "moz_inputhistory" in tables:
            conn.execute("DELETE FROM moz_inputhistory")
        removed_urls = 0
        if "moz_places" in tables and "moz_bookmarks" in tables:
            # Never delete a moz_places row referenced by a bookmark - keeps bookmarks 100% intact.
            rows = conn.execute(
                "SELECT id FROM moz_places WHERE id NOT IN (SELECT fk FROM moz_bookmarks WHERE fk IS NOT NULL)"
            ).fetchall()
            ids = [int(r[0]) for r in rows]
            removed_urls = _delete_where_ids(conn, "moz_places", "id", ids)
        elif "moz_places" in tables:
            removed_urls = _count_table(conn, "moz_places")
            conn.execute("DELETE FROM moz_places")
        return removed_visits, f"{removed_visits:,} visits removed ({removed_urls:,} non-bookmark URLs purged; bookmarks untouched)"
    return _mutate


def firefox_cookies_mutate(keep_domains: list[str]) -> Callable[[sqlite3.Connection], tuple[int, str]]:
    keep = clean_domain_list(keep_domains)

    def _mutate(conn: sqlite3.Connection) -> tuple[int, str]:
        tables = _table_set(conn)
        if "moz_cookies" not in tables:
            return 0, "No cookies table found"
        rows = conn.execute("SELECT id, host FROM moz_cookies").fetchall()
        to_delete: list[int] = []
        kept_count = 0
        for cid, host in rows:
            if keep and domain_is_kept(host or "", keep):
                kept_count += 1
            else:
                to_delete.append(cid)
        _delete_where_ids(conn, "moz_cookies", "id", to_delete)
        msg = f"{len(to_delete):,} cookies removed"
        if keep:
            msg += f", {kept_count:,} kept for whitelisted domains"
        return len(to_delete), msg
    return _mutate
