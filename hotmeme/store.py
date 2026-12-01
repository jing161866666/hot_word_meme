from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterable, Iterator

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    status TEXT NOT NULL DEFAULT 'running',
    detail TEXT
);

CREATE TABLE IF NOT EXISTS items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    platform TEXT NOT NULL,
    item_id TEXT NOT NULL,
    board TEXT,
    title TEXT NOT NULL,
    url TEXT,
    author TEXT,
    hot_value REAL,
    rank INTEGER,
    published_at TEXT,
    collected_at TEXT NOT NULL,
    run_date TEXT NOT NULL,
    extra TEXT,
    UNIQUE(platform, item_id, run_date)
);
CREATE INDEX IF NOT EXISTS idx_items_date ON items(run_date);
CREATE INDEX IF NOT EXISTS idx_items_platform_date ON items(platform, run_date);

CREATE TABLE IF NOT EXISTS daily_terms (
    run_date TEXT NOT NULL,
    platform TEXT NOT NULL,
    term TEXT NOT NULL,
    freq INTEGER NOT NULL,
    doc_freq INTEGER NOT NULL,
    weight REAL DEFAULT 0,
    PRIMARY KEY (run_date, platform, term)
);

CREATE TABLE IF NOT EXISTS candidates (
    week TEXT NOT NULL,
    term TEXT NOT NULL,
    score REAL,
    freq INTEGER,
    doc_freq INTEGER,
    platform_count INTEGER,
    platforms TEXT,
    novelty REAL,
    burst REAL,
    cohesion REAL,
    sample_titles TEXT,
    example_count INTEGER DEFAULT 0,
    is_fallback INTEGER DEFAULT 0,
    created_at TEXT,
    PRIMARY KEY (week, term)
);

CREATE TABLE IF NOT EXISTS candidate_runs (
    snapshot_at TEXT NOT NULL,
    run_date TEXT NOT NULL,
    term TEXT NOT NULL,
    score REAL,
    freq INTEGER,
    doc_freq INTEGER,
    platform_count INTEGER,
    platforms TEXT,
    novelty REAL,
    burst REAL,
    cohesion REAL,
    sample_titles TEXT,
    example_count INTEGER DEFAULT 0,
    is_fallback INTEGER DEFAULT 0,
    created_at TEXT,
    PRIMARY KEY (snapshot_at, term)
);
CREATE INDEX IF NOT EXISTS idx_candidate_runs_date ON candidate_runs(run_date);

CREATE TABLE IF NOT EXISTS candidate_history (
    run_date TEXT NOT NULL,
    term TEXT NOT NULL,
    score REAL,
    freq INTEGER,
    doc_freq INTEGER,
    platform_count INTEGER,
    platforms TEXT,
    novelty REAL,
    burst REAL,
    cohesion REAL,
    sample_titles TEXT,
    example_count INTEGER DEFAULT 0,
    is_fallback INTEGER DEFAULT 0,
    created_at TEXT,
    PRIMARY KEY (run_date, term)
);
CREATE INDEX IF NOT EXISTS idx_candidate_history_date ON candidate_history(run_date);

CREATE TABLE IF NOT EXISTS examples (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    week TEXT NOT NULL,
    term TEXT NOT NULL,
    source TEXT,
    title TEXT,
    snippet TEXT,
    url TEXT,
    author TEXT,
    published_at TEXT,
    sentiment REAL,
    fetched_at TEXT,
    UNIQUE (week, term, url)
);
CREATE INDEX IF NOT EXISTS idx_examples_week_term ON examples(week, term);

CREATE TABLE IF NOT EXISTS fetch_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_date TEXT,
    platform TEXT,
    status TEXT,
    count INTEGER,
    elapsed REAL,
    error TEXT,
    created_at TEXT
);

