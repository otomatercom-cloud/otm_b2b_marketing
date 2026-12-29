# -*- coding: utf-8 -*-
import math
import uuid

from markupsafe import Markup, escape

from odoo import api, fields, models, _
from odoo.exceptions import ValidationError

KM_RATE_PARAM = 'otm_b2b_marketing.km_rate'
# Travel feature switches. Missing parameter == ON, so behaviour of existing
# installs does not change until a Manager switches something off.
CHECKOUT_KM_PARAM = 'otm_b2b_marketing.enable_checkout_km_entry'
MANUAL_KM_PARAM = 'otm_b2b_marketing.allow_manual_km'
OFFLINE_KM_PARAM = 'otm_b2b_marketing.enable_offline_km_queue'


def km_flag(env, param):
    return (env['ir.config_parameter'].sudo().get_param(param, 'True') or 'True') \
        not in ('False', 'false', '0')


class OtmB2bDayTrip(models.Model):
    """One day's travel for a Marketing Executive: starts from home with a
    meter reading, stops at each place (meter reading OR km typed in), and
    ends back home. Total km x rate-per-km = travel claim amount; stops of
    type 'Visit' give the day's visit count."""
    _name = 'otm.b2b.day.trip'
    _description = 'B2B Day Trip (KM Tracking)'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _order = 'trip_date desc, id desc'

    name = fields.Char(string='Trip', compute='_compute_name', store=True)
    user_id = fields.Many2one('res.users', string='Marketing Executive', required=True,
                              default=lambda self: self.env.user, tracking=True, index=True)
    trip_date = fields.Date(string='Date', required=True, default=fields.Date.context_today,
                            tracking=True, index=True)
    state = fields.Selection([
        ('in_progress', 'On Trip'),
        ('completed', 'Completed'),
        ('approved', 'Approved'),
    ], string='Status', default='in_progress', required=True, tracking=True)
    start_time = fields.Datetime(string='Started At', default=fields.Datetime.now)
    end_time = fields.Datetime(string='Ended At')
    start_meter = fields.Float(string='Start Meter Reading', digits=(12, 1), required=True)
    end_meter = fields.Float(string='End Meter Reading', digits=(12, 1),
                             compute='_compute_totals', store=True)
    line_ids = fields.One2many('otm.b2b.day.trip.line', 'trip_id', string='Stops', copy=False)
    total_km = fields.Float(string='Total KM', digits=(12, 1), compute='_compute_totals', store=True)
    visit_count = fields.Integer(string='Visits', compute='_compute_totals', store=True)
    route_diagram = fields.Html(string='Route Diagram', compute='_compute_route_diagram', sanitize=False)
    stop_count = fields.Integer(string='Stops', compute='_compute_totals', store=True)
    vehicle_type_id = fields.Many2one('otm.b2b.vehicle.type', string='Vehicle', tracking=True,
                                      help='Bike / Car etc. Its amount per km is copied to the trip when it starts.')
    rate_per_km = fields.Float(
        string='Rate per KM', digits=(16, 2), tracking=True,
        default=lambda self: float(self.env['ir.config_parameter'].sudo().get_param(KM_RATE_PARAM, '0') or 0),
        help='Copied from Travel Settings when the trip starts, so later rate changes '
             'never alter past trips.')
    amount = fields.Monetary(string='Travel Amount', compute='_compute_totals', store=True,
                             currency_field='currency_id')
    notes = fields.Text(string='Notes')
    approved_by_id = fields.Many2one('res.users', string='Approved By', readonly=True, copy=False)
    company_id = fields.Many2one('res.company', string='Company', required=True,
                                 default=lambda self: self.env.company)
    currency_id = fields.Many2one(related='company_id.currency_id', string='Currency')
    access_token = fields.Char(copy=False, readonly=True, default=lambda self: uuid.uuid4().hex)
    portal_url = fields.Char(string='Mobile Link', compute='_compute_portal_url')
    log_ids = fields.One2many('otm.b2b.day.trip.log', 'trip_id', string='Audit / Sync History',
                              readonly=True, copy=False)

    @api.depends('user_id', 'trip_date')
    def _compute_name(self):
        for rec in self:
            rec.name = '%s - %s' % (rec.user_id.name or '', rec.trip_date or '')

    def _compute_portal_url(self):
        base_url = self.env['ir.config_parameter'].sudo().get_param('web.base.url')
        for rec in self:
            rec.portal_url = (
                f"{base_url}/b2b/trip/{rec.id}/{rec.access_token}"
                if isinstance(rec.id, int) and rec.access_token else False)

    @api.depends('start_meter', 'rate_per_km', 'line_ids.km', 'line_ids.meter_after', 'line_ids.line_type',
                 'line_ids.sequence', 'line_ids.visit_plan_id', 'line_ids.institution_id',
                 'log_ids.action', 'log_ids.visit_plan_id')
    def _compute_totals(self):
        for rec in self:
            lines = rec.line_ids.sorted(key=lambda l: (l.sequence, l.id))
            rec.total_km = sum(lines.mapped('km'))
            rec.end_meter = lines[-1].meter_after if lines else rec.start_meter
            # A college counts once whether it has a KM stop, a check-out
            # log (KM entry switched off) or both.
            keys = set()
            for l in lines.filtered(lambda l: l.line_type == 'visit'):
                keys.add(('p', l.visit_plan_id.id) if l.visit_plan_id else
                         ('i', l.institution_id.id) if l.institution_id else ('l', l.id))
            for lg in rec.log_ids.filtered(lambda g: g.action == 'checkout'):
                keys.add(('p', lg.visit_plan_id.id) if lg.visit_plan_id else ('g', lg.id))
            rec.visit_count = len(keys)
            rec.stop_count = len(lines)
            rec.amount = rec.total_km * rec.rate_per_km

    @api.model
    def get_km_dashboard(self, period='month', date_from=False, date_to=False, user_id=False):
        """Data for the OWL KM dashboard. ORM + record rules scope it: an
        executive only ever sees their own trips, managers see everyone."""
        from datetime import timedelta
        today = fields.Date.context_today(self)
        if period == 'today':
            d_from = d_to = today
        elif period == 'week':
            d_from, d_to = today - timedelta(days=today.weekday()), today
        elif period == 'last_month':
            d_to = today.replace(day=1) - timedelta(days=1)
            d_from = d_to.replace(day=1)
        elif period == 'custom' and date_from and date_to:
            d_from, d_to = fields.Date.to_date(date_from), fields.Date.to_date(date_to)
        else:
            period = 'month'
            d_from, d_to = today.replace(day=1), today
        if d_to < d_from:
            d_from, d_to = d_to, d_from
        span = (d_to - d_from).days + 1
        p_to = d_from - timedelta(days=1)
        p_from = p_to - timedelta(days=span - 1)

        def _dom(a, b):
            dom = [('trip_date', '>=', a), ('trip_date', '<=', b)]
            if user_id:
                dom.append(('user_id', '=', int(user_id)))
            return dom

        trips = self.search(_dom(d_from, d_to), order='trip_date desc, id desc')
        prev = self.search(_dom(p_from, p_to))

        def _tot(recs):
            return {'km': sum(recs.mapped('total_km')), 'amount': sum(recs.mapped('amount')),
                    'trips': len(recs), 'visits': sum(recs.mapped('visit_count'))}
        cur, old = _tot(trips), _tot(prev)

        def _delta(a, b):
            return round((a - b) * 100.0 / b, 1) if b else None
        by_user = {}
        for t in trips:
            r = by_user.setdefault(t.user_id.id, {
                'id': t.user_id.id, 'name': t.user_id.name, 'km': 0.0, 'amount': 0.0,
                'trips': 0, 'visits': 0, 'days': set()})
            r['km'] += t.total_km
            r['amount'] += t.amount
            r['trips'] += 1
            r['visits'] += t.visit_count
            r['days'].add(t.trip_date)
        execs = sorted(by_user.values(), key=lambda r: -r['km'])
        for r in execs:
            r['days'] = len(r['days'])
            r['km'] = round(r['km'], 1)
            r['amount'] = round(r['amount'], 2)
            r['avg_km_day'] = round(r['km'] / r['days'], 1) if r['days'] else 0
        # daily (or monthly when the range is long) series
        series = {}
        if span <= 62:
            d = d_from
            while d <= d_to:
                series[d.strftime('%d %b')] = 0.0
                d += timedelta(days=1)
            for t in trips:
                series[t.trip_date.strftime('%d %b')] = series.get(t.trip_date.strftime('%d %b'), 0.0) + t.total_km
        else:
            for t in reversed(list(trips)):
                k = t.trip_date.strftime('%b %Y')
                series[k] = series.get(k, 0.0) + t.total_km
        vehicles = {}
        for t in trips:
            k = t.vehicle_type_id.name or 'Not set'
            v = vehicles.setdefault(k, {'name': k, 'km': 0.0, 'amount': 0.0, 'trips': 0})
            v['km'] += t.total_km
            v['amount'] += t.amount
            v['trips'] += 1
        wallet_due = 0.0
        try:
            rows = self.env['otm.b2b.km.wallet.txn']._read_group(
                [], [], ['signed_amount:sum'])
            wallet_due = rows[0][0] or 0.0
        except Exception:
            wallet_due = 0.0
        cur_ = self.env.company.currency_id
        return {
            'period': period, 'date_from': fields.Date.to_string(d_from),
            'date_to': fields.Date.to_string(d_to), 'user_id': int(user_id) if user_id else False,
            'currency': cur_.symbol or '', 'is_manager': self.env.user.has_group(
                'otm_b2b_marketing.group_otm_b2b_marketing_manager'),
            'kpi': {
                'km': round(cur['km'], 1), 'amount': round(cur['amount'], 2), 'trips': cur['trips'],
                'visits': cur['visits'], 'executives': len(execs),
                'avg_km_trip': round(cur['km'] / cur['trips'], 1) if cur['trips'] else 0,
                'km_delta': _delta(cur['km'], old['km']), 'amount_delta': _delta(cur['amount'], old['amount']),
                'trips_delta': _delta(cur['trips'], old['trips']), 'visits_delta': _delta(cur['visits'], old['visits']),
                'ongoing': len(trips.filtered(lambda t: t.state == 'in_progress')),
                'to_approve': len(trips.filtered(lambda t: t.state == 'completed')),
                'wallet_due': round(wallet_due, 2),
            },
            'executives': execs,
            'series': [{'label': k, 'km': round(v, 1)} for k, v in series.items()],
            'vehicles': [dict(v, km=round(v['km'], 1), amount=round(v['amount'], 2)) for v in vehicles.values()],
            'recent': [{
                'id': t.id, 'date': fields.Date.to_string(t.trip_date), 'user': t.user_id.name,
                'vehicle': t.vehicle_type_id.name or '', 'km': t.total_km, 'visits': t.visit_count,
                'amount': t.amount, 'state': t.state} for t in trips[:12]],
        }

    @api.depends('line_ids.km', 'line_ids.sequence', 'line_ids.line_type', 'line_ids.institution_id',
                 'line_ids.location_name', 'line_ids.time', 'state', 'total_km', 'amount', 'rate_per_km',
                 'vehicle_type_id', 'start_time', 'end_time')
    def _compute_route_diagram(self):
        """Colourful day-route diagram: Home -> stops -> Home with KM on every leg."""
        palette = ['#6366f1', '#0ea5e9', '#10b981', '#f59e0b', '#ec4899', '#8b5cf6', '#14b8a6', '#f97316']

        def _t(dt):
            return fields.Datetime.context_timestamp(self, dt).strftime('%I:%M %p') if dt else ''

        def _dur(a, b):
            if not a or not b or b < a:
                return '-'
            m = int((b - a).total_seconds() // 60)
            return '%dh %02dm' % (m // 60, m % 60)

        def tile(label, value, color):
            return ('<div style="flex:1 1 150px;min-width:140px;background:#fff;border-radius:12px;padding:10px 14px;'
                    'border-left:5px solid %s;box-shadow:0 1px 4px rgba(0,0,0,.08)">'
                    '<div style="font-size:11px;letter-spacing:.06em;text-transform:uppercase;color:#6b7280">%s</div>'
                    '<div style="font-size:22px;font-weight:800;color:#111827;line-height:1.25">%s</div></div>'
                    % (color, escape(label), escape(value)))

        def link(km, color, dashed=False):
            label = ('%.1f km' % km) if km is not None else '...'
            line = ('border-top:4px dashed %s' if dashed else
                    'height:5px;border-radius:4px;background:linear-gradient(90deg,%s,#94a3b8)') % color
            return ('<div style="display:flex;flex-direction:column;align-items:center;justify-content:center;'
                    'min-width:110px;padding:0 4px;margin-top:-34px">'
                    '<span style="background:%s;color:#fff;font-weight:700;font-size:12px;padding:2px 10px;'
                    'border-radius:20px;margin-bottom:6px;white-space:nowrap">%s</span>'
                    '<div style="position:relative;width:100%%;%s">'
                    '<span style="position:absolute;right:-4px;top:-8px;color:#64748b;font-size:16px;line-height:1">&#9654;</span>'
                    '</div></div>' % (color, label, line))

        def circle(bg, icon, size=58):
            return ('<div style="width:%dpx;height:%dpx;border-radius:50%%;background:%s;color:#fff;display:flex;'
                    'align-items:center;justify-content:center;font-size:26px;box-shadow:0 4px 10px rgba(0,0,0,.25);'
                    'border:3px solid #fff">%s</div>' % (size, size, bg, icon))

        def home_node(kind, time_txt):
            if kind == 'start':
                bg, icon, cap = 'linear-gradient(135deg,#22c55e,#15803d)', '&#127968;', _('START')
            else:
                bg, icon, cap = 'linear-gradient(135deg,#f43f5e,#be123c)', '&#127937;', _('END')
            return ('<div style="display:flex;flex-direction:column;align-items:center;min-width:90px">%s'
                    '<div style="margin-top:6px;font-weight:800;font-size:12px;letter-spacing:.08em;color:#111827">%s</div>'
                    '<div style="font-size:12px;color:#6b7280">%s</div></div>'
                    % (circle(bg, icon), cap, escape(time_txt)))

        def stop_node(i, name, time_txt, color):
            return ('<div style="display:flex;flex-direction:column;align-items:center;max-width:210px">'
                    '<div style="position:relative;background:#fff;border-radius:14px;padding:16px 14px 10px;'
                    'border-top:6px solid %(c)s;box-shadow:0 4px 12px rgba(0,0,0,.12);min-width:150px;text-align:center">'
                    '<div style="position:absolute;top:-17px;left:50%%;margin-left:-15px;width:30px;height:30px;'
                    'border-radius:50%%;background:%(c)s;color:#fff;font-weight:800;line-height:30px;'
                    'box-shadow:0 2px 6px rgba(0,0,0,.25)">%(i)s</div>'
                    '<div style="font-weight:700;color:#111827;font-size:13px;line-height:1.3">%(n)s</div>'
                    '<div style="margin-top:6px;display:inline-block;background:%(c)s22;color:%(c)s;'
                    'border-radius:10px;padding:1px 10px;font-size:12px;font-weight:700">&#128337; %(t)s</div>'
                    '</div></div>' % {'c': color, 'i': i, 'n': escape(name), 't': escape(time_txt)})

        for rec in self:
            lines = rec.line_ids.sorted(key=lambda l: (l.sequence, l.id))
            last_time = lines[-1:].time if lines else False
            end_dt = rec.end_time or last_time
            veh = rec.vehicle_type_id.name or '-'
            amt = '%s%.2f' % (rec.currency_id.symbol or '', rec.amount)
            parts = ['<div style="background:linear-gradient(135deg,#f8fafc,#eef2ff);border-radius:16px;padding:18px">']
            parts.append('<div style="display:flex;flex-wrap:wrap;gap:12px;margin-bottom:22px">')
            parts.append(tile(_('Total distance'), '%.1f km' % rec.total_km, '#6366f1'))
            parts.append(tile(_('Visits'), str(rec.visit_count), '#10b981'))
            parts.append(tile(_('Vehicle'), veh, '#0ea5e9'))
            parts.append(tile(_('Travel amount'), amt, '#f59e0b'))
            parts.append(tile(_('Day duration'), _dur(rec.start_time, end_dt), '#ec4899'))
            parts.append('</div>')
            parts.append('<div style="display:flex;flex-wrap:wrap;align-items:center;row-gap:34px;padding:26px 4px 10px">')
            parts.append(home_node('start', _t(rec.start_time)))
            n = 0
            ended = False
            for l in lines:
                col = palette[n % len(palette)]
                parts.append(link(l.km, col))
                if l.line_type == 'home':
                    parts.append(home_node('end', _t(l.time)))
                    ended = True
                else:
                    n += 1
                    parts.append(stop_node(n, l.institution_id.name or l.location_name or _('Stop'), _t(l.time), col))
            if not ended:
                parts.append(link(None, '#94a3b8', dashed=True))
                parts.append('<div style="display:flex;flex-direction:column;align-items:center;min-width:90px">%s'
                             '<div style="margin-top:6px;font-weight:700;font-size:12px;color:#6b7280">%s</div></div>'
                             % (circle('linear-gradient(135deg,#94a3b8,#64748b)', '&#8987;'), escape(_('On the way'))))
            parts.append('</div>')
            parts.append('<div style="margin-top:14px;text-align:right"><span style="display:inline-block;'
                         'background:linear-gradient(135deg,#4f46e5,#7c3aed);color:#fff;border-radius:12px;'
                         'padding:10px 22px"><span style="font-size:11px;letter-spacing:.1em">TOTAL TODAY</span>'
                         '<span style="font-size:26px;font-weight:800;margin-left:12px">%.1f km</span></span></div>'
                         % rec.total_km)
            parts.append('</div>')
            rec.route_diagram = Markup(''.join(parts))

    @api.model
    def _auto_close_stale(self, user=None):
        """A trip left 'On Trip' from an earlier date must never swallow
        today's visits. Close it (keeping the KM recorded so far) so a
        Manager can verify/approve it; empty ones are simply removed."""
        today = fields.Date.context_today(self)
        dom = [('state', '=', 'in_progress'), ('trip_date', '<', today)]
        if user:
            dom.append(('user_id', '=', user.id))
        for trip in self.sudo().search(dom):
            if not trip.line_ids and not trip.log_ids:
                trip.unlink()
                continue
            last = trip.line_ids.sorted(key=lambda l: (l.sequence, l.id))[-1:]
            trip.write({'state': 'completed',
                        'end_time': (last.time if last else False) or trip.create_date or fields.Datetime.now()})
            trip.message_post(body=_('Auto-closed: the day was not concluded in the app. '
                                     'KM recorded so far is kept - please verify before approving.'))

    @api.model
    def _cron_auto_close_stale(self):
        self._auto_close_stale()

    @api.constrains('user_id', 'state')
    def _check_single_open_trip(self):
        for rec in self.filtered(lambda r: r.state == 'in_progress'):
            other = self.search_count([
                ('id', '!=', rec.id), ('user_id', '=', rec.user_id.id), ('state', '=', 'in_progress')])
            if other:
                raise ValidationError(_(
                    '%s already has a trip in progress. Complete it before starting a new one.',
                    rec.user_id.name))

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            vt = self.env['otm.b2b.vehicle.type'].browse(vals.get('vehicle_type_id') or 0)
            if vt and vt.rate_per_km:
                vals['rate_per_km'] = vt.rate_per_km
        return super().create(vals_list)

    def write(self, vals):
        if vals.get('vehicle_type_id') and 'rate_per_km' not in vals:
            vt = self.env['otm.b2b.vehicle.type'].browse(vals['vehicle_type_id'])
            if vt.rate_per_km:
                vals = dict(vals, rate_per_km=vt.rate_per_km)
        if vals.get('state') == 'approved' and not self.env.user.has_group(
                'otm_b2b_marketing.group_otm_b2b_marketing_manager'):
            raise ValidationError(_('Only a Marketing Manager can approve trips.'))
        return super().write(vals)

    def action_approve(self):
        for rec in self:
            if rec.state != 'completed':
                raise ValidationError(_('Only completed trips can be approved.'))
        self.write({'state': 'approved', 'approved_by_id': self.env.uid})

    def action_reopen(self):
        self.write({'state': 'in_progress', 'end_time': False, 'approved_by_id': False})

    def action_open_add_stop(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window', 'name': _('Add Stop'),
            'res_model': 'otm.b2b.day.trip.stop.wizard', 'view_mode': 'form', 'target': 'new',
            'context': {'default_trip_id': self.id},
        }

    def action_open_finish(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window', 'name': _('Return Home & Complete Day'),
            'res_model': 'otm.b2b.day.trip.finish.wizard', 'view_mode': 'form', 'target': 'new',
            'context': {'default_trip_id': self.id},
        }

    # ---- settings -------------------------------------------------
    def _km_flag(self, param):
        return km_flag(self.env, param)

    def _leg_error(self, mode, meter=None, manual=None):
        """Server-side validation of one meter/km entry. Returns an error
        message or None. The stored km is always recomputed from these raw
        inputs (never trusted from the client)."""
        self.ensure_one()
        last = self.end_meter or self.start_meter
        if mode == 'meter':
            if not self.start_meter:
                return _('This day has no start meter reading, so please enter the KM travelled instead.')
            if meter is None or not math.isfinite(meter):
                return _('Enter the meter reading.')
            if meter < last:
                return _('Meter reading cannot be less than the last reading (%.1f).') % last
            return None
        if not self._km_flag(MANUAL_KM_PARAM):
            return _('Manual KM entry is switched off. Please enter the meter reading.')
        if manual is None or not math.isfinite(manual) or manual < 0:
            return _('Enter the kilometres travelled (cannot be negative).')
        return None

    def _add_line(self, vals):
        """Append a stop after the current last one. Idempotent: the same
        client_uuid, or a second KM stop for the same visit plan, returns the
        existing stop instead of creating a duplicate."""
        self.ensure_one()
        Line = self.env['otm.b2b.day.trip.line']
        if vals.get('client_uuid'):
            existing = Line.sudo().search(
                [('trip_id', '=', self.id), ('client_uuid', '=', vals['client_uuid'])], limit=1)
            if existing:
                return existing
        if vals.get('visit_plan_id') and vals.get('line_type', 'visit') == 'visit':
            existing = self.line_ids.filtered(
                lambda l: l.visit_plan_id.id == vals['visit_plan_id'] and l.line_type == 'visit')[:1]
            if existing:
                return existing
        last = self.line_ids.sorted(key=lambda l: (l.sequence, l.id))[-1:]
        vals = dict(vals, trip_id=self.id, sequence=(last.sequence + 10) if last else 10)
        vals.setdefault('submitted_by_id', self.env.uid)
        return Line.create(vals)

    def _finish(self, vals):
        self.ensure_one()
        if vals.get('client_uuid'):
            existing = self.env['otm.b2b.day.trip.line'].sudo().search(
                [('trip_id', '=', self.id), ('client_uuid', '=', vals['client_uuid'])], limit=1)
            if existing:
                return
        vals = dict(vals, line_type='home', location_name=vals.get('location_name') or _('Home'))
        self._add_line(vals)
        self.write({'state': 'completed', 'end_time': fields.Datetime.now()})
        self.message_post(body=_('Day completed: %(km).1f km, %(visits)s visits, amount %(amt).2f',
                                 km=self.total_km, visits=self.visit_count, amt=self.amount))

    def _log(self, action, **vals):
        self.ensure_one()
        vals.setdefault('submitted_by_id', self.env.uid)
        return self.env['otm.b2b.day.trip.log'].sudo().create(dict(vals, trip_id=self.id, action=action))

    def _college_checkout(self, plan, client_uuid=None, event_time=None, latitude=None, longitude=None,
                          accuracy=None, source='backend', is_offline=False, entry_mode=None,
                          meter_reading=None, manual_km=None, submitter=None):
        """Activity A (college check-out) + optional B (travel KM).

        The check-out is ALWAYS recorded first and never depends on KM: a
        missing, disabled or invalid KM entry only produces `km_error`.
        Safe to call repeatedly - nothing is duplicated."""
        self.ensure_one()
        Log = self.env['otm.b2b.day.trip.log'].sudo()
        result = {'status': 'saved', 'km_saved': False, 'km_error': None}
        submitter = submitter or self.env.user
        if client_uuid and Log.search_count([('trip_id', '=', self.id), ('client_uuid', '=', client_uuid),
                                              ('action', 'in', ('checkout', 'duplicate'))]):
            result['status'] = 'duplicate'
            return result
        when = event_time or fields.Datetime.now()
        common = dict(source=source, is_offline=is_offline, submitted_by_id=submitter.id,
                      latitude=latitude, longitude=longitude, accuracy=accuracy, event_time=when)

        visit = plan.visit_record_id.sudo()
        if visit and not visit.checkout_time:
            visit.action_check_out(latitude=latitude, longitude=longitude, when=when)
        already = Log.search([('trip_id', '=', self.id), ('action', '=', 'checkout'),
                              ('visit_plan_id', '=', plan.id)], limit=1)
        if not already:
            self._log('checkout', client_uuid=client_uuid, visit_plan_id=plan.id,
                      institution_id=plan.institution_id.id, visit_record_id=visit.id or False,
                      meter_reading=meter_reading or 0.0, manual_km=manual_km or 0.0, **common)
        elif client_uuid:
            self._log('duplicate', client_uuid=client_uuid, visit_plan_id=plan.id,
                      institution_id=plan.institution_id.id,
                      note=_('Repeat check-out ignored (already recorded).'), **common)

        has_km = (entry_mode == 'meter' and meter_reading is not None) or \
                 (entry_mode == 'km' and manual_km is not None)
        if self._km_flag(CHECKOUT_KM_PARAM) and has_km:
            if self.state != 'in_progress':
                result['km_error'] = _('The trip is already completed - KM not added.')
            elif self.line_ids.filtered(lambda l: l.visit_plan_id == plan and l.line_type == 'visit'):
                result['km_saved'] = True  # KM for this college already recorded: no duplicate
            else:
                err = self._leg_error(entry_mode, meter_reading, manual_km)
                if err:
                    result['km_error'] = err
                    self._log('rejected', client_uuid=client_uuid and client_uuid + '-km', visit_plan_id=plan.id,
                              institution_id=plan.institution_id.id, note=err,
                              meter_reading=meter_reading or 0.0, manual_km=manual_km or 0.0, **common)
                else:
                    self._add_line({
                        'line_type': 'visit', 'visit_plan_id': plan.id,
                        'institution_id': plan.institution_id.id,
                        'location_name': plan.institution_id.name,
                        'entry_mode': entry_mode, 'meter_reading': meter_reading or 0.0,
                        'manual_km': manual_km or 0.0, 'time': when, 'source': source,
                        'is_offline': is_offline, 'submitted_by_id': submitter.id,
                        'latitude': latitude, 'longitude': longitude, 'accuracy': accuracy,
                        'client_uuid': client_uuid,
                    })
                    result['km_saved'] = True
        return result


class OtmB2bDayTripLog(models.Model):
    """Immutable audit trail of check-outs, repeats and rejected entries
    (including those that arrived late from an offline queue)."""
    _name = 'otm.b2b.day.trip.log'
    _description = 'B2B Day Trip Audit Log'
    _order = 'id desc'

    trip_id = fields.Many2one('otm.b2b.day.trip', required=True, ondelete='cascade', index=True)
    action = fields.Selection([
        ('checkout', 'College Check-out'),
        ('duplicate', 'Duplicate Ignored'),
        ('rejected', 'Rejected'),
    ], required=True)
    client_uuid = fields.Char(string='Client UUID', index=True)
    event_time = fields.Datetime(string='Event Time (original)')
    received_at = fields.Datetime(string='Received At', default=fields.Datetime.now, readonly=True)
    source = fields.Selection([
        ('backend', 'Odoo Backend'), ('portal', 'Mobile Portal'), ('mobile_app', 'Mobile App')],
        default='backend')
    is_offline = fields.Boolean(string='Synced from Offline Queue')
    submitted_by_id = fields.Many2one('res.users', string='Submitted By')
    institution_id = fields.Many2one('otm.b2b.institution', string='Institution')
    visit_plan_id = fields.Many2one('otm.b2b.visit.plan', string='Visit Plan')
    visit_record_id = fields.Many2one('otm.b2b.visit.record', string='Visit Record')
    latitude = fields.Float(digits=(10, 6))
    longitude = fields.Float(digits=(10, 6))
    accuracy = fields.Float(string='GPS Accuracy (m)', digits=(10, 1))
    meter_reading = fields.Float(digits=(12, 1))
    manual_km = fields.Float(digits=(12, 1))
    note = fields.Char()

    _sql_constraints = [
        ('trip_uuid_uniq', 'unique(trip_id, client_uuid)',
         'This submission was already received.'),
    ]


class OtmB2bDayTripLine(models.Model):
    _name = 'otm.b2b.day.trip.line'
    _description = 'B2B Day Trip Stop'
    _order = 'trip_id, sequence, id'

    trip_id = fields.Many2one('otm.b2b.day.trip', string='Trip', required=True, ondelete='cascade', index=True)
    sequence = fields.Integer(string='Seq', default=10)
    line_type = fields.Selection([
        ('visit', 'Institution Visit'),
        ('other', 'Other Stop'),
        ('home', 'Home (End)'),
    ], string='Type', default='visit', required=True)
    institution_id = fields.Many2one('otm.b2b.institution', string='Institution')
    visit_plan_id = fields.Many2one('otm.b2b.visit.plan', string='Visit Plan')
    location_name = fields.Char(string='Location')
    time = fields.Datetime(string='Reached At', default=fields.Datetime.now)
    entry_mode = fields.Selection([
        ('meter', 'Meter Reading'),
        ('km', 'Enter KM'),
    ], string='Entry', default='meter', required=True)
    meter_reading = fields.Float(string='Meter Reading', digits=(12, 1))
    manual_km = fields.Float(string='KM Entered', digits=(12, 1))
    km = fields.Float(string='KM (from previous)', digits=(12, 1), compute='_compute_km', store=True)
    meter_after = fields.Float(string='Meter After', digits=(12, 1), compute='_compute_km', store=True)
    user_id = fields.Many2one(related='trip_id.user_id', store=True, string='Executive')
    trip_date = fields.Date(related='trip_id.trip_date', store=True)
    # ---- audit (who / when / from where) ----
    client_uuid = fields.Char(string='Client UUID', index=True, copy=False, readonly=True,
                              help='Generated on the phone; the same submission can never create two stops.')
    source = fields.Selection([
        ('backend', 'Odoo Backend'), ('portal', 'Mobile Portal'), ('mobile_app', 'Mobile App')],
        string='Source', default='backend')
    is_offline = fields.Boolean(string='Synced from Offline Queue')
    submitted_by_id = fields.Many2one('res.users', string='Submitted By', readonly=True)
    latitude = fields.Float(digits=(10, 6))
    longitude = fields.Float(digits=(10, 6))
    accuracy = fields.Float(string='GPS Accuracy (m)', digits=(10, 1))
    received_at = fields.Datetime(string='Received At', default=fields.Datetime.now, readonly=True,
                                  help='When the server got it. "Reached At" keeps the original event time.')

    _sql_constraints = [
        ('trip_uuid_uniq', 'unique(trip_id, client_uuid)', 'This entry was already submitted.'),
    ]

    @api.depends('entry_mode', 'meter_reading', 'manual_km', 'sequence',
                 'trip_id.start_meter', 'trip_id.line_ids.entry_mode', 'trip_id.line_ids.meter_reading',
                 'trip_id.line_ids.manual_km', 'trip_id.line_ids.sequence')
    def _compute_km(self):
        cache = {}
        for line in self:
            trip = line.trip_id
            if not trip:
                line.km = line.meter_after = 0.0
                continue
            if trip not in cache:
                running, result = trip.start_meter, {}
                for l in trip.line_ids.sorted(key=lambda r: r.sequence):
                    if l.entry_mode == 'meter':
                        km = l.meter_reading - running
                        running = l.meter_reading
                    else:
                        km = l.manual_km
                        running += km
                    result[l.id] = (km, running)
                cache[trip] = result
            line.km, line.meter_after = cache[trip].get(line.id, (0.0, 0.0))

    @api.constrains('km', 'entry_mode')
    def _check_km(self):
        for line in self:
            if line.entry_mode == 'km' and line.manual_km < 0:
                raise ValidationError(_('KM cannot be negative.'))
            if line.km < 0:
                raise ValidationError(_(
                    'Stop "%(loc)s": the meter reading is lower than the previous reading '
                    '(%(prev).1f). Please check the reading.',
                    loc=line.location_name or line.institution_id.name or '',
                    prev=line.meter_after - line.km))

    def _check_trip_open(self):
        if self.env.su or self.env.user.has_group('otm_b2b_marketing.group_otm_b2b_marketing_manager'):
            return
        if self.mapped('trip_id').filtered(lambda t: t.state != 'in_progress'):
            raise ValidationError(_('Stops can only be changed while the trip is in progress.'))

    def write(self, vals):
        self._check_trip_open()
        return super().write(vals)

    def unlink(self):
        self._check_trip_open()
        return super().unlink()

    @api.onchange('institution_id')
    def _onchange_institution_id(self):
        if self.institution_id and not self.location_name:
            self.location_name = self.institution_id.name

    @api.onchange('visit_plan_id')
    def _onchange_visit_plan_id(self):
        if self.visit_plan_id:
            self.institution_id = self.visit_plan_id.institution_id
            self.location_name = self.visit_plan_id.institution_id.name

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if not vals.get('location_name') and vals.get('institution_id'):
                vals['location_name'] = self.env['otm.b2b.institution'].browse(vals['institution_id']).name
            if vals.get('visit_plan_id') and not vals.get('institution_id'):
                plan = self.env['otm.b2b.visit.plan'].browse(vals['visit_plan_id'])
                vals['institution_id'] = plan.institution_id.id
        return super().create(vals_list)
