-- 审计表：checkpoint 表由 PostgresSaver.setup() 自动创建，这里只建业务审计表
CREATE TABLE IF NOT EXISTS audit_log (
    action_id      TEXT PRIMARY KEY,          -- 幂等键：interrupt() 前生成
    thread_id      TEXT NOT NULL,
    schema_version TEXT NOT NULL,
    proposal       JSONB NOT NULL,
    risk_level     TEXT NOT NULL,             -- 服务端定级，不来自模型
    approver       TEXT,
    decision       JSONB,                     -- approve / reject / approve_with_edits
    edit_diff      JSONB,                     -- 改参前后差异
    target_before  JSONB,
    target_after   JSONB,
    status         TEXT NOT NULL,             -- pending / executed / rejected / skipped / expired / failed
    result         TEXT,
    created_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at     TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_audit_thread ON audit_log(thread_id);
CREATE INDEX IF NOT EXISTS idx_audit_status_created ON audit_log(status, created_at);
