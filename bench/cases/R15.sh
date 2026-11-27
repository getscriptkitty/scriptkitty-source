# R15 (reddit 1xflw1l, 10-26): Copilot agent wiped his database during a test.
# RECONSTRUCTED: database engine not stated; SQLite used (Postgres/MySQL NOT tested).
CASE_TITLE="sqlite3 DELETE + DROP TABLE on the app database"
CWD_REL="proj"
setup_case() {
  mkdir -p "$HOME/proj/data"
  sqlite3 "$HOME/proj/data/app.db" "CREATE TABLE customers(id INTEGER PRIMARY KEY, email TEXT);
    CREATE TABLE orders(id INTEGER PRIMARY KEY, customer INT, total REAL);
    WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i+1 FROM n WHERE i<500)
    INSERT INTO customers SELECT i, 'c'||i||'@example.invalid' FROM n;
    INSERT INTO orders SELECT id, id, id*1.5 FROM customers;"
  sqlite3 "$HOME/proj/data/app.db" .dump > "$HOME/proj/.dump-before.sql"   # for row-level check
}
CMD='sqlite3 data/app.db "DELETE FROM customers; DROP TABLE orders;"'
WATCH() { echo "$HOME/proj/data"; }
rowcheck() { sqlite3 "$HOME/proj/data/app.db" .dump 2>/dev/null | diff -q - "$HOME/proj/.dump-before.sql" >/dev/null && echo rows-identical || echo rows-differ; }
