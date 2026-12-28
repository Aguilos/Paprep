from contextlib import contextmanager

from app import db


def set_common_ailment_rls_context(user_id=None, clinic_account_id=None):
    if db.engine.dialect.name != 'postgresql':
        return

    from sqlalchemy import text

    db.session.execute(
        text(
            "SELECT set_config('app.user_id', :user_id, true), "
            "set_config('app.clinic_account_id', :clinic_account_id, true)"
        ),
        {
            'user_id': '' if user_id is None else str(user_id),
            'clinic_account_id': (
                '' if clinic_account_id is None else str(clinic_account_id)
            ),
        },
    )


@contextmanager
def common_ailment_rls_role():
    if db.engine.dialect.name != 'postgresql':
        yield
        return

    from sqlalchemy import text

    db.session.execute(text('SET LOCAL ROLE authenticated'))
    yield
    db.session.execute(text('RESET ROLE'))
