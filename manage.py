"""School operator commands for the local training workspace."""
import argparse
import getpass
import os

from pwdlib import PasswordHash
from sqlalchemy import select, text

from bank import seed_bank
from database import Base, engine, SessionLocal
from migration import migrate
from models import DemeritType, ExamStandard, User


def seed_defaults(db):
    if db.get(ExamStandard, 1) is None:
        db.add(ExamStandard(id=1))
        seed_bank(db)
    for label, points, mandatory in [('Signal timing', 5, False), ('Clutch control', 5, False),
                                      ('Stop-line', 10, False), ('Kesalahan Mandatori', 100, True)]:
        if not db.scalar(select(DemeritType.id).where(DemeritType.label == label)):
            db.add(DemeritType(label=label, points=points, mandatory=mandatory))
    if os.getenv('JPJ_DEMO_ACCOUNTS', '1') == '1':
        for role in ('admin', 'instructor', 'student'):
            email = role + '@jpj.local'
            if not db.scalar(select(User.id).where(User.email == email)):
                db.add(User(name='Demo ' + role.title(), email=email, role=role, license_class='DA',
                            password_hash=PasswordHash.recommended().hash(role.title() + '123!')))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    create = commands.add_parser('create-user', help='Provision a local account')
    create.add_argument('--role', choices=['student', 'instructor', 'admin'], required=True)
    create.add_argument('--email', required=True)
    create.add_argument('--name', required=True)
    create.add_argument('--student-id')
    commands.add_parser('seed-showcase', help='Add the two worked example learners once')
    commands.add_parser('eval-model', help='Print a Markdown evaluation on independent synthetic data')
    args = parser.parse_args()

    if args.command == 'eval-model':
        from ml_predictor import evaluation_report
        print(evaluation_report())
        return
    migrate(engine)
    Base.metadata.create_all(engine)
    if args.command == 'seed-showcase':
        from showcase import seed_showcase
        with SessionLocal.begin() as db:
            if engine.dialect.name == 'sqlite':
                db.execute(text('BEGIN IMMEDIATE'))
            seed_defaults(db)
            try:
                messages = seed_showcase(db)
            except ValueError as error:
                parser.exit(1, str(error) + '\n')
        print('\n'.join(messages))
        return

    password = getpass.getpass('Password (12+ characters): ')
    if len(password) < 12 or password != getpass.getpass('Repeat password: '):
        parser.error('Passwords must match and contain at least 12 characters')
    email = args.email.strip().lower()
    if '@' not in email:
        parser.error('Provide a valid email')
    with SessionLocal.begin() as db:
        if db.scalar(select(User.id).where(User.email == email)):
            parser.error('Email already registered')
        db.add(User(email=email, name=args.name, role=args.role, student_id=args.student_id,
                    password_hash=PasswordHash.recommended().hash(password)))
    print('Account created. Start the server and sign in.')


if __name__ == '__main__':
    main()
