from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path
from threading import RLock
from typing import Any, Callable, List, Optional


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS users (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  username TEXT NOT NULL UNIQUE,
  password_hash TEXT NOT NULL,
  role TEXT NOT NULL,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sessions (
  token TEXT PRIMARY KEY,
  user_id INTEGER NOT NULL,
  created_at TEXT NOT NULL,
  expires_at TEXT NOT NULL,
  revoked_at TEXT,
  FOREIGN KEY(user_id) REFERENCES users(id)
);

CREATE TABLE IF NOT EXISTS analysis_jobs (
  job_id TEXT PRIMARY KEY,
  student_id TEXT NOT NULL,
  input_mode TEXT NOT NULL,
  status TEXT NOT NULL,
  payload_json TEXT NOT NULL,
  stage_logs_json TEXT NOT NULL DEFAULT '[]',
  created_by INTEGER NOT NULL,
  attempt_count INTEGER NOT NULL DEFAULT 0,
  error_message TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  started_at TEXT,
  finished_at TEXT,
  FOREIGN KEY(created_by) REFERENCES users(id)
);

CREATE TABLE IF NOT EXISTS analysis_job_files (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  job_id TEXT NOT NULL,
  category TEXT NOT NULL,
  file_name TEXT NOT NULL,
  local_path TEXT NOT NULL,
  content_type TEXT,
  size_bytes INTEGER NOT NULL,
  created_at TEXT NOT NULL,
  FOREIGN KEY(job_id) REFERENCES analysis_jobs(job_id)
);

CREATE TABLE IF NOT EXISTS analysis_results (
  job_id TEXT PRIMARY KEY,
  result_json TEXT NOT NULL,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  FOREIGN KEY(job_id) REFERENCES analysis_jobs(job_id)
);

CREATE TABLE IF NOT EXISTS analysis_job_reviews (
  job_id TEXT PRIMARY KEY,
  project_id TEXT NOT NULL,
  student_id TEXT NOT NULL,
  review_status TEXT NOT NULL,
  reviewed_by INTEGER NOT NULL,
  reviewed_at TEXT NOT NULL,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  FOREIGN KEY(job_id) REFERENCES analysis_jobs(job_id),
  FOREIGN KEY(reviewed_by) REFERENCES users(id)
);

CREATE TABLE IF NOT EXISTS student_state_snapshots (
  student_id TEXT NOT NULL,
  created_by INTEGER NOT NULL,
  summary_json TEXT NOT NULL,
  mastery_json TEXT NOT NULL,
  literacy_json TEXT NOT NULL,
  evidence_json TEXT NOT NULL,
  source_report_ids_json TEXT NOT NULL,
  source_version TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  PRIMARY KEY(student_id, created_by),
  FOREIGN KEY(created_by) REFERENCES users(id)
);

CREATE TABLE IF NOT EXISTS mastery_events (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  student_id TEXT NOT NULL,
  payload_json TEXT NOT NULL,
  created_by INTEGER NOT NULL,
  created_at TEXT NOT NULL,
  FOREIGN KEY(created_by) REFERENCES users(id)
);

CREATE TABLE IF NOT EXISTS audit_logs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  actor_user_id INTEGER,
  action TEXT NOT NULL,
  target_type TEXT,
  target_id TEXT,
  detail_json TEXT NOT NULL,
  created_at TEXT NOT NULL,
  FOREIGN KEY(actor_user_id) REFERENCES users(id)
);

CREATE INDEX IF NOT EXISTS idx_analysis_jobs_status_created_at
ON analysis_jobs(status, created_at);
CREATE INDEX IF NOT EXISTS idx_analysis_job_files_job_id
ON analysis_job_files(job_id);
CREATE INDEX IF NOT EXISTS idx_audit_logs_created_at
ON audit_logs(created_at);
CREATE INDEX IF NOT EXISTS idx_analysis_job_reviews_student
ON analysis_job_reviews(student_id, reviewed_by, reviewed_at);

CREATE TABLE IF NOT EXISTS students (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  student_id TEXT NOT NULL,
  name TEXT NOT NULL,
  grade TEXT NOT NULL DEFAULT '',
  created_by INTEGER NOT NULL,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  FOREIGN KEY(created_by) REFERENCES users(id),
  UNIQUE(created_by, student_id)
);

