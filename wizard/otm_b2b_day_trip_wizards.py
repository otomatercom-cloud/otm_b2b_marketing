# -*- coding: utf-8 -*-
from odoo import api, fields, models, _
from odoo.exceptions import AccessError, UserError

from ..models.otm_b2b_day_trip import (
    CHECKOUT_KM_PARAM, KM_RATE_PARAM, MANUAL_KM_PARAM, OFFLINE_KM_PARAM, km_flag)


class OtmB2bDayTripStartWizard(models.TransientModel):
    """Start the day from home: enter the starting meter reading."""
    _name = 'otm.b2b.day.trip.start.wizard'
    _description = 'Start Day Trip'

    start_meter = fields.Float(string='Start Meter Reading', digits=(12, 1), required=True)
    notes = fields.Char(string='Notes')
    rate_per_km = fields.Float(string='Rate per KM', digits=(16, 2), readonly=True)
    vehicle_type_id = fields.Many2one('otm.b2b.vehicle.type', string='Vehicle', required=True)

    @api.onchange('vehicle_type_id')
    def _onchange_vehicle_type_id(self):
        if self.vehicle_type_id.rate_per_km:
            self.rate_per_km = self.vehicle_type_id.rate_per_km

    @api.model
    def default_get(self, fields_list):
        res = super().default_get(fields_list)
        # Odometer continues from where the last completed trip ended.
        last = self.env['otm.b2b.day.trip'].search(
            [('user_id', '=', self.env.uid), ('state', '!=', 'in_progress')], order='trip_date desc, id desc', limit=1)
        if last and 'start_meter' in fields_list:
            res['start_meter'] = last.end_meter
        if last.vehicle_type_id:
            res['vehicle_type_id'] = last.vehicle_type_id.id
        res['rate_per_km'] = float(self.env['ir.config_parameter'].sudo().get_param(KM_RATE_PARAM, '0') or 0)
        return res

    def action_start(self):
        self.ensure_one()
        Trip = self.env['otm.b2b.day.trip']
        if Trip.search_count([('user_id', '=', self.env.uid), ('state', '=', 'in_progress')]):
            raise UserError(_('You already have a trip in progress. Complete it first.'))
        trip = Trip.create({
            'user_id': self.env.uid,
            'start_meter': self.start_meter,
            'notes': self.notes,
            'rate_per_km': self.rate_per_km,
            'vehicle_type_id': self.vehicle_type_id.id,
        })
        return {
            'type': 'ir.actions.act_window', 'res_model': 'otm.b2b.day.trip',
            'view_mode': 'form', 'res_id': trip.id,
        }


class OtmB2bDayTripStopWizard(models.TransientModel):
    """Reached a place: enter the meter reading there, or the km directly."""
    _name = 'otm.b2b.day.trip.stop.wizard'
    _description = 'Add Trip Stop'

    trip_id = fields.Many2one('otm.b2b.day.trip', required=True, readonly=True)
    last_meter = fields.Float(string='Last Meter Reading', digits=(12, 1), readonly=True)
    line_type = fields.Selection([('visit', 'Institution Visit'), ('other', 'Other Stop')],
                                 string='Stop Type', default='visit', required=True)
    visit_plan_id = fields.Many2one('otm.b2b.visit.plan', string="Today's Visit Plan")
    institution_id = fields.Many2one('otm.b2b.institution', string='Institution')
    location_name = fields.Char(string='Location')
    entry_mode = fields.Selection([('meter', 'Meter Reading'), ('km', 'Enter KM')],
                                  string='Entry', default='meter', required=True)
    meter_reading = fields.Float(string='Meter Reading', digits=(12, 1))
    manual_km = fields.Float(string='KM Travelled', digits=(12, 1))
    km_entry_on = fields.Boolean(compute='_compute_km_entry_on')
    manual_km_on = fields.Boolean(compute='_compute_km_entry_on')

    @api.depends('line_type')
    def _compute_km_entry_on(self):
        checkout_on = km_flag(self.env, CHECKOUT_KM_PARAM)
        manual_on = km_flag(self.env, MANUAL_KM_PARAM)
        for rec in self:
            # KM at a college is only asked while the setting is ON; other
            # stops (e.g. "Other stop") always carry their KM.
            rec.km_entry_on = checkout_on or rec.line_type != 'visit'
            rec.manual_km_on = manual_on

    @api.onchange('trip_id')
    def _onchange_trip_id(self):
        self.last_meter = self.trip_id.end_meter

    @api.onchange('visit_plan_id')
    def _onchange_visit_plan_id(self):
        if self.visit_plan_id:
            self.institution_id = self.visit_plan_id.institution_id
            self.location_name = self.visit_plan_id.institution_id.name

    @api.onchange('institution_id')
    def _onchange_institution_id(self):
        if self.institution_id and not self.location_name:
            self.location_name = self.institution_id.name

    @api.model
    def default_get(self, fields_list):
        res = super().default_get(fields_list)
        trip = self.env['otm.b2b.day.trip'].browse(res.get('trip_id') or self.env.context.get('default_trip_id'))
        if trip:
            res['last_meter'] = trip.end_meter
        return res

    def action_add(self):
        self.ensure_one()
        trip = self.trip_id
        if trip.state != 'in_progress':
            raise UserError(_('This trip is not in progress.'))
        if not (self.location_name or self.institution_id):
            raise UserError(_('Enter the location or choose an institution.'))
        if self.line_type == 'visit' and self.visit_plan_id:
            # College check-out: recorded even when KM entry is switched off
            # (the stop/KM line is added only when the setting is ON).
            if trip.line_ids.filtered(lambda l: l.visit_plan_id == self.visit_plan_id and l.line_type == 'visit'):
                raise UserError(_('%s is already recorded on this trip.') % self.visit_plan_id.institution_id.name)
            if not km_flag(self.env, CHECKOUT_KM_PARAM):
                trip._college_checkout(self.visit_plan_id, source='backend')
                return {'type': 'ir.actions.act_window_close'}
        err = trip._leg_error(self.entry_mode, self.meter_reading, self.manual_km)
        if err:
            raise UserError(err)
        if self.entry_mode == 'km' and self.manual_km <= 0:
            raise UserError(_('Enter the km travelled.'))
        if self.line_type == 'visit' and self.visit_plan_id:
            res = trip._college_checkout(
                self.visit_plan_id, source='backend', entry_mode=self.entry_mode,
                meter_reading=self.meter_reading, manual_km=self.manual_km)
            if res.get('km_error'):
                raise UserError(res['km_error'])
            return {'type': 'ir.actions.act_window_close'}
        trip._add_line({
            'line_type': self.line_type,
            'institution_id': self.institution_id.id,
            'visit_plan_id': self.visit_plan_id.id,
            'location_name': self.location_name,
            'entry_mode': self.entry_mode,
            'meter_reading': self.meter_reading,
            'manual_km': self.manual_km,
        })
        return {'type': 'ir.actions.act_window_close'}


