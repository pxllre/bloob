"""
Database Auto-Sync System
Automatically syncs database schema with scheme.sql
"""

import logging
import re
from pathlib import Path

log = logging.getLogger(__name__)


def _strip_sql_comments(sql: str) -> str:
    """
    Remove SQL line comments (-- ... to end of line) while preserving any
    '--' that appears inside a single-quoted string literal.

    auto_sync() parses column definitions by splitting on commas, so inline
    comments (which frequently contain commas, quotes and SQL keywords like
    'or') must be removed first or they get mis-parsed as bogus columns.
    """
    out = []
    in_quote = False
    i = 0
    n = len(sql)
    while i < n:
        ch = sql[i]
        if ch == "'":
            # Toggle quote state (handles '' escaped quote naturally:
            # the second quote just toggles back on)
            in_quote = not in_quote
            out.append(ch)
            i += 1
        elif not in_quote and ch == "-" and i + 1 < n and sql[i + 1] == "-":
            # Skip to end of line
            while i < n and sql[i] != "\n":
                i += 1
        else:
            out.append(ch)
            i += 1
    return "".join(out)


async def auto_sync(pg_pool):
    """
    Automatically sync database schema with scheme.sql.
    - Creates missing tables
    - Adds missing columns
    - Does NOT drop or modify existing data
    """
    schema_file = Path(__file__).parent / "scheme.sql"

    if not schema_file.exists():
        print("  ✗ scheme.sql not found")
        return

    schema_sql = _strip_sql_comments(schema_file.read_text())

    async with pg_pool.acquire() as conn:
        # SAFETY CHECK: Prevent creating duplicate tables with backup_phase suffix
        backup_tables = await conn.fetch("""
            SELECT table_name FROM information_schema.tables 
            WHERE table_schema = 'public' AND table_name LIKE '%backup_phase%'
        """)

        if backup_tables:
            print(f"  ⚠️  WARNING: Found {len(backup_tables)} tables with 'backup_phase' suffix:")
            for row in backup_tables:
                print(f"    - {row['table_name']}")
            print("  ⚠️  Run: python3 fix_db_now.py to fix table names before syncing")
            print("  ⚠️  Skipping auto-sync to prevent conflicts")
            return

        # Parse CREATE TABLE statements
        table_pattern = r"CREATE TABLE IF NOT EXISTS (\w+)\s*\((.*?)\);"
        tables = re.findall(table_pattern, schema_sql, re.DOTALL | re.IGNORECASE)

        for table_name, columns_def in tables:
            # Check if table exists
            table_exists = await conn.fetchval(
                """
                SELECT EXISTS (
                    SELECT FROM information_schema.tables 
                    WHERE table_name = $1
                )
            """,
                table_name,
            )

            if not table_exists:
                # Create the entire table
                create_stmt = f"CREATE TABLE IF NOT EXISTS {table_name} ({columns_def});"
                try:
                    await conn.execute(create_stmt)
                    print(f"    ✓ Created table: {table_name}")
                except Exception as e:
                    print(f"    ✗ Failed to create table {table_name}: {e}")
                continue

            # Table exists, check for missing columns
            # Parse column definitions - handle commas inside quoted strings
            column_lines = []
            current_col = ""
            in_quotes = False
            quote_char = None

            for char in columns_def:
                if char in ("'", '"') and (not in_quotes or char == quote_char):
                    in_quotes = not in_quotes
                    if in_quotes:
                        quote_char = char
                    else:
                        quote_char = None
                    current_col += char
                elif char == "," and not in_quotes:
                    if current_col.strip():
                        column_lines.append(current_col.strip())
                    current_col = ""
                else:
                    current_col += char

            # Add the last column
            if current_col.strip():
                column_lines.append(current_col.strip())

            for col_line in column_lines:
                col_line = col_line.strip()

                # Skip constraints and empty lines
                if not col_line or col_line.upper().startswith(
                    ("PRIMARY KEY", "FOREIGN KEY", "UNIQUE", "CHECK", "CONSTRAINT")
                ):
                    continue

                # Extract column name (first word)
                col_match = re.match(r"(\w+)\s+(.+)", col_line)
                if not col_match:
                    continue

                col_name = col_match.group(1)
                col_def = col_match.group(2)

                # Check if column exists
                col_exists = await conn.fetchval(
                    """
                    SELECT EXISTS (
                        SELECT FROM information_schema.columns 
                        WHERE table_name = $1 AND column_name = $2
                    )
                """,
                    table_name,
                    col_name,
                )

                if not col_exists:
                    # Add the missing column
                    try:
                        # Use dollar-quoted strings for complex defaults (like JSONB)
                        # Replace single-quoted defaults with dollar-quoted equivalents
                        safe_col_def = col_def
                        if "DEFAULT '" in col_def and ("JSONB" in col_def.upper() or "JSON" in col_def.upper()):
                            # Extract the default value and use dollar quoting
                            # Handle nested quotes in JSON by finding the matching closing quote
                            match = re.search(r"DEFAULT\s+'(.+?)'(?:\s|$)", col_def, re.DOTALL)
                            if match:
                                default_value = match.group(1)
                                safe_col_def = col_def.replace(
                                    f"DEFAULT '{default_value}'", f"DEFAULT $${default_value}$$"
                                )

                        await conn.execute(f"ALTER TABLE {table_name} ADD COLUMN {col_name} {safe_col_def}")
                        print(f"    ✓ Added column: {table_name}.{col_name}")
                    except Exception as e:
                        print(f"    ✗ Failed to add column {table_name}.{col_name}: {e}")

        # Run indexes.sql if exists
        indexes_file = Path(__file__).parent / "indexes.sql"
        if indexes_file.exists():
            indexes_sql = indexes_file.read_text()
            try:
                await conn.execute(indexes_sql)
                print("    ✓ Indexes synced")
            except Exception:
                # Indexes might already exist, that's okay
                log.exception("auto_sync failed")

        # New ticket options get a gray Delete button (the column used to default to red)
        try:
            await conn.execute("ALTER TABLE ticket_options ALTER COLUMN delete_button_style SET DEFAULT 'secondary'")
        except Exception:
            log.exception("auto_sync failed")

        # Ensure all users' bank_capacity has at least 100,000 baseline without resetting upgraded capacity
        try:
            await conn.execute("UPDATE user_gambling_economy SET bank_capacity = 100000 WHERE bank_capacity IS NULL")
            print("    ✓ Ensured user bank_capacity baseline (100,000)")
        except Exception:
            log.exception("auto_sync failed")