CREATE TABLE IF NOT EXISTS paper_projects (
  project_id TEXT PRIMARY KEY,
  title TEXT NOT NULL,
  subject TEXT NOT NULL DEFAULT '',
  grade TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL DEFAULT 'draft',
  student_count INTEGER NOT NULL DEFAULT 0,
  paper_page_count INTEGER NOT NULL DEFAULT 0,
  answer_key_source TEXT NOT NULL DEFAULT '',
  error_message TEXT,
  created_by INTEGER NOT NULL,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  FOREIGN KEY(created_by) REFERENCES users(id)
);

CREATE TABLE IF NOT EXISTS paper_project_files (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  project_id TEXT NOT NULL,
  category TEXT NOT NULL,
  file_name TEXT NOT NULL,
  local_path TEXT NOT NULL,
  content_type TEXT,
  size_bytes INTEGER NOT NULL,
  created_at TEXT NOT NULL,
  FOREIGN KEY(project_id) REFERENCES paper_projects(project_id)
);

CREATE TABLE IF NOT EXISTS paper_questions (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  project_id TEXT NOT NULL,
  question_id TEXT NOT NULL,
  question_no TEXT NOT NULL DEFAULT '',
  question_type TEXT NOT NULL DEFAULT 'unknown',
  content TEXT NOT NULL DEFAULT '',
  max_score REAL,
  page_index INTEGER,
  skill_tags TEXT NOT NULL DEFAULT '[]',
  confidence REAL,
  raw_json TEXT NOT NULL DEFAULT '{}',
  sort_order INTEGER NOT NULL DEFAULT 0,
  parent_question_id TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT,
  FOREIGN KEY(project_id) REFERENCES paper_projects(project_id),
  UNIQUE(project_id, question_id)
);

CREATE TABLE IF NOT EXISTS paper_reference_answers (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  project_id TEXT NOT NULL,
  question_id TEXT NOT NULL,
  answer_text TEXT NOT NULL DEFAULT '',
  final_answer TEXT,
  steps TEXT NOT NULL DEFAULT '[]',
  analysis TEXT NOT NULL DEFAULT '',
  source TEXT NOT NULL DEFAULT 'uploaded',
  confidence REAL,
  warnings TEXT NOT NULL DEFAULT '[]',
  raw_json TEXT NOT NULL DEFAULT '{}',
  created_at TEXT NOT NULL,
  FOREIGN KEY(project_id) REFERENCES paper_projects(project_id),
  UNIQUE(project_id, question_id)
);

CREATE TABLE IF NOT EXISTS paper_question_images (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  project_id TEXT NOT NULL,
  question_id TEXT NOT NULL,
  file_id INTEGER NOT NULL,
  page_index INTEGER NOT NULL DEFAULT 0,
  sort_order INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL,
  FOREIGN KEY(project_id) REFERENCES paper_projects(project_id),
  FOREIGN KEY(file_id) REFERENCES paper_project_files(id)
);