class OtmB2bDayTripFinishWizard(models.TransientModel):
    """Reached home: final meter reading (or km), completes the day."""
    _name = 'otm.b2b.day.trip.finish.wizard'
    _description = 'Return Home & Complete Day'

    trip_id = fields.Many2one('otm.b2b.day.trip', required=True, readonly=True)
    last_meter = fields.Float(string='Last Meter Reading', digits=(12, 1), readonly=True)
    entry_mode = fields.Selection([('meter', 'Meter Reading'), ('km', 'Enter KM')],
                                  string='Entry', default='meter', required=True)
    meter_reading = fields.Float(string='Meter Reading at Home', digits=(12, 1))
    manual_km = fields.Float(string='KM Travelled (last leg)', digits=(12, 1))

    @api.model
    def default_get(self, fields_list):
        res = super().default_get(fields_list)
        trip = self.env['otm.b2b.day.trip'].browse(res.get('trip_id') or self.env.context.get('default_trip_id'))
        if trip:
            res['last_meter'] = trip.end_meter
        return res

    def action_finish(self):
        self.ensure_one()
        trip = self.trip_id
        if trip.state != 'in_progress':
            raise UserError(_('This trip is not in progress.'))
        err = trip._leg_error(self.entry_mode, self.meter_reading, self.manual_km)
        if err:
            raise UserError(err)
        trip._finish({
            'entry_mode': self.entry_mode,
            'meter_reading': self.meter_reading,
            'manual_km': self.manual_km,
        })
        return {
            'type': 'ir.actions.act_window', 'res_model': 'otm.b2b.day.trip',
            'view_mode': 'form', 'res_id': trip.id,
        }


class OtmB2bTravelSettingsWizard(models.TransientModel):
    """Marketing Head sets the per-km amount and the KM workflow switches
    (small dedicated wizard rather than res.config.settings, see
    ODOO19_RULES.md on settings-view xpaths). All values live in
    ir.config_parameter; a missing parameter means ON."""
    _name = 'otm.b2b.travel.settings.wizard'
    _description = 'Travel Settings'

    rate_per_km = fields.Float(string='Amount per KM', digits=(16, 2))
    enable_checkout_km_entry = fields.Boolean(
        string='KM Entry at College Check-out',
        help='ON: the employee enters the meter reading / KM when checking out of each college.\n'
             'OFF: college check-out needs no KM at all; the employee enters the final KM only at '
             '"Return Home & Submit KM". Check-out is never blocked either way.')
    allow_manual_km = fields.Boolean(
        string='Allow Manual KM Entry',
        help='ON: the employee may type the KM travelled instead of a meter reading.\n'
             'OFF: only meter readings are accepted.')
    enable_offline_km_queue = fields.Boolean(
        string='Enable Offline KM Queue',
        help='ON: in the mobile page, check-outs and KM entries made without internet are kept on the '
             'phone and synced automatically when the connection returns.\n'
             'OFF: entries need an internet connection and nothing is stored on the phone.')

    @api.model
    def default_get(self, fields_list):
        res = super().default_get(fields_list)
        res['rate_per_km'] = float(self.env['ir.config_parameter'].sudo().get_param(KM_RATE_PARAM, '0') or 0)
        res['enable_checkout_km_entry'] = km_flag(self.env, CHECKOUT_KM_PARAM)
        res['allow_manual_km'] = km_flag(self.env, MANUAL_KM_PARAM)
        res['enable_offline_km_queue'] = km_flag(self.env, OFFLINE_KM_PARAM)
        return res

    def action_save(self):
        self.ensure_one()
        if not (self.env.is_admin() or self.env.user.has_group('otm_b2b_marketing.group_otm_b2b_marketing_manager')):
            raise AccessError(_('Only a Marketing Manager or an administrator can change travel settings.'))
        params = self.env['ir.config_parameter'].sudo()
        params.set_param(KM_RATE_PARAM, str(self.rate_per_km))
        params.set_param(CHECKOUT_KM_PARAM, 'True' if self.enable_checkout_km_entry else 'False')
        params.set_param(MANUAL_KM_PARAM, 'True' if self.allow_manual_km else 'False')
        params.set_param(OFFLINE_KM_PARAM, 'True' if self.enable_offline_km_queue else 'False')
        return {'type': 'ir.actions.act_window_close'}
