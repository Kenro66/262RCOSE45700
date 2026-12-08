-- Assign existing documents in place; ParsedPage, chunks and PDFs keep their IDs.
ALTER TABLE documents ADD COLUMN IF NOT EXISTS workspace_code varchar(32);
UPDATE documents SET workspace_code = 'demo' WHERE workspace_code IS NULL;
ALTER TABLE documents
    ALTER COLUMN workspace_code SET DEFAULT 'demo',
    ALTER COLUMN workspace_code SET NOT NULL;
CREATE INDEX IF NOT EXISTS ix_documents_workspace_status ON documents (workspace_code, status);

-- Previous sessions remain unassigned and are inaccessible in workspace mode.
ALTER TABLE chat_sessions ADD COLUMN IF NOT EXISTS workspace_code varchar(32);
CREATE INDEX IF NOT EXISTS ix_chat_sessions_workspace_updated
    ON chat_sessions (workspace_code, updated_at);