-- ---------------------------------------------------------------------------
-- Schema version table (baseline). A fresh DB is created at version 0 and then
-- advanced by Database._run_migrations(). The CHECK(id=1) + INSERT OR IGNORE
-- pattern keeps it a single-row table without a separate PRAGMA probe.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS schema_version (
  id INTEGER PRIMARY KEY CHECK (id = 1),
  version INTEGER NOT NULL DEFAULT 0,
  updated_at TEXT NOT NULL
);
INSERT OR IGNORE INTO schema_version (id, version, updated_at)
VALUES (1, 0, '1970-01-01T00:00:00');
"""


class Database:
    def __init__(
        self,
        path: Path,
        *,
        migrations: Optional[List[Callable[["Database"], None]]] = None,
    ):
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(path), check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self._lock = RLock()
        self._transaction_depth = 0
        # Instance-level migration list. Using a list (ordered, keyed by index)
        # instead of a class-level dict keeps each Database's migrations
        # independent — app.db and mastery.db share the class but MUST NOT
        # share migration state.
        if migrations is None:
            migrations = list(Database._DEFAULT_MIGRATIONS)
        self._migrations: List[Callable[["Database"], None]] = list(migrations)
        with self._lock:
            self.conn.execute("PRAGMA journal_mode=WAL;")
            self.conn.execute("PRAGMA synchronous=NORMAL;")
            self.conn.executescript(SCHEMA_SQL)
            try:
                self._run_migrations()
                self.conn.commit()
            except BaseException:
                self.conn.rollback()
                self.conn.close()
                raise

    def close(self) -> None:
        with self._lock:
            self.conn.close()

    # ---------------------------------------------------------------------------
    # Migration framework
    #
    # Each migration is a callable(db) that mutates the schema in-place. DDL in
    # SQLite auto-commits, so we don't wrap in a transaction; instead we advance
    # the schema_version row via execute() (which commits) only after the
    # migration function returns successfully. If the migration raises, the
    # version is never bumped and the next open will retry it.
    # ---------------------------------------------------------------------------

    # Default migration set for the main app database. Instance-level
    # `self._migrations` is seeded from this list; mastery.db supplies its own
    # list via Database(migrations=[...]).
    _DEFAULT_MIGRATIONS: List[Callable[["Database"], None]] = []

    @staticmethod
    def _migration_0002_paper_project_fields(db: "Database") -> None:
        """Historical additive migrations, consolidated into one version.

        Covers: analysis_jobs.paper_project_id, paper_projects.score_review_data
        / final_report_data / mineru_state / mineru_artifact_dir / extra_data,
        paper_questions.updated_at, paper_reference_answers.analysis,
        analysis_job_reviews, student_state_snapshots, analysis_batches,
        analysis_batch_jobs.
        """
        def has_column(table: str, column: str) -> bool:
            cur = db.conn.execute(f"PRAGMA table_info({table})")
            return column in {row[1] for row in cur.fetchall()}

        if not has_column("analysis_jobs", "paper_project_id"):
            db.conn.execute(
                "ALTER TABLE analysis_jobs ADD COLUMN paper_project_id TEXT "
                "REFERENCES paper_projects(project_id)"
            )

        pp_fields = [
            ("score_review_data", "TEXT DEFAULT '{}'"),
            ("final_report_data", "TEXT DEFAULT '{}'"),
            ("mineru_state", "TEXT DEFAULT '{}'"),
            ("mineru_artifact_dir", "TEXT"),
            ("extra_data", "TEXT DEFAULT '{}'"),
        ]
        for name, decl in pp_fields:
            if not has_column("paper_projects", name):
                db.conn.execute(f"ALTER TABLE paper_projects ADD COLUMN {name} {decl}")

        if not has_column("paper_questions", "updated_at"):
            db.conn.execute("ALTER TABLE paper_questions ADD COLUMN updated_at TEXT")
        if not has_column("paper_reference_answers", "analysis"):
            db.conn.execute(
                "ALTER TABLE paper_reference_answers ADD COLUMN analysis TEXT NOT NULL DEFAULT ''"
            )

        db.conn.execute(
            """
            CREATE TABLE IF NOT EXISTS analysis_job_reviews (
              job_id TEXT PRIMARY KEY,
              project_id TEXT NOT NULL,
              student_id TEXT NOT NULL,
              review_status TEXT NOT NULL,
              reviewed_by INTEGER NOT NULL,
              reviewed_at TEXT NOT NULL,
              created_at TEXT NOT NULL,
              updated_at TEXT NOT NULL,
              FOREIGN KEY(job_id) REFERENCES analysis_jobs(job_id),
              FOREIGN KEY(reviewed_by) REFERENCES users(id)
            )
            """
        )
        db.conn.execute(
            """
            CREATE TABLE IF NOT EXISTS student_state_snapshots (
              student_id TEXT NOT NULL,
              created_by INTEGER NOT NULL,
              summary_json TEXT NOT NULL,
              mastery_json TEXT NOT NULL,
              literacy_json TEXT NOT NULL,
              evidence_json TEXT NOT NULL,
              source_report_ids_json TEXT NOT NULL,
              source_version TEXT NOT NULL,
              updated_at TEXT NOT NULL,
              PRIMARY KEY(student_id, created_by),
              FOREIGN KEY(created_by) REFERENCES users(id)
            )
            """
        )
        db.conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_analysis_job_reviews_student "
            "ON analysis_job_reviews(student_id, reviewed_by, reviewed_at)"
        )
        db.conn.execute(
            """
            CREATE TABLE IF NOT EXISTS analysis_batches (
              batch_id TEXT PRIMARY KEY,
              created_by INTEGER NOT NULL,
              total INTEGER NOT NULL,
              status TEXT NOT NULL DEFAULT 'queued',
              input_mode TEXT NOT NULL DEFAULT '',
              template_job_id TEXT,
              vision_profile TEXT,
              text_profile TEXT,
              effective_mode TEXT NOT NULL DEFAULT '',
              error_message TEXT,
              created_at TEXT NOT NULL,
              updated_at TEXT NOT NULL,
              FOREIGN KEY(created_by) REFERENCES users(id)
            )
            """
        )
        db.conn.execute(
            """
            CREATE TABLE IF NOT EXISTS analysis_batch_jobs (
              batch_id TEXT NOT NULL,
              job_id TEXT NOT NULL,
              student_id TEXT NOT NULL,
              sort_order INTEGER NOT NULL,
              PRIMARY KEY (batch_id, job_id),
              FOREIGN KEY(job_id) REFERENCES analysis_jobs(job_id)
            )
            """
        )
        db.conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_analysis_batch_jobs_batch "
            "ON analysis_batch_jobs(batch_id)"
        )

    @staticmethod
    def _migration_0003_generation_jobs(db: "Database") -> None:
        db.conn.execute("""
            CREATE TABLE IF NOT EXISTS paper_generation_jobs (
              job_id TEXT PRIMARY KEY,
              project_id TEXT NOT NULL,
              created_by INTEGER NOT NULL,
              status TEXT NOT NULL,
              payload_json TEXT NOT NULL,
              attempt_count INTEGER NOT NULL DEFAULT 0,
              error_message TEXT,
              created_at TEXT NOT NULL,
              updated_at TEXT NOT NULL,
              started_at TEXT,
              finished_at TEXT
            )
        """)
        db.conn.execute("""
            CREATE UNIQUE INDEX IF NOT EXISTS idx_generation_active_project
            ON paper_generation_jobs(project_id) WHERE status IN ('queued', 'running')
        """)
        db.conn.execute("""
            CREATE INDEX IF NOT EXISTS idx_generation_status_created
            ON paper_generation_jobs(status, created_at)
        """)

    #: Default migration set for the main app database. Copied into
    #: ``self._migrations`` when ``Database(path)`` is called without an
    #: explicit ``migrations=`` argument. The mastery Database supplies its
    #: own list via ``Database(path, migrations=[...])``.
    _DEFAULT_MIGRATIONS: List[Callable[["Database"], None]] = [
        _migration_0002_paper_project_fields,
        _migration_0003_generation_jobs,
    ]

    @staticmethod
    def _migration_0004_reference_evidence(db: "Database") -> None:
        columns = {r[1] for r in db.conn.execute("PRAGMA table_info(paper_reference_answers)")}
        if "sub_question_id" in columns:
            return
        # No table references reference-answer row IDs. Rebuild the unique key
        # in a transaction, preserving those IDs and the complete original raw.
        import json
        with db.transaction():
            db.conn.execute("""
                CREATE TABLE paper_reference_answers_v3 (
                  id INTEGER PRIMARY KEY AUTOINCREMENT,
                  project_id TEXT NOT NULL REFERENCES paper_projects(project_id),
                  question_id TEXT NOT NULL, sub_question_id TEXT NOT NULL DEFAULT '',
                  answer_text TEXT NOT NULL DEFAULT '', final_answer TEXT,
                  steps TEXT NOT NULL DEFAULT '[]', analysis TEXT NOT NULL DEFAULT '',
                  source TEXT NOT NULL DEFAULT 'legacy_unknown', confidence REAL,
                  warnings TEXT NOT NULL DEFAULT '[]', raw_json TEXT NOT NULL DEFAULT '{}',
                  created_at TEXT NOT NULL, content_hash TEXT NOT NULL DEFAULT '',
                  review_status TEXT NOT NULL DEFAULT 'unreviewed', reviewed_by INTEGER,
                  reviewed_at TEXT, reviewed_manifest_hash TEXT,
                  UNIQUE(project_id, question_id, sub_question_id)
                )
            """)
            for row in db.conn.execute("SELECT * FROM paper_reference_answers").fetchall():
                data = dict(row)
                try:
                    raw = json.loads(data.get("raw_json") or "{}")
                except (ValueError, TypeError):
                    raw = {}
                sub = str(raw.get("sub_question_id") or "") if isinstance(raw, dict) else ""
                names = list(data) + ["sub_question_id"]
                db.conn.execute(
                    f"INSERT INTO paper_reference_answers_v3 ({','.join(names)}) VALUES ({','.join('?' for _ in names)})",
                    (*data.values(), sub),
                )
            db.conn.execute("DROP TABLE paper_reference_answers")
            db.conn.execute("ALTER TABLE paper_reference_answers_v3 RENAME TO paper_reference_answers")

    _DEFAULT_MIGRATIONS.append(_migration_0004_reference_evidence)

    @staticmethod
    def _migration_0005_approved_evidence(db: "Database") -> None:
        db.conn.execute("""CREATE TABLE IF NOT EXISTS approved_report_revisions (
            revision_id INTEGER PRIMARY KEY AUTOINCREMENT,
            job_id TEXT NOT NULL, revision INTEGER NOT NULL,
            project_id TEXT NOT NULL, student_id TEXT NOT NULL, reviewed_by INTEGER NOT NULL,
            reviewed_at TEXT NOT NULL, observed_at TEXT NOT NULL, time_source TEXT NOT NULL,
            evidence_json TEXT NOT NULL, payload_json TEXT NOT NULL,
            evidence_hash TEXT NOT NULL, source_result_hash TEXT NOT NULL,
            UNIQUE(job_id, revision))""")
        db.conn.execute("CREATE INDEX IF NOT EXISTS idx_approved_evidence_owner ON approved_report_revisions(reviewed_by,student_id,revision_id)")
        db.conn.execute("""CREATE TRIGGER IF NOT EXISTS approved_evidence_immutable
            BEFORE UPDATE ON approved_report_revisions BEGIN
            SELECT RAISE(ABORT, 'approved evidence is immutable'); END""")

    _DEFAULT_MIGRATIONS.append(_migration_0005_approved_evidence)

    @staticmethod
    def _migration_0006_learning_context_freeze(db: "Database") -> None:
        """Phase A1: 添加学习上下文冻结字段。

        在 approved_report_revisions 表添加：
        - learning_context_json: LearningContext 序列化 JSON
        - context_hash: SHA-256 摘要，用于快速比较
        - owner_user_id: owner 隔离（从 reviewed_by 派生）
        - student_pk: 学生主键（从 students 表查询）
        """
        def has_column(table: str, column: str) -> bool:
            cur = db.conn.execute(f"PRAGMA table_info({table})")
            return column in {row[1] for row in cur.fetchall()}

        if not has_column("approved_report_revisions", "learning_context_json"):
            db.conn.execute(
                "ALTER TABLE approved_report_revisions "
                "ADD COLUMN learning_context_json TEXT"
            )

        if not has_column("approved_report_revisions", "context_hash"):
            db.conn.execute(
                "ALTER TABLE approved_report_revisions "
                "ADD COLUMN context_hash TEXT"
            )

        if not has_column("approved_report_revisions", "owner_user_id"):
            db.conn.execute(
                "ALTER TABLE approved_report_revisions "
                "ADD COLUMN owner_user_id INTEGER REFERENCES users(id)"
            )
            # 回填 owner_user_id = reviewed_by
            db.conn.execute(
                "UPDATE approved_report_revisions "
                "SET owner_user_id = reviewed_by "
                "WHERE owner_user_id IS NULL"
            )

        if not has_column("approved_report_revisions", "student_pk"):
            db.conn.execute(
                "ALTER TABLE approved_report_revisions "
                "ADD COLUMN student_pk INTEGER REFERENCES students(id)"
            )
            # 回填 student_pk（通过 student_id 关联）
            db.conn.execute("""
                UPDATE approved_report_revisions
                SET student_pk = (
                    SELECT s.id
                    FROM students s
                    WHERE s.student_id = approved_report_revisions.student_id
                      AND s.created_by = approved_report_revisions.owner_user_id
                    LIMIT 1
                )
                WHERE student_pk IS NULL
            """)

        # 添加索引优化查询
        db.conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_approved_evidence_owner_student "
            "ON approved_report_revisions(owner_user_id, student_pk, revision_id)"
        )
        db.conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_approved_evidence_project_owner "
            "ON approved_report_revisions(project_id, owner_user_id, student_pk)"
        )

    _DEFAULT_MIGRATIONS.append(_migration_0006_learning_context_freeze)

    @staticmethod
    def _migration_0007_question_variants(db: "Database") -> None:
        # Keep task history when a project is deleted. Visibility requires a live project.
        db.conn.execute("""CREATE TABLE IF NOT EXISTS question_variant_jobs (
            job_id TEXT PRIMARY KEY, created_by INTEGER NOT NULL,
            project_id TEXT, question_id TEXT, parent_job_id TEXT,
            source_kind TEXT NOT NULL, request_id TEXT NOT NULL, input_hash TEXT NOT NULL,
            payload_json TEXT NOT NULL, config_json TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'queued', stage TEXT NOT NULL DEFAULT 'queued',
            execution_no INTEGER NOT NULL DEFAULT 0, attempts INTEGER NOT NULL DEFAULT 0,
            outcome TEXT, issues_json TEXT NOT NULL DEFAULT '[]',
            created_at TEXT NOT NULL, updated_at TEXT NOT NULL, finished_at TEXT,
            UNIQUE(created_by, request_id))""")
        db.conn.execute("""CREATE INDEX IF NOT EXISTS idx_variant_owner
            ON question_variant_jobs(created_by, created_at)""")
        db.conn.execute("""CREATE INDEX IF NOT EXISTS idx_variant_question
            ON question_variant_jobs(project_id, question_id, created_at)""")
        db.conn.execute("""CREATE INDEX IF NOT EXISTS idx_variant_queue
            ON question_variant_jobs(status, created_at)""")

    _DEFAULT_MIGRATIONS.append(_migration_0007_question_variants)

    def _run_migrations(self) -> None:
        """Apply pending schema migrations in order, advancing schema_version.

        ``schema_version`` stores the count of applied migrations (= the
        current schema revision). Each migration in ``self._migrations``
        advances the version by exactly one. This lets different Database
        instances (e.g. app.db vs mastery.db) carry independent migration
        sequences without key collisions.
        """
        row = self.conn.execute("SELECT version FROM schema_version WHERE id = 1").fetchone()
        current = int(row["version"]) if row else 0
        for index, migration in enumerate(self._migrations[current:], start=1):
            target = current + index
            migration(self)
            self.execute(
                "UPDATE schema_version SET version = ?, updated_at = ? WHERE id = 1",
                (target, self._now_iso()),
            )

    @staticmethod
    def _now_iso() -> str:
        from datetime import datetime, timezone
        return datetime.now(timezone.utc).isoformat()

    def execute(self, sql: str, params: tuple[Any, ...] = ()) -> sqlite3.Cursor:
        with self._lock:
            try:
                cur = self.conn.execute(sql, params)
                if self._transaction_depth == 0:
                    self.conn.commit()
                return cur
            except BaseException:
                if self._transaction_depth == 0:
                    self.conn.rollback()
                raise

    @contextmanager
    def transaction(self):
        """Keep repository calls atomic, including nested service operations."""
        with self._lock:
            depth = self._transaction_depth
            savepoint = f"app_transaction_{depth}"
            self.conn.execute("BEGIN IMMEDIATE" if depth == 0 else f"SAVEPOINT {savepoint}")
            self._transaction_depth += 1
            try:
                yield self
                if depth == 0:
                    self.conn.commit()
                else:
                    self.conn.execute(f"RELEASE SAVEPOINT {savepoint}")
            except BaseException:
                if depth == 0:
                    self.conn.rollback()
                else:
                    self.conn.execute(f"ROLLBACK TO SAVEPOINT {savepoint}")
                    self.conn.execute(f"RELEASE SAVEPOINT {savepoint}")
                raise
            finally:
                self._transaction_depth = depth

    def query_one(self, sql: str, params: tuple[Any, ...] = ()) -> sqlite3.Row | None:
        with self._lock:
            cur = self.conn.execute(sql, params)
            row = cur.fetchone()
            return row

    def query_all(self, sql: str, params: tuple[Any, ...] = ()) -> list[sqlite3.Row]:
        with self._lock:
            cur = self.conn.execute(sql, params)
            return cur.fetchall()

    def with_lock(self):
        return self._lock
