# -*- coding: utf-8 -*-
from odoo import api, SUPERUSER_ID


def migrate(cr, version):
    """Close day trips left 'On Trip' on earlier dates so they stop blocking today's work."""
    env = api.Environment(cr, SUPERUSER_ID, {})
    env['otm.b2b.day.trip']._auto_close_stale()
