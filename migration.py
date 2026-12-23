"""Upgrade the original SQLite schema atomically before the application opens."""
from sqlalchemy.schema import CreateTable
from models import DrivingSession

def migrate(engine):
    if engine.dialect.name != 'sqlite':
        return
    with engine.connect() as connection:
        connection.exec_driver_sql('PRAGMA foreign_keys=OFF')
        connection.exec_driver_sql('BEGIN IMMEDIATE')
        try:
            sql = connection.exec_driver_sql("SELECT sql FROM sqlite_master WHERE name='driving_sessions'").scalar() or ''
            if 'target_angle >= 40' in sql:
                ddl = str(CreateTable(DrivingSession.__table__).compile(engine))
                connection.exec_driver_sql(ddl.replace('CREATE TABLE driving_sessions', 'CREATE TABLE sessions_upgrade', 1))
                connection.exec_driver_sql('INSERT INTO sessions_upgrade SELECT * FROM driving_sessions')
                connection.exec_driver_sql('DROP TABLE driving_sessions')
                connection.exec_driver_sql('ALTER TABLE sessions_upgrade RENAME TO driving_sessions')
                for index in DrivingSession.__table__.indexes:
                    index.create(connection)
            columns = connection.exec_driver_sql('PRAGMA table_info(demerits)').all()
            if columns and 'points_at_entry' not in [column[1] for column in columns]:
                connection.exec_driver_sql('ALTER TABLE demerits ADD COLUMN points_at_entry INTEGER')
                connection.exec_driver_sql('UPDATE demerits SET points_at_entry=(SELECT points FROM demerit_types WHERE id=demerits.type_id)')
            upgrade_bookings(connection)
            if connection.exec_driver_sql('PRAGMA foreign_key_check').first():
                raise ValueError('Database contains broken references')
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.exec_driver_sql('PRAGMA foreign_keys=ON')


def upgrade_bookings(connection):
    columns = {row[1] for row in connection.exec_driver_sql('PRAGMA table_info(exam_bookings)')}
    if not columns:
        return  # New installs create the current ORM table after migration.
    additions = {
        'receipt_code': 'VARCHAR(48)', 'license_class': 'VARCHAR(2)',
        'readiness_score': 'FLOAT', 'preferred_date': 'DATE', 'scheduled_date': 'DATE',
        'reviewer_notes': 'TEXT',
        'sandbox_fee_label': "VARCHAR(80) NOT NULL DEFAULT 'RM 0.00 (FYP Simulation Sandbox)'",
    }
    for name, definition in additions.items():
        if name not in columns:
            connection.exec_driver_sql(f'ALTER TABLE exam_bookings ADD COLUMN {name} {definition}')
    connection.exec_driver_sql("""
        UPDATE exam_bookings SET receipt_code = printf('JPJ-MOCK-%s-%04d',
            strftime('%Y', requested_at, '+8 hours'), id)
        WHERE receipt_code IS NULL
    """)
    connection.exec_driver_sql('CREATE UNIQUE INDEX IF NOT EXISTS ux_booking_receipt ON exam_bookings(receipt_code)')
