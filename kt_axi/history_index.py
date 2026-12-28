"""Incremental local index for Ledger's append-only experiment stream."""
import json
import sqlite3
from contextlib import closing, contextmanager


@contextmanager
def index(db):
    with db.lock(), closing(
        sqlite3.connect(db.home / "experiments.sqlite3")
    ) as con, con:
        con.execute(
            "CREATE TABLE IF NOT EXISTS state (dev INTEGER, ino INTEGER, bytes INTEGER, modified INTEGER)"
        )
        con.execute(
            "CREATE TABLE IF NOT EXISTS items(run TEXT UNIQUE, fingerprint TEXT,trial TEXT,kernel TEXT,build TEXT,reason TEXT,words TEXT,body TEXT, UNIQUE(fingerprint,trial))"
        )
        con.execute("CREATE INDEX IF NOT EXISTS builds ON items(build,kernel)")
        p = db.home / "experiments.jsonl"
        prev = con.execute("SELECT * FROM state").fetchone()
        st = p.stat() if p.exists() else None
        offset = 0
        if (
            prev
            and st
            and (st.st_dev, st.st_ino) == prev[:2]
            and (
                st.st_size > prev[2]
                or (st.st_size == prev[2] and st.st_mtime_ns == prev[3])
            )
        ):
            offset = prev[2]
        elif prev:
            con.execute("DELETE FROM items")
        appended = 0
        if st and offset < st.st_size:
            with p.open("rb") as stream:
                stream.seek(offset)
                for line in stream:
                    if not line.endswith(b"\n"):
                        raise ValueError("incomplete experiment record")
                    r = json.loads(line)
                    words = " ".join(
                        str(r[k])
                        for k in (
                            "workload",
                            "build",
                            "hardware",
                            "model",
                            "config",
                            "fixture",
                            "kernel",
                            "width",
                            "run",
                            "reason",
                        )
                    ).casefold()
                    con.execute(
                        "INSERT INTO items VALUES(?,?,?,?,?,?,?,?)",
                        (
                            r["run"],
                            r["fingerprint"],
                            r["trial"],
                            r["kernel"],
                            r["build"],
                            r["reason"],
                            words,
                            line.decode(),
                        ),
                    )
                    appended += 1
        if prev and not st:
            con.execute("DELETE FROM state")
        if st and (not prev or offset != st.st_size or not offset):
            con.execute("DELETE FROM state")
            con.execute(
                "INSERT INTO state VALUES(?,?,?,?)",
                (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns),
            )
        yield con, appended


def indexed_runs(db, op, query, kernel, build, limit, metric):
    with index(db) as (con, added):
        if op == "index":
            return dict(
                records=con.execute("SELECT count(*) FROM items").fetchone()[0],
                added=added,
            )
        if op == "compare":
            return [
                json.loads(x[0])
                for x in con.execute("SELECT body FROM items WHERE run IN (?,?)", query)
            ]
        parts = []
        params = []
        for key, val in (("kernel", kernel), ("build", build)):
            if val:
                parts.append(key + "=?")
                params.append(val)
        if query:
            parts.append("instr(words,?)>0")
            params.append(query.casefold())
        if op == "rejected":
            parts.append("reason<>''")
        if op == "best":
            parts.append("reason=''")
        where = " WHERE " + " AND ".join(parts) if parts else ""
        if op == "best":
            order = (
                "json_extract(body,'$.committed_tok_s') DESC"
                if metric == "committed_tok_s"
                else "json_extract(body,'$.elapsed_us') ASC"
            )
            keys = ",".join(
                "json_extract(body,'$." + field + "')"
                for field in (
                    "workload",
                    "build",
                    "hardware",
                    "model",
                    "config",
                    "fixture",
                    "reference",
                    "tokens",
                )
            )
            sql = f"""WITH ranked AS (SELECT body, rowid AS seq,
                row_number() OVER (PARTITION BY {keys} ORDER BY {order}, rowid DESC) AS pos
                FROM items {where})
                SELECT body,count(*) OVER () FROM ranked WHERE pos=1 ORDER BY seq DESC LIMIT ?"""
            matches = con.execute(sql, [*params, limit]).fetchall()
            return (matches[0][1] if matches else 0), [
                json.loads(x[0]) for x in matches
            ]
        count = con.execute("SELECT count(*) FROM items" + where, params).fetchone()[0]
        sql = "SELECT body FROM items" + where + " ORDER BY rowid DESC"
        if op != "best":
            sql += " LIMIT ?"
            params.append(limit)
        return count, [json.loads(x[0]) for x in con.execute(sql, params)]
