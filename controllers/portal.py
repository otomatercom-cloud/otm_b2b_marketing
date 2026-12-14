# -*- coding: utf-8 -*-
import io
import json
import math
import re
from datetime import datetime, timedelta, timezone
from itertools import zip_longest

from psycopg2 import IntegrityError

from odoo import http, fields
from odoo.exceptions import ValidationError
from odoo.http import request

from ..models.otm_b2b_day_trip import CHECKOUT_KM_PARAM, MANUAL_KM_PARAM, OFFLINE_KM_PARAM, km_flag


class OtmB2bPortalController(http.Controller):
    """Public, token-protected pages so a Marketing Executive can complete
    a visit from their phone without a backend login. This is a backup to
    the in-app 'Complete Visit' wizard, not a replacement for it - no
    'portal'/'website' module dependency, just a plain http.Controller
    route guarded by the record's own access_token."""

    def _get_visit(self, visit_id, token):
        visit = request.env['otm.b2b.visit.record'].sudo().browse(visit_id)
        if not visit.exists() or not token or visit.access_token != token:
            return None
        return visit

    def _get_dashboard_url(self):
        """Direct link to the B2B Marketing dashboard itself, not just
        the generic Odoo apps home screen - built from the action's
        actual database id via its xmlid, so it stays correct no matter
        which database this is deployed to (never hardcode the numeric
        action id, that's assigned per-database and isn't portable)."""
        action = request.env.ref('otm_b2b_marketing.action_otm_b2b_dashboard', raise_if_not_found=False)
        action = action.sudo() if action else action
        return f'/odoo/action-{action.id}' if action else '/odoo'

    def _find_or_create_contact(self, institution, name, mobile):
        """Dedupe against the institution's existing contact directory
        (contact_ids on otm.b2b.institution) before creating a new one - by
        mobile number first (most reliable), falling back to a
        case-insensitive name match, so re-checking the same person's name
        on a second visit (instead of ticking the checkbox for them)
        doesn't pile up duplicate contact records. Returns a recordset of
        one otm.b2b.institution.contact, existing or newly created."""
        Contact = request.env['otm.b2b.institution.contact'].sudo()
        name = (name or '').strip()
        mobile = (mobile or '').strip()
        if not name:
            return Contact.browse()
        existing = institution.contact_ids
        match = Contact.browse()
        if mobile:
            match = existing.filtered(lambda c: c.mobile and c.mobile.strip() == mobile)
        if not match:
            match = existing.filtered(lambda c: c.name.strip().lower() == name.lower())
        if match:
            return match[:1]
        return Contact.create({
            'institution_id': institution.id,
            'name': name,
            'mobile': mobile,
        })

    def _parse_contact_ids(self, institution):
        """Combines (a) existing institution contacts ticked via checkbox
        and (b) newly typed name/mobile pairs (repeatable rows added by the
        page's own JS) into one list of otm.b2b.institution.contact ids to
        write onto the visit. New contacts are saved onto the institution's
        contact directory as they're created, so they show up as pickable
        options on this same institution's next visit too."""
        selected_ids = [int(i) for i in request.httprequest.form.getlist('contact_ids') if i]
        new_names = request.httprequest.form.getlist('new_contact_name')
        new_mobiles = request.httprequest.form.getlist('new_contact_mobile')
        contact_ids = set(selected_ids)
        for name, mobile in zip_longest(new_names, new_mobiles, fillvalue=''):
            contact = self._find_or_create_contact(institution, name, mobile)
            if contact:
                contact_ids.add(contact.id)
        return list(contact_ids)

    @http.route('/b2b/visit/<int:visit_id>/<string:token>', type='http', auth='public', methods=['GET'])
    def visit_complete_form(self, visit_id, token, **kwargs):
        visit = self._get_visit(visit_id, token)
        if not visit:
            return request.not_found()
        activity_types = request.env['otm.b2b.activity.type'].sudo().search([])
        # Existing contacts already on file for this institution (from this
        # or any earlier visit) - shown as a pick list so a repeat visit
        # doesn't require retyping someone who's already been logged.
        existing_contacts = visit.institution_id.sudo().contact_ids.sorted('name')
        # Once a visit is completed the link is locked: re-opening it (or
        # re-POSTing to it) always shows the read-only confirmation screen,
        # never the editable form again, so a submitted update can't be
        # silently overwritten by re-visiting an old link.
        values = {
            'visit': visit,
            'activity_types': activity_types,
            'existing_contacts': existing_contacts,
            'submitted': visit.state == 'completed',
            'dashboard_url': self._get_dashboard_url(),
        }
        return request.render('otm_b2b_marketing.portal_visit_complete_form', values)

    @http.route('/b2b/visit/<int:visit_id>/<string:token>/submit', type='http', auth='public', methods=['POST'])
    def visit_complete_submit(self, visit_id, token, **post):
        visit = self._get_visit(visit_id, token)
        if not visit:
            return request.not_found()

        if visit.state == 'cancelled':
            return request.not_found()
        if visit.state != 'completed':
            now = fields.Datetime.now()
            contact_ids = self._parse_contact_ids(visit.institution_id.sudo())
            vals = {
                'contact_ids': [(6, 0, contact_ids)],
                'remarks': post.get('remarks') or '',
                'next_action': post.get('next_action') or '',
                'state': 'completed',
                'checkout_time': visit.checkout_time or now,
            }
            if not visit.checkin_time:
                vals['checkin_time'] = now
            activity_type_id = post.get('marketing_activity_type_id')
            if activity_type_id and str(activity_type_id).isdigit() and \
                    request.env['otm.b2b.activity.type'].sudo().browse(int(activity_type_id)).exists():
                vals['marketing_activity_type_id'] = int(activity_type_id)
            next_followup_date = post.get('next_followup_date')
            if next_followup_date:
                vals['next_followup_date'] = next_followup_date
            visit.sudo().write(vals)

            if visit.visit_plan_id and visit.visit_plan_id.state != 'completed':
                visit.visit_plan_id.sudo().write({'state': 'completed'})
        # else: already completed - this is a resubmission of a locked
        # link (double-tap, back-button, or a stale bookmark). Skip the
        # write entirely and just show the same locked confirmation, so a
        # second submit can never overwrite a first one.

        activity_types = request.env['otm.b2b.activity.type'].sudo().search([])
        existing_contacts = visit.institution_id.sudo().contact_ids.sorted('name')
        values = {
            'visit': visit,
            'activity_types': activity_types,
            'existing_contacts': existing_contacts,
            'submitted': True,
            'dashboard_url': self._get_dashboard_url(),
        }
        return request.render('otm_b2b_marketing.portal_visit_complete_form', values)

    def _get_seminar(self, seminar_id, token):
        seminar = request.env['otm.b2b.seminar'].sudo().browse(seminar_id)
        if not seminar.exists() or not token or seminar.access_token != token:
            return None
        return seminar

    @http.route('/b2b/seminar/<int:seminar_id>/<string:token>', type='http', auth='public', methods=['GET'])
    def seminar_complete_form(self, seminar_id, token, **kwargs):
        seminar = self._get_seminar(seminar_id, token)
        if not seminar:
            return request.not_found()
        categories = request.env['otm.b2b.seminar.category'].sudo().search([])
        values = {
            'seminar': seminar,
            'categories': categories,
            'submitted': seminar.state == 'completed',
            'dashboard_url': self._get_dashboard_url(),
        }
        return request.render('otm_b2b_marketing.portal_seminar_complete_form', values)

    @http.route('/b2b/seminar/<int:seminar_id>/<string:token>/submit', type='http', auth='public', methods=['POST'])
    def seminar_complete_submit(self, seminar_id, token, **post):
        seminar = self._get_seminar(seminar_id, token)
        if not seminar:
            return request.not_found()

        if seminar.state == 'cancelled':
            return request.not_found()
        if seminar.state != 'completed':
            now = fields.Datetime.now()
            # Checkboxes with the same name submit multiple values - only
            # available via the raw form, not the **post kwargs (which
            # collapses repeats to the last one).
            def _n(v):
                v = str(v or '0').strip()
                return max(int(v), 0) if v.isdigit() else 0
            category_ids = [int(i) for i in request.httprequest.form.getlist('category_ids') if str(i).isdigit()]
            vals = {
                'topic': post.get('topic') or '',
                'category_ids': [(6, 0, category_ids)],
                'speaker': post.get('speaker') or '',
                'student_count': _n(post.get('student_count')),
                'faculty_count': _n(post.get('faculty_count')),
                'interested_students': _n(post.get('interested_students')),
                'feedback': post.get('feedback') or '',
                'outcome': post.get('outcome') or '',
                'state': 'completed',
                'checkout_time': seminar.checkout_time or now,
            }
            if not seminar.checkin_time:
                vals['checkin_time'] = now
            seminar.sudo().write(vals)

            if seminar.seminar_plan_id and seminar.seminar_plan_id.state != 'completed':
                seminar.seminar_plan_id.sudo().write({'state': 'completed'})
        # else: already completed - locked link resubmission, skip the
        # write entirely, same guarantee as the visit portal form.

        categories = request.env['otm.b2b.seminar.category'].sudo().search([])
        values = {
            'seminar': seminar,
            'categories': categories,
            'submitted': True,
            'dashboard_url': self._get_dashboard_url(),
        }
        return request.render('otm_b2b_marketing.portal_seminar_complete_form', values)

    # ------------------------------------------------------------------
    # Seminar student data collection
    # ------------------------------------------------------------------
    def _get_seminar_for_form(self, seminar_id, token):
        seminar = request.env['otm.b2b.seminar'].sudo().browse(seminar_id)
        if not seminar.exists() or not token or seminar.form_token != token:
            return None
        return seminar

    def _render_student_form(self, seminar, **extra):
        values = {
            'seminar': seminar, 'error': False, 'done': False, 'values': {},
            'streams': request.env['otm.b2b.stream'].sudo().search([]),
        }
        values.update(extra)
        return request.render('otm_b2b_marketing.portal_seminar_student_form', values)

    @http.route('/b2b/seminar/<int:seminar_id>/<string:token>/register', type='http',
                auth='public', methods=['GET'])
    def seminar_student_form(self, seminar_id, token, **kwargs):
        seminar = self._get_seminar_for_form(seminar_id, token)
        if not seminar:
            return request.not_found()
        return self._render_student_form(seminar)

    @http.route('/b2b/seminar/<int:seminar_id>/<string:token>/register/submit', type='http',
                auth='public', methods=['POST'])
    def seminar_student_submit(self, seminar_id, token, **post):
        seminar = self._get_seminar_for_form(seminar_id, token)
        if not seminar:
            return request.not_found()
        if not seminar.form_active:
            return self._render_student_form(seminar)
        values = {k: (post.get(k) or '').strip()[:200] for k in
                  ('name', 'mobile', 'email', 'course_interested', 'current_class')}
        if post.get('website_url'):  # honeypot - real students never see this field
            return self._render_student_form(seminar, done=True)
        digits = re.sub(r'\D', '', values['mobile'])
        if len(digits) > 10 and digits.startswith('91'):
            digits = digits[-10:]
        if not values['name']:
            return self._render_student_form(seminar, error='Please enter your name.', values=values)
        if len(digits) != 10:
            return self._render_student_form(
                seminar, error='Please enter a valid 10-digit mobile number.', values=values)
        if seminar.lead_ids.filtered(lambda l: l.mobile == digits):
            return self._render_student_form(seminar, done=True, duplicate=True)
        values['mobile'] = digits
        stream = request.env['otm.b2b.stream'].sudo().browse(int(post.get('stream_id') or 0)).exists()
        values['stream_id'] = stream.id or False
        values.update({
            'institution_id': seminar.institution_id.id,
            'seminar_id': seminar.id,
            'source': 'seminar',
            'entry_mode': 'online_form',
            'company_id': seminar.company_id.id,
        })
        request.env['otm.b2b.lead'].sudo().create(values)
        return self._render_student_form(seminar, done=True)

    @http.route('/b2b/seminar/lead_template.xlsx', type='http', auth='user', methods=['GET'])
    def seminar_lead_template(self, **kwargs):
        import openpyxl
        workbook = openpyxl.Workbook()
        sheet = workbook.active
        sheet.title = 'Students'
        sheet.append(['Name', 'Mobile', 'Email', 'Course Interested', 'Current Class', 'Stream', 'Source Campaign'])
        sheet.append(['Example Student', '9876543210', 'student@example.com', 'CA Foundation', 'Plus Two', 'Commerce', ''])
        for col, width in zip('ABCDEFG', (28, 16, 28, 22, 18, 16, 28)):
            sheet.column_dimensions[col].width = width
        buf = io.BytesIO()
        workbook.save(buf)
        return request.make_response(buf.getvalue(), headers=[
            ('Content-Type', 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'),
            ('Content-Disposition', 'attachment; filename="seminar_students_template.xlsx"'),
        ])

    # ------------------------------------------------------------------
    # Day trip (KM tracking) - mobile page
    # ------------------------------------------------------------------
    def _get_trip(self, trip_id, token):
        trip = request.env['otm.b2b.day.trip'].sudo().browse(trip_id)
        if not trip.exists() or not token or trip.access_token != token:
            return None
        return trip

    def _render_trip(self, trip, **extra):
        plans = request.env['otm.b2b.visit.plan'].sudo().search([
            ('user_id', '=', trip.user_id.id),
            ('visit_date', '=', trip.trip_date),
            ('state', '!=', 'cancelled'),
        ])
        checkout_plans = plans.filtered(
            lambda p: p.visit_record_id and not p.visit_record_id.checkout_time
            and p not in trip.log_ids.filtered(lambda g: g.action == 'checkout').mapped('visit_plan_id'))
        values = {
            'trip': trip, 'plans': plans, 'checkout_plans': checkout_plans, 'error': False, 'values': {},
            'checkout_km_on': km_flag(request.env, CHECKOUT_KM_PARAM),
            'manual_km_on': km_flag(request.env, MANUAL_KM_PARAM),
            'offline_on': km_flag(request.env, OFFLINE_KM_PARAM),
            'notice': False,
        }
        values.update(extra)
        return request.render('otm_b2b_marketing.portal_day_trip_form', values)

    @staticmethod
    def _trip_float(post, key):
        try:
            v = float(str(post.get(key) if post.get(key) is not None else '').replace(',', '').strip())
        except ValueError:
            return None
        return v if math.isfinite(v) else None

    def _trip_leg_vals(self, trip, post):
        """Meter/KM part shared by add-stop and finish. Returns (vals, error).
        Validation lives on the model (_leg_error) so every entry path agrees."""
        mode = 'km' if post.get('entry_mode') == 'km' else 'meter'
        meter = self._trip_float(post, 'meter_reading')
        manual = self._trip_float(post, 'manual_km')
        error = trip._leg_error(mode, meter, manual)
        if error:
            return None, error
        if mode == 'meter':
            return {'entry_mode': 'meter', 'meter_reading': meter}, None
        return {'entry_mode': 'km', 'manual_km': manual}, None

    @staticmethod
    def _parse_event_time(raw, trip):
        """Original event time from the phone (ISO-8601). Clamped so a wrong
        phone clock cannot place an event in the future or before the trip."""
        now = fields.Datetime.now()
        try:
            dt = datetime.fromisoformat(str(raw).replace('Z', '+00:00'))
            if dt.tzinfo:
                dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
        except (ValueError, TypeError):
            return now
        if dt > now + timedelta(minutes=5):
            return now
        if trip.start_time and dt < trip.start_time:
            return trip.start_time
        return dt

    def _own_plan(self, trip, plan_id):
        try:
            plan = request.env['otm.b2b.visit.plan'].sudo().browse(int(plan_id or 0)).exists()
        except (TypeError, ValueError):
            return request.env['otm.b2b.visit.plan']
        # trip-ownership validation: the plan must belong to the trip's executive
        return plan if plan and plan.user_id == trip.user_id else request.env['otm.b2b.visit.plan']

    @http.route('/b2b/trip/<int:trip_id>/<string:token>', type='http', auth='public', methods=['GET'])
    def trip_form(self, trip_id, token, **kwargs):
        trip = self._get_trip(trip_id, token)
        if not trip:
            return request.not_found()
        return self._render_trip(trip)

    @http.route('/b2b/trip/<int:trip_id>/<string:token>/stop', type='http', auth='public', methods=['POST'])
    def trip_add_stop(self, trip_id, token, **post):
        trip = self._get_trip(trip_id, token)
        if not trip:
            return request.not_found()
        if trip.state != 'in_progress':
            return self._render_trip(trip)
        vals, error = self._trip_leg_vals(trip, post)
        plan = self._own_plan(trip, post.get('visit_plan_id'))
        location = (post.get('location_name') or '').strip()[:200]
        if not error and not plan and not location:
            error = 'Choose a planned visit or type the location.'
        if error:
            return self._render_trip(trip, error=error, values=post)
        vals.update({
            'line_type': 'visit' if plan else 'other',
            'visit_plan_id': plan.id or False,
            'institution_id': plan.institution_id.id or False,
            'location_name': location or plan.institution_id.name,
            'source': 'portal', 'submitted_by_id': trip.user_id.id,
        })
        trip._add_line(vals)
        return self._render_trip(trip)

    @http.route('/b2b/trip/<int:trip_id>/<string:token>/finish', type='http', auth='public', methods=['POST'])
    def trip_finish(self, trip_id, token, **post):
        trip = self._get_trip(trip_id, token)
        if not trip:
            return request.not_found()
        if trip.state != 'in_progress':
            return self._render_trip(trip)
        vals, error = self._trip_leg_vals(trip, post)
        if error:
            return self._render_trip(trip, error=error, values=post)
        vals.update({'source': 'portal', 'submitted_by_id': trip.user_id.id})
        trip._finish(vals)
        return self._render_trip(trip)

    @http.route('/b2b/trip/<int:trip_id>/<string:token>/checkout', type='http', auth='public', methods=['POST'])
    def trip_checkout(self, trip_id, token, **post):
        """No-JavaScript fallback for college check-out (the page itself uses /sync)."""
        trip = self._get_trip(trip_id, token)
        if not trip:
            return request.not_found()
        plan = self._own_plan(trip, post.get('visit_plan_id'))
        if not plan:
            return self._render_trip(trip, error='Choose the college you are checking out of.')
        res = trip._college_checkout(
            plan, client_uuid=(post.get('client_uuid') or '')[:64] or None, source='portal',
            submitter=trip.user_id, entry_mode='km' if post.get('entry_mode') == 'km' else 'meter',
            meter_reading=self._trip_float(post, 'meter_reading'), manual_km=self._trip_float(post, 'manual_km'))
        return self._render_trip(trip, notice='Checked out of %s.' % plan.institution_id.name,
                                 error=res.get('km_error') and 'Checked out, but KM not saved: %s' % res['km_error'])

    @http.route('/b2b/trip/<int:trip_id>/<string:token>/sync', type='http', auth='public',
                methods=['POST'], csrf=False)
    def trip_sync(self, trip_id, token, **kw):
        """JSON endpoint used by the page (live and from the offline queue).
        Authorised by the trip's secret token; csrf is off because there is no
        session - the token is the credential. Idempotent on client_uuid."""
        def reply(payload, status=200):
            return request.make_response(json.dumps(payload), headers=[
                ('Content-Type', 'application/json')], status=status)
        trip = self._get_trip(trip_id, token)
        if not trip:
            return reply({'ok': False, 'message': 'Invalid link.'}, 404)
        try:
            data = json.loads(request.httprequest.get_data(as_text=True) or '{}')
            if not isinstance(data, dict):
                raise ValueError
        except ValueError:
            return reply({'ok': False, 'message': 'Bad request.'}, 400)
        action = data.get('action')
        cuuid = str(data.get('client_uuid') or '')
        if action not in ('checkout', 'stop', 'finish') or not re.fullmatch(r'[0-9a-fA-F-]{16,64}', cuuid):
            return reply({'ok': False, 'message': 'Bad request.'}, 400)
        when = self._parse_event_time(data.get('event_time'), trip)
        offline = (fields.Datetime.now() - when) > timedelta(minutes=2)
        gps = {}
        for key in ('latitude', 'longitude', 'accuracy'):
            val = self._trip_float(data, key)
            gps[key] = val
        if gps['latitude'] is not None and not (-90 <= gps['latitude'] <= 90) or \
                gps['longitude'] is not None and not (-180 <= gps['longitude'] <= 180):
            gps = {'latitude': None, 'longitude': None, 'accuracy': None}
        common = dict(source='portal', is_offline=offline,
                      latitude=gps['latitude'], longitude=gps['longitude'], accuracy=gps['accuracy'])
        mode = 'km' if data.get('entry_mode') == 'km' else 'meter'
        meter = self._trip_float(data, 'meter_reading')
        manual = self._trip_float(data, 'manual_km')

        def reject(msg):
            try:
                with request.env.cr.savepoint():
                    trip._log('rejected', client_uuid=cuuid, event_time=when, note=msg[:200],
                              submitted_by_id=trip.user_id.id,
                              meter_reading=meter or 0.0, manual_km=manual or 0.0, **common)
            except Exception:  # noqa - audit must never mask the real answer
                pass
            return reply({'ok': False, 'message': msg})

        try:
            with request.env.cr.savepoint():
                if action == 'checkout':
                    plan = self._own_plan(trip, data.get('visit_plan_id'))
                    if not plan:
                        return reject('That visit does not belong to this trip.')
                    res = trip._college_checkout(
                        plan, client_uuid=cuuid, event_time=when, entry_mode=mode,
                        meter_reading=meter, manual_km=manual, submitter=trip.user_id, **common)
                    msg = 'Checked out of %s - saved on the server.' % plan.institution_id.name
                    if res.get('km_error'):
                        msg += ' KM NOT saved: %s Enter it at Return Home.' % res['km_error']
                    elif not trip._km_flag(CHECKOUT_KM_PARAM):
                        msg += ' (KM is entered when you return home.)'
                    out = {'ok': True, 'status': res['status'], 'message': msg, 'km_error': res.get('km_error')}
                else:
                    if trip.state != 'in_progress':
                        existing = request.env['otm.b2b.day.trip.line'].sudo().search_count(
                            [('trip_id', '=', trip.id), ('client_uuid', '=', cuuid)])
                        if existing:
                            out = {'ok': True, 'status': 'duplicate', 'message': 'Already saved.'}
                        else:
                            return reject('The trip is already completed; this entry was not added.')
                    else:
                        err = trip._leg_error(mode, meter, manual)
                        plan = self._own_plan(trip, data.get('visit_plan_id')) if action == 'stop' else None
                        location = (data.get('location_name') or '').strip()[:200]
                        if not err and action == 'stop' and not plan and not location:
                            err = 'Choose a planned visit or type the location.'
                        if err:
                            return reject(err)
                        vals = dict(common, submitted_by_id=trip.user_id.id, client_uuid=cuuid, time=when, entry_mode=mode,
                                    meter_reading=meter if mode == 'meter' else 0.0,
                                    manual_km=manual if mode == 'km' else 0.0)
                        if action == 'finish':
                            trip._finish(vals)
                        else:
                            vals.update({
                                'line_type': 'visit' if plan else 'other',
                                'visit_plan_id': plan.id or False,
                                'institution_id': plan.institution_id.id or False,
                                'location_name': location or plan.institution_id.name})
                            trip._add_line(vals)
                        out = {'ok': True, 'status': 'saved', 'message': 'Saved on the server.'}
        except IntegrityError:
            # parallel retry of the same uuid: the first one won
            out = {'ok': True, 'status': 'duplicate', 'message': 'Already saved.'}
        except ValidationError as e:
            return reply({'ok': False, 'message': str(e.args[0] if e.args else e)})
        out['trip'] = {'total_km': trip.total_km, 'visits': trip.visit_count, 'amount': trip.amount}
        return reply(out)
