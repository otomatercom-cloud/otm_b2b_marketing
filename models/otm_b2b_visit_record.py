# -*- coding: utf-8 -*-
import uuid
from datetime import timedelta

from odoo import api, fields, models, _
import logging

from odoo.exceptions import ValidationError

_logger = logging.getLogger(__name__)


class OtmB2bVisitRecord(models.Model):
    """One record per actual field visit made by a Marketing Executive."""
    _name = 'otm.b2b.visit.record'
    _description = 'B2B Visit Record'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _order = 'visit_date desc, id desc'

    name = fields.Char(string='Visit Number', copy=False, readonly=True,
                        default=lambda self: _('New'))
    institution_id = fields.Many2one(
        'otm.b2b.institution', string='Institution', required=True,
        tracking=True, index=True)
    visit_plan_id = fields.Many2one('otm.b2b.visit.plan', string='Visit Plan', readonly=True, copy=False)
    user_id = fields.Many2one(
        'res.users', string='Marketing Executive', required=True, tracking=True,
        default=lambda self: self.env.user)
    visit_date = fields.Date(string='Visit Date', required=True, tracking=True,
                              default=fields.Date.context_today)

    checkin_time = fields.Datetime(string='Check In Time')
    checkin_photo = fields.Image(string='Check-in Photo', max_width=1280, max_height=1280, attachment=True,
                                 help='Live photo taken by the executive at check-in (mobile app).')
    checkout_time = fields.Datetime(string='Check Out Time')
    duration = fields.Float(string='Duration (Hours)', compute='_compute_duration', store=True)

    gps_latitude = fields.Float(string='GPS Latitude', digits=(16, 6))
    gps_longitude = fields.Float(string='GPS Longitude', digits=(16, 6))
    map_url = fields.Char(string='Map Link', compute='_compute_map_url')
    visit_purpose = fields.Selection([
        ('visit', 'Institution Visit'),
        ('seminar', 'Seminar'),
    ], string='Visit Purpose', tracking=True,
        help='Chosen by the executive at check-in time (mobile app).')

    state = fields.Selection([
        ('draft', 'Draft'),
        ('completed', 'Completed'),
        ('partially_completed', 'Partially Completed'),
        ('cancelled', 'Cancelled'),
    ], string='Visit Status', default='draft', required=True, tracking=True)

    marketing_activity_type_id = fields.Many2one(
        'otm.b2b.activity.type', string='Activity Type', tracking=True)
    remarks = fields.Text(string='Remarks')
    # Who was actually met on this visit - picked from the institution's own
    # contact directory (otm.b2b.institution.contact) rather than free-typed,
    # so a contact logged on one visit shows up again as a pickable option on
    # every later visit to the same institution instead of being retyped (and
    # possibly misspelled/duplicated) each time.
    contact_ids = fields.Many2many(
        'otm.b2b.institution.contact', string='Contacts Met',
        help='Contact persons met during this visit. New contacts added here are '
             'saved to the institution\'s contact directory for future visits too.')
    # Kept as a plain-text, stored *summary* of contact_ids (comma-joined
    # names) purely so anything that still reads/searches the old free-typed
    # "Contact Person" text field (list views, exports, reports) keeps
    # working. Never write to this directly anymore - set contact_ids and
    # this recomputes itself.
    contact_person = fields.Char(
        string='Contact Person', compute='_compute_contact_person', store=True,
        help='Auto-filled from Contacts Met above.')
    discussion_summary = fields.Text(string='Discussion Summary')
    next_followup_date = fields.Date(string='Next Followup Date', tracking=True)
    next_action = fields.Char(string='Next Action')

    collected_prospect_count = fields.Integer(string='Collected Prospect Count')
    collected_student_count = fields.Integer(string='Collected Student Count')
    collected_parent_count = fields.Integer(string='Collected Parent Count')
    collected_faculty_contact_count = fields.Integer(string='Collected Faculty Contact Count')
    interested_courses = fields.Text(string='Interested Courses')
    competitor_name = fields.Char(string='Competitor Name')
    competitor_fees = fields.Monetary(string='Competitor Fees', currency_field='currency_id')
    currency_id = fields.Many2one('res.currency', default=lambda self: self.env.company.currency_id)

    photo = fields.Image(string='Photo', max_width=1920, max_height=1920)
    business_card = fields.Image(string='Business Card', max_width=1920, max_height=1920)
    location_photo = fields.Image(string='Location Photo', max_width=1920, max_height=1920)
    attachment_ids = fields.Many2many('ir.attachment', string='Attachments')

    lead_ids = fields.One2many('otm.b2b.lead', 'visit_id', string='Leads Collected')
    lead_count = fields.Integer(string='Lead Count', compute='_compute_lead_count')
    leads_collected_count = fields.Integer(
        string='Leads Collected (Count)',
        help='A plain manually-entered number of leads collected on this visit - for '
             'when you have an aggregate count but not individual Lead records to link '
             '(e.g. historical data import, or a quick log without full lead details). '
             'This is separate from Lead Count above, which counts actual linked Lead '
             'records under "Leads Collected".')

    company_id = fields.Many2one(
        'res.company', string='Company', required=True,
        default=lambda self: self.env.company)

    # Public, token-protected link so a Marketing Executive can complete a
    # visit from their phone without a backend login (backup to the
    # in-app wizard). No 'portal'/'website' module dependency needed -
    # this is a plain public controller guarded by the token below.
    access_token = fields.Char(string='Access Token', copy=False, readonly=True,
                                default=lambda self: uuid.uuid4().hex)
    portal_url = fields.Char(string='Portal Link', compute='_compute_portal_url')
    telegram_not_submitted_reminder_sent = fields.Boolean(
        string='Not-Submitted Reminder Sent', copy=False, default=False,
        help='Internal flag so the "forgot to submit" nudge only fires once per visit.')

    _sql_constraints = [
        ('name_uniq', 'unique(name, company_id)', 'Visit Number must be unique per company.'),
    ]

    @api.depends('checkin_time', 'checkout_time')
    def _compute_duration(self):
        for rec in self:
            if rec.checkin_time and rec.checkout_time and rec.checkout_time > rec.checkin_time:
                delta = rec.checkout_time - rec.checkin_time
                rec.duration = round(delta.total_seconds() / 3600.0, 2)
            else:
                rec.duration = 0.0

    def _compute_lead_count(self):
        for rec in self:
            rec.lead_count = len(rec.lead_ids)

    @api.depends('contact_ids.name')
    def _compute_contact_person(self):
        # sudo() here on purpose (see ODOO19_RULES.md #21): this visit
        # record is already scoped to whoever owns it, so reading the
        # linked contacts' names for this plain-text summary is legitimate
        # even if the institution they're filed under was reassigned away
        # from this user after the visit - otherwise this compute would
        # throw AccessError the moment that happens, same failure shape as
        # the dashboard bug fixed earlier today.
        for rec in self:
            rec.contact_person = ', '.join(rec.contact_ids.sudo().mapped('name'))

    def _compute_map_url(self):
        for rec in self:
            rec.map_url = (
                f"https://www.google.com/maps?q={rec.gps_latitude},{rec.gps_longitude}"
                if rec.gps_latitude or rec.gps_longitude else False
            )

    def _compute_portal_url(self):
        base_url = self.env['ir.config_parameter'].sudo().get_param('web.base.url')
        for rec in self:
            # A real saved record always has an int id; an unsaved/onchange
            # record has a NewId placeholder instead. Checking
            # isinstance(..., int) avoids depending on NewId's exact import
            # path (it moved from odoo.models to odoo.orm.identifiers
            # between versions) - this check is stable across versions.
            is_saved = isinstance(rec.id, int)
            rec.portal_url = (
                f"{base_url}/b2b/visit/{rec.id}/{rec.access_token}"
                if is_saved and rec.access_token else False
            )

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('name', _('New')) == _('New'):
                vals['name'] = self.env['ir.sequence'].next_by_code('otm.b2b.visit.record') or _('New')
        return super().create(vals_list)

    def write(self, vals):
        # Snapshot who's newly becoming 'completed' in this write BEFORE
        # applying it, so the confirmation fires exactly once no matter
        # which of the three completion paths triggered it (backend
        # button, the Complete Visit wizard, or the public portal form) -
        # a single choke point instead of three separate call sites that
        # could drift out of sync with each other.
        newly_completed = self.browse()
        if vals.get('state') == 'completed':
            newly_completed = self.filtered(lambda v: v.state != 'completed')
        result = super().write(vals)
        new_state = vals.get('state')
        if new_state in ('completed', 'partially_completed', 'cancelled'):
            for visit in self:
                plan = visit.visit_plan_id.sudo()
                if not plan:
                    continue
                if new_state in ('completed', 'partially_completed') and plan.state in ('planned', 'in_progress'):
                    plan.write({'state': 'completed'})
                elif new_state == 'cancelled' and plan.state == 'in_progress':
                    plan.write({'state': 'planned', 'visit_record_id': False})
        for visit in newly_completed:
            if visit.user_id.otm_telegram_connected:
                text = self.env['otm.b2b.telegram.template']._render(
                    'visit_completed', institution=visit.institution_id.name)
                if text:
                    visit.user_id._otm_telegram_send(text)
        return result

    def action_check_in(self):
        if self.filtered('checkin_time'):
            raise ValidationError(_('This visit is already checked in.'))
        self.write({'checkin_time': fields.Datetime.now()})

    def action_check_out(self, latitude=None, longitude=None, when=None):
        # Idempotent: a double tap / retry must not fail or overwrite the
        # first check-out time, and nothing after the write may block it.
        pending = self.filtered(lambda v: not v.checkout_time)
        pending.write({'checkout_time': when or fields.Datetime.now()})
        for visit in pending:
            # Fallback capture: check-in's GPS attempt is the primary one
            # (most relevant to "where did the visit happen"), but if that
            # failed to get a fix (weak indoor signal etc.), check-out is
            # a second chance rather than leaving the visit with nothing.
            if (not visit.gps_latitude and not visit.gps_longitude
                    and latitude is not None and longitude is not None):
                visit.write({'gps_latitude': latitude, 'gps_longitude': longitude})
            try:
                if visit.user_id.otm_telegram_connected:
                    visit.user_id._otm_telegram_send(
                        f"Checked out of {visit.institution_id.name}.\n"
                        f"Log the activity type and remarks here: {visit.portal_url}"
                    )
            except Exception:  # never let a notification block check-out
                _logger.exception('otm_b2b_marketing: check-out notification failed')

    def action_mark_completed(self):
        self.write({'state': 'completed'})

    def action_mark_partial(self):
        self.write({'state': 'partially_completed'})

    def action_cancel(self):
        self.write({'state': 'cancelled'})

    def action_reset_draft(self):
        self.write({'state': 'draft'})

    def action_open_complete_wizard(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Complete Visit'),
            'res_model': 'otm.b2b.visit.complete.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {'default_visit_record_id': self.id},
        }

    def action_view_leads(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Leads Collected'),
            'res_model': 'otm.b2b.lead',
            'view_mode': 'list,form',
            'domain': [('visit_id', '=', self.id)],
            'context': {'default_visit_id': self.id, 'default_institution_id': self.institution_id.id},
        }

    @api.model
    def _cron_send_visit_not_submitted_reminders(self):
        """Scheduled action (runs hourly): nudge an officer on Telegram if
        they checked in but haven't submitted (completed) the visit after
        the configured threshold - the "forgot to submit" reminder. The
        threshold is set on the Telegram Settings wizard, not hardcoded.
        Each visit is only nudged once (telegram_not_submitted_reminder_sent)."""
        threshold_hours = float(self.env['ir.config_parameter'].sudo().get_param(
            'otm_b2b_marketing.telegram_not_submitted_reminder_hours', '4.0') or 4.0)
        cutoff = fields.Datetime.now() - timedelta(hours=threshold_hours)
        overdue = self.search([
            ('checkin_time', '!=', False),
            ('checkin_time', '<=', cutoff),
            ('state', 'not in', ('completed', 'cancelled')),
            ('telegram_not_submitted_reminder_sent', '=', False),
        ])
        for visit in overdue:
            if visit.user_id.otm_telegram_connected:
                text = self.env['otm.b2b.telegram.template']._render(
                    'visit_not_submitted', institution=visit.institution_id.name,
                    hours=int(threshold_hours))
                if text:
                    visit.user_id._otm_telegram_send(text)
            visit.telegram_not_submitted_reminder_sent = True

    def unlink(self):
        for rec in self:
            if rec.state in ('completed', 'partially_completed') and not self.env.user.has_group(
                    'otm_b2b_marketing.group_otm_b2b_marketing_manager'):
                raise ValidationError(_(
                    'Completed visit records cannot be deleted by a Marketing Executive. '
                    'Ask a Marketing Manager or Head.'))
        # A plan must not stay "Checked In" pointing at a record that is gone.
        plans = self.mapped('visit_plan_id').filtered(lambda p: p.state == 'in_progress')
        result = super().unlink()
        if plans:
            plans.sudo().write({'state': 'planned', 'visit_record_id': False})
        return result