CREATE TABLE IF NOT EXISTS llm_terms (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_date TEXT NOT NULL,
    platform TEXT NOT NULL,
    item_id TEXT NOT NULL,
    term TEXT NOT NULL,
    confidence REAL DEFAULT 0,
    reason TEXT,
    created_at TEXT,
    UNIQUE (run_date, platform, item_id, term)
);
CREATE INDEX IF NOT EXISTS idx_llm_terms_date ON llm_terms(run_date);
"""


class Store:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.path), timeout=30)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA synchronous=NORMAL")
        self.conn.executescript(SCHEMA)
        self._migrate()
        self.conn.commit()

    def _migrate(self) -> None:
        cols = {row[1] for row in self.conn.execute("PRAGMA table_info(candidates)").fetchall()}
        if "is_fallback" not in cols:
            self.conn.execute("ALTER TABLE candidates ADD COLUMN is_fallback INTEGER DEFAULT 0")
        example_cols = {row[1] for row in self.conn.execute("PRAGMA table_info(examples)").fetchall()}
        if "sentiment" not in example_cols:
            self.conn.execute("ALTER TABLE examples ADD COLUMN sentiment REAL")

    def close(self) -> None:
        self.conn.close()

    def __enter__(self) -> "Store":
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        try:
            yield self.conn
            self.conn.commit()
        except Exception:
            self.conn.rollback()
            raise

    # ---------------- runs / logs ----------------
    def start_run(self, kind: str, now: str) -> int:
        with self.transaction() as conn:
            cur = conn.execute("INSERT INTO runs(kind, started_at, status) VALUES (?,?, 'running')", (kind, now))
            return int(cur.lastrowid)

    def finish_run(self, run_id: int, status: str, now: str, detail: str = "") -> None:
        with self.transaction() as conn:
            conn.execute(
                "UPDATE runs SET finished_at=?, status=?, detail=? WHERE id=?",
                (now, status, detail[:2000], run_id),
            )

    def log_fetch(self, run_date: str, platform: str, status: str, count: int, elapsed: float, error: str, now: str) -> None:
        with self.transaction() as conn:
            conn.execute(
                "INSERT INTO fetch_log(run_date, platform, status, count, elapsed, error, created_at) VALUES (?,?,?,?,?,?,?)",
                (run_date, platform, status, count, round(elapsed, 2), (error or "")[:1000], now),
            )

    def last_run_date(self, kind: str) -> str | None:
        row = self.conn.execute(
            "SELECT started_at FROM runs WHERE kind=? AND status='ok' ORDER BY id DESC LIMIT 1", (kind,)
        ).fetchone()
        return str(row[0])[:10] if row else None

    def recent_runs(self, limit: int = 10) -> list[sqlite3.Row]:
        return list(
            self.conn.execute(
                "SELECT id, kind, started_at, finished_at, status, detail FROM runs ORDER BY id DESC LIMIT ?",
                (limit,),
            )
        )

    def weeks(self) -> list[str]:
        rows = self.conn.execute("SELECT DISTINCT week FROM candidates ORDER BY week DESC").fetchall()
        return [str(r[0]) for r in rows]

    # ---------------- items ----------------
    def upsert_items(self, items: Iterable[dict[str, Any]]) -> int:
        rows = list(items)
        if not rows:
            return 0
        with self.transaction() as conn:
            conn.executemany(
                """
                INSERT INTO items(platform, item_id, board, title, url, author, hot_value, rank,
                                  published_at, collected_at, run_date, extra)
                VALUES (:platform,:item_id,:board,:title,:url,:author,:hot_value,:rank,
                        :published_at,:collected_at,:run_date,:extra)
                ON CONFLICT(platform, item_id, run_date) DO UPDATE SET
                    title=excluded.title, url=excluded.url, author=excluded.author,
                    hot_value=excluded.hot_value, rank=excluded.rank,
                    published_at=excluded.published_at, collected_at=excluded.collected_at,
                    board=excluded.board, extra=excluded.extra
                """,
                rows,
            )
        return len(rows)

    def delete_items(self, run_date: str, platform: str | None = None) -> None:
        """删除某天（某平台）的旧快照，保证重复运行不会累积重复内容。"""
        with self.transaction() as conn:
            if platform:
                conn.execute("DELETE FROM items WHERE run_date=? AND platform=?", (run_date, platform))
            else:
                conn.execute("DELETE FROM items WHERE run_date=?", (run_date,))

    def items_between(self, start: str, end: str, platforms: list[str] | None = None) -> list[sqlite3.Row]:
        sql = "SELECT * FROM items WHERE run_date >= ? AND run_date < ?"
        args: list[Any] = [start, end]
        if platforms:
            sql += " AND platform IN (%s)" % ",".join("?" * len(platforms))
            args.extend(platforms)
        sql += " ORDER BY run_date, platform, rank"
        return list(self.conn.execute(sql, args))

    def item_count_between(self, start: str, end: str) -> int:
        row = self.conn.execute(
            "SELECT COUNT(*) FROM items WHERE run_date >= ? AND run_date < ?", (start, end)
        ).fetchone()
        return int(row[0])

    def distinct_dates_between(self, start: str, end: str) -> list[str]:
        rows = self.conn.execute(
            "SELECT DISTINCT run_date FROM items WHERE run_date >= ? AND run_date < ? ORDER BY run_date",
            (start, end),
        ).fetchall()
        return [str(r[0]) for r in rows]

    def contexts_for_term(self, start: str, end: str, term: str, limit: int = 8) -> list[sqlite3.Row]:
        """返回包含该词的原始抓取内容，供候选词展示上下文。"""
        pattern = f"%{term.replace('%', chr(92) + '%').replace('_', chr(92) + '_')}%"
        return list(
            self.conn.execute(
                """
                SELECT platform, title, url, run_date, extra
                FROM items
                WHERE run_date >= ? AND run_date < ? AND title LIKE ? ESCAPE '\\'
                ORDER BY run_date DESC, platform
                LIMIT ?
                """,
                (start, end, pattern, limit),
            )
        )

    # ---------------- daily terms ----------------
    def replace_daily_terms(self, run_date: str, rows: list[dict[str, Any]]) -> None:
        with self.transaction() as conn:
            conn.execute("DELETE FROM daily_terms WHERE run_date=?", (run_date,))
            conn.executemany(
                """
                INSERT INTO daily_terms(run_date, platform, term, freq, doc_freq, weight)
                VALUES (:run_date,:platform,:term,:freq,:doc_freq,:weight)
                """,
                rows,
            )

    def daily_terms_between(self, start: str, end: str) -> list[sqlite3.Row]:
        return list(
            self.conn.execute(
                "SELECT * FROM daily_terms WHERE run_date >= ? AND run_date < ? ORDER BY run_date, platform, freq DESC",
                (start, end),
            )
        )

    # ---------------- candidates ----------------
    def replace_candidates(self, week: str, rows: list[dict[str, Any]]) -> None:
        with self.transaction() as conn:
            conn.execute("DELETE FROM candidates WHERE week=?", (week,))
            conn.executemany(
                """
                INSERT INTO candidates(week, term, score, freq, doc_freq, platform_count, platforms,
                                       novelty, burst, cohesion, sample_titles, example_count, is_fallback, created_at)
                VALUES (:week,:term,:score,:freq,:doc_freq,:platform_count,:platforms,
                        :novelty,:burst,:cohesion,:sample_titles,:example_count,:is_fallback,:created_at)
                """,
                rows,
            )

    def get_candidates(self, week: str) -> list[sqlite3.Row]:
        return list(
            self.conn.execute(
                "SELECT * FROM candidates WHERE week=? ORDER BY score DESC", (week,)
            )
        )

    # ---------------- 追加式候选快照（永不覆盖上次） ----------------
    def append_candidate_runs(self, rows: list[dict[str, Any]]) -> None:
        if not rows:
            return
        with self.transaction() as conn:
            conn.executemany(
                """
                INSERT OR IGNORE INTO candidate_runs(snapshot_at, run_date, term, score, freq, doc_freq,
                    platform_count, platforms, novelty, burst, cohesion, sample_titles, example_count,
                    is_fallback, created_at)
                VALUES (:snapshot_at,:run_date,:term,:score,:freq,:doc_freq,:platform_count,:platforms,
                        :novelty,:burst,:cohesion,:sample_titles,:example_count,:is_fallback,:created_at)
                """,
                rows,
            )

    def candidate_runs_between(self, start: str, end: str) -> list[sqlite3.Row]:
        return list(
            self.conn.execute(
                """
                SELECT * FROM candidate_runs
                WHERE run_date >= ? AND run_date < ?
                ORDER BY snapshot_at, score DESC
                """,
                (start, end),
            )
        )

    def set_candidate_run_example_count(self, snapshot_at: str, term: str, count: int) -> None:
        with self.transaction() as conn:
            conn.execute(
                "UPDATE candidate_runs SET example_count=? WHERE snapshot_at=? AND term=?",
                (count, snapshot_at, term),
            )

    # ---------------- 每日候选快照（不覆盖历史） ----------------
    def replace_candidate_history(self, run_date: str, rows: list[dict[str, Any]]) -> None:
        with self.transaction() as conn:
            conn.execute("DELETE FROM candidate_history WHERE run_date=?", (run_date,))
            if rows:
                conn.executemany(
                    """
                    INSERT INTO candidate_history(run_date, term, score, freq, doc_freq, platform_count, platforms,
                                                  novelty, burst, cohesion, sample_titles, example_count,
                                                  is_fallback, created_at)
                    VALUES (:run_date,:term,:score,:freq,:doc_freq,:platform_count,:platforms,
                            :novelty,:burst,:cohesion,:sample_titles,:example_count,:is_fallback,:created_at)
                    """,
                    rows,
                )

    def get_candidate_history(self, run_date: str) -> list[sqlite3.Row]:
        return list(
            self.conn.execute(
                "SELECT * FROM candidate_history WHERE run_date=? ORDER BY score DESC", (run_date,)
            )
        )

    def candidate_history_between(self, start: str, end: str) -> list[sqlite3.Row]:
        return list(
            self.conn.execute(
                "SELECT * FROM candidate_history WHERE run_date >= ? AND run_date < ? ORDER BY run_date DESC, score DESC",
                (start, end),
            )
        )

    def set_candidate_history_example_count(self, run_date: str, term: str, count: int) -> None:
        with self.transaction() as conn:
            conn.execute(
                "UPDATE candidate_history SET example_count=? WHERE run_date=? AND term=?",
                (count, run_date, term),
            )

    def set_example_count(self, week: str, term: str, count: int) -> None:
        with self.transaction() as conn:
            conn.execute("UPDATE candidates SET example_count=? WHERE week=? AND term=?", (count, week, term))

    # ---------------- examples ----------------
    def replace_examples(self, week: str, term: str, rows: list[dict[str, Any]]) -> None:
        with self.transaction() as conn:
            conn.execute("DELETE FROM examples WHERE week=? AND term=?", (week, term))
            if rows:
                for row in rows:
                    row.setdefault("sentiment", None)
                conn.executemany(
                    """
                    INSERT OR IGNORE INTO examples(week, term, source, title, snippet, url, author,
                                                   published_at, sentiment, fetched_at)
                    VALUES (:week,:term,:source,:title,:snippet,:url,:author,:published_at,:sentiment,:fetched_at)
                    """,
                    rows,
                )

    def get_examples(self, week: str, term: str | None = None) -> list[sqlite3.Row]:
        if term:
            return list(
                self.conn.execute(
                    "SELECT * FROM examples WHERE week=? AND term=? ORDER BY id", (week, term)
                )
            )
        return list(self.conn.execute("SELECT * FROM examples WHERE week=? ORDER BY term, id", (week,)))

    def delete_examples_except(self, week: str, terms: list[str]) -> None:
        with self.transaction() as conn:
            if terms:
                placeholders = ",".join("?" * len(terms))
                conn.execute(
                    f"DELETE FROM examples WHERE week=? AND term NOT IN ({placeholders})",
                    [week, *terms],
                )
            else:
                conn.execute("DELETE FROM examples WHERE week=?", (week,))

    def get_fetch_log(self, run_date: str) -> list[sqlite3.Row]:
        return list(
            self.conn.execute(
                "SELECT * FROM fetch_log WHERE run_date=? ORDER BY id", (run_date,)
            )
        )

    # ---------------- LLM 分词结果 ----------------
    def replace_llm_terms(self, run_date: str, rows: list[dict[str, Any]]) -> None:
        with self.transaction() as conn:
            conn.execute("DELETE FROM llm_terms WHERE run_date=?", (run_date,))
            if rows:
                conn.executemany(
                    """
                    INSERT OR IGNORE INTO llm_terms(run_date, platform, item_id, term, confidence, reason, created_at)
                    VALUES (:run_date,:platform,:item_id,:term,:confidence,:reason,:created_at)
                    """,
                    rows,
                )

    def llm_terms_between(self, start: str, end: str) -> list[sqlite3.Row]:
        return list(
            self.conn.execute(
                "SELECT * FROM llm_terms WHERE run_date >= ? AND run_date < ? ORDER BY run_date, platform, item_id",
                (start, end),
            )
        )

    def llm_term_count(self, run_date: str) -> int:
        row = self.conn.execute("SELECT COUNT(*) FROM llm_terms WHERE run_date=?", (run_date,)).fetchone()
        return int(row[0])

    def new_terms_with_context(self, start: str, end: str) -> list[sqlite3.Row]:
        return list(
            self.conn.execute(
                """
                SELECT t.term, t.platform, t.run_date, i.title, i.url
                FROM llm_terms t
                LEFT JOIN items i
                  ON i.platform = t.platform AND i.item_id = t.item_id AND i.run_date = t.run_date
                WHERE t.run_date >= ? AND t.run_date < ?
                ORDER BY t.run_date DESC, t.term
                """,
                (start, end),
            )
        )

    def summary(self) -> dict[str, int]:
        def one(sql: str) -> int:
            return int(self.conn.execute(sql).fetchone()[0])

        return {
            "items": one("SELECT COUNT(*) FROM items"),
            "terms": one("SELECT COUNT(*) FROM daily_terms"),
            "candidates": one("SELECT COUNT(*) FROM candidates"),
            "examples": one("SELECT COUNT(*) FROM examples"),
            "runs": one("SELECT COUNT(*) FROM runs"),
        }


def dump_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False)
