# -*- coding: utf-8 -*-
from odoo import _, api, fields, models
from odoo.exceptions import UserError


class OtmB2bKmWalletTxn(models.Model):
    """Executive's travel-reimbursement wallet.

    Approving a Day Trip CREDITS the wallet with its amount (KM x rate);
    the Manager records PAYOUTS when the money is actually paid. Reopening
    an approved trip REVERSES its credit. Balance = sum(signed_amount)."""
    _name = 'otm.b2b.km.wallet.txn'
    _description = 'B2B KM Wallet Transaction'
    _order = 'id desc'

    user_id = fields.Many2one('res.users', string='Executive', required=True, index=True, readonly=True)
    date = fields.Datetime(default=fields.Datetime.now, readonly=True)
    txn_type = fields.Selection([
        ('credit', 'Reimbursement Credit'),
        ('payout', 'Payout'),
        ('reversal', 'Credit Reversed'),
    ], string='Type', required=True, readonly=True)
    amount = fields.Monetary(required=True, readonly=True, currency_field='currency_id')
    signed_amount = fields.Monetary(compute='_compute_signed', store=True, currency_field='currency_id',
                                    string='Balance Effect')
    trip_id = fields.Many2one('otm.b2b.day.trip', string='Day Trip', readonly=True, index=True, ondelete='restrict')
    reversed = fields.Boolean(readonly=True, help='Credit that was cancelled because the trip was reopened.')
    reference = fields.Char(string='Payment Reference', readonly=True)
    note = fields.Char(readonly=True)
    created_by_id = fields.Many2one('res.users', string='Recorded By', readonly=True,
                                    default=lambda self: self.env.uid)
    company_id = fields.Many2one('res.company', default=lambda self: self.env.company, readonly=True)
    currency_id = fields.Many2one(related='company_id.currency_id')

    @api.depends('txn_type', 'amount')
    def _compute_signed(self):
        for rec in self:
            rec.signed_amount = rec.amount if rec.txn_type == 'credit' else -rec.amount

    @api.model
    def _balance(self, user):
        groups = self.sudo()._read_group([('user_id', '=', user.id)], [], ['signed_amount:sum'])
        return groups[0][0] or 0.0

    def unlink(self):
        raise UserError(_('Wallet transactions cannot be deleted. Use a reversal.'))


class OtmB2bDayTripWallet(models.Model):
    _inherit = 'otm.b2b.day.trip'

    def action_approve(self):
        res = super().action_approve()
        Txn = self.env['otm.b2b.km.wallet.txn'].sudo()
        for rec in self:
            if rec.amount <= 0:
                continue
            if Txn.search_count([('trip_id', '=', rec.id), ('txn_type', '=', 'credit'), ('reversed', '=', False)]):
                continue  # already credited: approving twice never pays twice
            Txn.create({'user_id': rec.user_id.id, 'txn_type': 'credit', 'amount': rec.amount, 'trip_id': rec.id,
                        'note': _('Trip %(d)s: %(km).1f km', d=rec.trip_date, km=rec.total_km)})
        return res

    def action_reopen(self):
        Txn = self.env['otm.b2b.km.wallet.txn'].sudo()
        for rec in self:
            for credit in Txn.search([('trip_id', '=', rec.id), ('txn_type', '=', 'credit'),
                                      ('reversed', '=', False)]):
                credit.write({'reversed': True})
                Txn.create({'user_id': credit.user_id.id, 'txn_type': 'reversal', 'amount': credit.amount,
                            'trip_id': rec.id, 'note': _('Trip reopened - credit reversed')})
        return super().action_reopen()
