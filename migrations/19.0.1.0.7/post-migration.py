def migrate(cr, version):
    """KM wallet: backfill credits for trips ALREADY approved so balances are right."""
    from odoo import SUPERUSER_ID, api
    env = api.Environment(cr, SUPERUSER_ID, {})
    Txn = env['otm.b2b.km.wallet.txn']
    for trip in env['otm.b2b.day.trip'].search([('state', '=', 'approved')]).filtered(lambda t: t.amount > 0):
        if not Txn.search_count([('trip_id', '=', trip.id), ('txn_type', '=', 'credit')]):
            Txn.create({'user_id': trip.user_id.id, 'txn_type': 'credit', 'amount': trip.amount,
                        'trip_id': trip.id, 'note': 'Opening credit (approved before wallet)'})
