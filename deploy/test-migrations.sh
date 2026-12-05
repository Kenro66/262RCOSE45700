#!/usr/bin/env bash
set -euo pipefail

export POSTGRES_PASSWORD=ci-test-only
export COMPOSE_PROJECT_NAME="rag-migration-test-$$"
compose=(docker compose -f docker-compose.yml -f deploy/compose.production.yml)
db=("${compose[@]}" exec -T postgres psql -X -v ON_ERROR_STOP=1 -U rag -d p4rag)
pending=storage/migrations/998_ci_test.sql
rollback=storage/migrations/997_ci_test.sql
broken=storage/migrations/999_ci_test.sql
if [[ -e "$pending" || -e "$rollback" || -e "$broken" ]]; then
  printf '%s\n' 'Migration test paths already exist' >&2
  exit 1
fi
trap 'rm -f "$pending" "$rollback" "$broken"; "${compose[@]}" down -v' EXIT

"${compose[@]}" up -d --wait postgres
# Simulate a database with an earlier migration already applied manually.
"${db[@]}" --single-transaction -f /dev/stdin < storage/migrations/070_chat_persistence.sql
# Recreate the shape of a pre-workspace database and seed data before migration.
"${db[@]}" <<'SQL'
ALTER TABLE documents DROP COLUMN workspace_code;
INSERT INTO documents (document_id, filename, status, page_count)
VALUES ('ci-legacy-doc', 'example.pdf', 'READY', 1);
INSERT INTO chunks (chunk_id, document_id, schema_version, chunk_index, page_index,
                    page_number, text, token_count, embedding)
VALUES ('ci-legacy-chunk', 'ci-legacy-doc', '1', 0, 0, 1, 'example text', 2,
        array_fill(1::real, ARRAY[1024])::vector);
INSERT INTO chat_sessions (session_id, title, deleted)
VALUES ('ci-legacy-chat', 'Earlier chat', false);
SQL
printf '%s\n' 'CREATE TABLE ci_migration_probe (value integer);' > "$pending"

migrate() { bash deploy/migrate.sh | "${db[@]}"; }
scalar() { "${db[@]}" -Atc "$1"; }

migrate
migrate
[[ $(scalar 'SELECT count(*) FROM public.schema_migrations') == 7 ]]
[[ $(scalar "SELECT to_regclass('chat_retrieval_attempts') IS NOT NULL") == t ]]
[[ $(scalar "SELECT count(*) FROM workspaces WHERE code = 'demo'") == 1 ]]
[[ $(scalar "SELECT workspace_code FROM documents WHERE document_id = 'ci-legacy-doc'") == demo ]]
[[ $(scalar "SELECT text || ':' || vector_dims(embedding) FROM chunks WHERE chunk_id = 'ci-legacy-chunk'") == 'example text:1024' ]]
[[ $(scalar "SELECT workspace_code IS NULL FROM chat_sessions WHERE session_id = 'ci-legacy-chat'") == t ]]

printf '%s\n' 'CREATE TABLE ci_migration_rollback (value integer);' > "$rollback"
printf '%s\n' 'SELECT 1 / 0;' > "$broken"
if migrate; then
  printf '%s\n' 'Expected invalid migration to fail' >&2
  exit 1
fi
[[ $(scalar "SELECT to_regclass('ci_migration_rollback') IS NULL") == t ]]
[[ $(scalar 'SELECT count(*) FROM public.schema_migrations') == 7 ]]
