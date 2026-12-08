CREATE TABLE IF NOT EXISTS workspaces (
    code varchar(32) PRIMARY KEY
);

INSERT INTO workspaces (code)
SELECT 'demo'
UNION SELECT workspace_code FROM documents
UNION SELECT workspace_code FROM chat_sessions WHERE workspace_code IS NOT NULL
ON CONFLICT (code) DO NOTHING;
