# -*- coding: utf-8 -*-
from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError


class OtmB2bKmWalletPayoutWizard(models.TransientModel):
    _name = 'otm.b2b.km.wallet.payout.wizard'
    _description = 'Record KM Wallet Payout'

    user_id = fields.Many2one('res.users', string='Executive', required=True)
    balance = fields.Monetary(compute='_compute_balance', currency_field='currency_id')
    amount = fields.Monetary(string='Amount Paid', required=True, currency_field='currency_id')
    reference = fields.Char(string='Payment Reference', help='Bank transfer / cash voucher no.')
    note = fields.Char()
    currency_id = fields.Many2one('res.currency', default=lambda self: self.env.company.currency_id)

    @api.depends('user_id')
    def _compute_balance(self):
        for rec in self:
            rec.balance = self.env['otm.b2b.km.wallet.txn']._balance(rec.user_id) if rec.user_id else 0.0

    @api.onchange('user_id')
    def _onchange_user_id(self):
        self.amount = max(self.balance, 0.0)

    def action_pay(self):
        self.ensure_one()
        if not self.env.user.has_group('otm_b2b_marketing.group_otm_b2b_marketing_manager'):
            raise AccessError(_('Only a Marketing Manager can record payouts.'))
        if self.amount <= 0:
            raise UserError(_('Enter the amount paid.'))
        if self.amount > self.balance + 0.005:
            raise UserError(_('Payout (%(a).2f) is more than the wallet balance (%(b).2f).',
                              a=self.amount, b=self.balance))
        self.env['otm.b2b.km.wallet.txn'].sudo().create({
            'user_id': self.user_id.id, 'txn_type': 'payout', 'amount': self.amount,
            'reference': self.reference, 'note': self.note or _('Payout'),
        })
        return {'type': 'ir.actions.act_window_close'}
